"""Bridge Protocol simulator: run one policy over identical seeded demand.

Physics that no policy can repeal:
- Load on deck is the sum of weights currently crossing. Exceeding the
  safe limit (reduced during a partial inspection closure) is an
  overload tick, counted, never hidden.
- Synchronised load drives a resonance amplitude that grows with the
  synchronised fraction and the load ratio, and decays with damping.
  Amplitude above the threshold is a resonance danger tick.
- Inspection closures drop capacity (partial, or full every third
  window). Drawbridge openings stop road admissions and freeze vehicles
  already on deck while batch traffic (boats) passes.

Policies:
- ``unlimited``: no limit, no toll, admit everything the physics allows.
- ``fixed``: hard load limit + flat toll, FIFO admission.
- ``dynamic``: load limit + congestion toll pricing queue and load,
  value-aware admission with aging so low-value traffic cannot starve.
- ``managed``: dynamic + resonance desync (synchronised admissions are
  staggered and synchronised load is capped), inspection windows shifted
  into demand lulls, and drawbridge openings batched (half as often,
  1.5x as long, so total stopped time falls) with admissions held back
  just before an opening so nothing freezes on deck.

Toll elasticity: a vehicle whose quoted toll exceeds
``value * toll_tolerance`` defers (dynamic/managed, while patience lasts)
or abandons. Abandonment is counted, not hidden.

``ticks`` is the arrival horizon. The simulation then drains for up to
``config.drain_cap`` extra ticks; anything still unfinished at the hard
tick cap is counted in ``unfinished``. Delay is completion tick minus
free-flow completion (arrival + crossing time), over completed vehicles.
``closure_wait_ticks`` is vehicle-ticks spent queued while an inspection
closure or drawbridge opening is active. ``jain_fairness`` is Jain's index over per-class welfare,
service ratio discounted by mean delay: (completed/spawned) /
(1 + mean_delay_class/20), so a class that always crosses but always
waits is not counted as perfectly served.
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Tuple

from .core import (
    POLICIES,
    BridgeConfig,
    Vehicle,
    default_config,
    generate_demand,
    scenario_spec,
)

_EPS = 1e-9


class _State:
    """Mutable per-vehicle simulation state (demand itself is frozen)."""

    __slots__ = ("vehicle", "remaining", "not_before", "deferrals")

    def __init__(self, vehicle: Vehicle) -> None:
        self.vehicle = vehicle
        self.remaining = vehicle.crossing_ticks
        self.not_before = vehicle.arrival
        self.deferrals = 0


def _closure_schedule(
    config_value: int,
    config_duration: int,
    scenario_value: Tuple[int, int],
) -> Tuple[int, int]:
    """Resolve the sentinel convention from BridgeConfig."""
    if config_value < 0:
        return (0, 0)
    if config_value > 0:
        return (config_value, config_duration or scenario_value[1] or 10)
    return scenario_value


def _inspection_windows(
    period: int, duration: int, horizon: int, offset: int = 0
) -> List[Tuple[int, int, bool]]:
    """(start, end, full_closure) windows; every third is a full closure."""
    windows = []
    if period <= 0 or duration <= 0:
        return windows
    start = period + offset
    index = 0
    while start < horizon:
        windows.append((start, start + duration, index % 3 == 2))
        start += period
        index += 1
    return windows


def _managed_inspection_offset(
    period: int, duration: int, horizon: int, demand: List[Vehicle]
) -> int:
    """Shift inspection windows into the quietest nearby slot.

    Managed inspections are announced/scheduled, so the scheduler may
    search offsets within a third of a period either way and pick the one
    whose windows cover the fewest arrivals. Demand itself is unchanged.
    """
    if period <= 0 or duration <= 0:
        return 0
    arrivals = [0] * (horizon + period)
    for vehicle in demand:
        if vehicle.arrival < len(arrivals):
            arrivals[vehicle.arrival] += 1
    prefix = [0]
    for count in arrivals:
        prefix.append(prefix[-1] + count)

    def covered(offset: int) -> int:
        total = 0
        for start, end, _full in _inspection_windows(period, duration, horizon, offset):
            lo = max(start, 0)
            hi = min(end, len(arrivals))
            if hi > lo:
                total += prefix[hi] - prefix[lo]
        return total

    best_offset = 0
    best_cost = covered(0)
    step = 5
    reach = period // 3
    for offset in range(-reach, reach + 1, step):
        cost = covered(offset)
        if cost < best_cost:
            best_cost = cost
            best_offset = offset
    return best_offset


def simulate(
    policy: str,
    scenario: str,
    seed: int = 42,
    ticks: int = 600,
    config: Optional[BridgeConfig] = None,
) -> Dict[str, float]:
    """Run ``policy`` on ``scenario`` demand and return metrics.

    Deterministic per (policy, scenario, seed, ticks, config). Demand is
    generated first and is identical across policies for a given
    scenario+seed+ticks.
    """
    if policy not in POLICIES:
        raise ValueError("unknown policy %r; expected one of %s" % (policy, POLICIES))
    spec = scenario_spec(scenario)  # validates scenario name
    cfg = config or default_config()
    demand = generate_demand(scenario, seed=seed, ticks=ticks, config=cfg)
    horizon = ticks + cfg.drain_cap

    insp_period, insp_duration = _closure_schedule(
        cfg.inspection_period, cfg.inspection_duration, spec.inspection
    )
    draw_period, draw_duration = _closure_schedule(
        cfg.drawbridge_period, cfg.drawbridge_duration, spec.drawbridge
    )
    if policy == "managed" and draw_period > 0:
        # Batch the boats: half as many openings, each 1.5x as long.
        draw_period *= 2
        draw_duration = int(math.ceil(draw_duration * 1.5))
    insp_offset = (
        _managed_inspection_offset(insp_period, insp_duration, horizon, demand)
        if policy == "managed"
        else 0
    )
    inspections = _inspection_windows(insp_period, insp_duration, horizon, insp_offset)

    def inspection_at(tick: int) -> Optional[bool]:
        """None = open, False = partial closure, True = full closure."""
        for start, end, full in inspections:
            if start <= tick < end:
                return full
            if start > tick:
                break
        return None

    def drawbridge_open(tick: int) -> bool:
        if draw_period <= 0 or draw_duration <= 0:
            return False
        return tick >= draw_period and (tick % draw_period) < draw_duration

    def next_drawbridge(tick: int) -> Optional[int]:
        if draw_period <= 0 or draw_duration <= 0:
            return None
        opening = (tick // draw_period + 1) * draw_period
        return opening if opening < horizon else None

    arrivals_by_tick: Dict[int, List[Vehicle]] = {}
    for vehicle in demand:
        arrivals_by_tick.setdefault(vehicle.arrival, []).append(vehicle)

    queue: List[_State] = []
    deck: List[_State] = []
    completed_delays: List[int] = []
    completed_by_class: Dict[str, int] = {}
    delay_by_class: Dict[str, int] = {}
    spawned_by_class: Dict[str, int] = {}
    for vehicle in demand:
        spawned_by_class[vehicle.vehicle_class] = (
            spawned_by_class.get(vehicle.vehicle_class, 0) + 1
        )
    abandoned = 0
    completed_late = 0
    abandoned_with_deadline = 0
    toll_revenue = 0.0
    admitted = 0
    overload_ticks = 0
    resonance_danger_ticks = 0
    max_load_ratio = 0.0
    max_amplitude = 0.0
    amplitude = 0.0
    closure_wait_ticks = 0
    last_sync_admit = -10**9

    def deck_load() -> float:
        return sum(s.vehicle.weight for s in deck)

    def quoted_toll(queue_len: int, load_ratio: float) -> float:
        if policy == "unlimited":
            return 0.0
        if policy == "fixed":
            return cfg.flat_toll
        return (
            cfg.base_toll
            + cfg.toll_queue_k * queue_len
            + cfg.toll_load_k * load_ratio * load_ratio
        )

    tick = 0
    while tick < horizon:
        for vehicle in arrivals_by_tick.get(tick, ()):
            queue.append(_State(vehicle))
        if tick >= ticks and not queue and not deck:
            break

        insp = inspection_at(tick)
        draw_open = drawbridge_open(tick)
        if insp is not None or draw_open:
            closure_wait_ticks += len(queue)
        if insp is True:
            effective_limit = 0.0
        elif insp is False:
            effective_limit = cfg.load_limit * cfg.inspection_capacity_fraction
        else:
            effective_limit = cfg.load_limit
        admissions_open = insp is not True and not draw_open

        # --- toll elasticity: defer or abandon when priced out ---
        if policy != "unlimited" and queue:
            toll_now = quoted_toll(len(queue), deck_load() / cfg.load_limit)
            survivors: List[_State] = []
            for state in queue:
                vehicle = state.vehicle
                priced_out = toll_now > vehicle.value * vehicle.toll_tolerance
                if priced_out and tick >= state.not_before:
                    waited = tick - vehicle.arrival
                    if policy in ("dynamic", "managed") and waited < vehicle.patience:
                        state.not_before = tick + cfg.defer_ticks
                        state.deferrals += 1
                        survivors.append(state)
                    else:
                        abandoned += 1
                        if vehicle.deadline is not None:
                            abandoned_with_deadline += 1
                else:
                    survivors.append(state)
            queue = survivors

        # --- admission ---
        if admissions_open and queue:
            if policy == "fixed":
                ordered = sorted(queue, key=lambda s: (s.vehicle.arrival, s.vehicle.vehicle_id))
            elif policy in ("dynamic", "managed"):
                def score(state: _State) -> float:
                    vehicle = state.vehicle
                    value_density = vehicle.value / max(vehicle.weight, _EPS)
                    aging = cfg.aging_rate * (tick - vehicle.arrival)
                    urgency = 0.0
                    if vehicle.deadline is not None:
                        slack = vehicle.deadline - tick
                        urgency = 2.0 * max(0.0, 1.0 - slack / 50.0)
                    return value_density + aging + urgency

                ordered = sorted(
                    queue,
                    key=lambda s: (-score(s), s.vehicle.arrival, s.vehicle.vehicle_id),
                )
            else:  # unlimited: order is irrelevant, everyone goes
                ordered = list(queue)

            opening = next_drawbridge(tick) if policy == "managed" else None
            next_partial = None
            if policy == "managed":
                for start, _end, full in inspections:
                    if start > tick and not full:
                        next_partial = start
                        break
            still_queued: List[_State] = []
            load_now = deck_load()
            sync_load_now = sum(
                s.vehicle.weight for s in deck if s.vehicle.synchronised
            )
            for state in ordered:
                vehicle = state.vehicle
                if tick < state.not_before:
                    still_queued.append(state)
                    continue
                if policy == "unlimited":
                    admit = True
                else:
                    fits = load_now + vehicle.weight <= effective_limit + _EPS
                    admit = fits
                    if admit and policy == "managed" and vehicle.synchronised:
                        if sync_load_now + vehicle.weight > (
                            cfg.sync_load_cap_fraction * cfg.load_limit + _EPS
                        ):
                            admit = False
                        elif tick - last_sync_admit < cfg.sync_admit_interval:
                            admit = False
                    if admit and opening is not None:
                        # Do not board a vehicle that would freeze on deck
                        # when the drawbridge opens; hold it on shore.
                        if tick + vehicle.crossing_ticks > opening:
                            admit = False
                    if admit and next_partial is not None:
                        # Announced inspection: do not board load that
                        # would still be on deck, above the reduced
                        # capacity, when the partial closure starts.
                        if (
                            tick + vehicle.crossing_ticks > next_partial
                            and load_now + vehicle.weight
                            > cfg.inspection_capacity_fraction * cfg.load_limit + _EPS
                        ):
                            admit = False
                if admit:
                    toll_revenue += quoted_toll(
                        len(queue), load_now / cfg.load_limit
                    )
                    admitted += 1
                    load_now += vehicle.weight
                    if vehicle.synchronised:
                        last_sync_admit = tick
                        sync_load_now += vehicle.weight
                    deck.append(state)
                else:
                    still_queued.append(state)
            queue = still_queued

        # --- physics on deck this tick ---
        load = deck_load()
        # Report load ratio against the normal safe limit; overload is
        # judged against the (possibly inspection-reduced) effective limit.
        max_load_ratio = max(max_load_ratio, load / cfg.load_limit)
        if load > effective_limit + _EPS:
            overload_ticks += 1
        sync_load = sum(s.vehicle.weight for s in deck if s.vehicle.synchronised)
        sync_fraction = sync_load / load if load > 0 else 0.0
        # Drive saturates: beyond ~1.5x the safe limit the deck is already
        # in overload; amplitude need not grow without bound to say so.
        drive = (
            cfg.resonance_drive
            * sync_fraction
            * min(load / cfg.load_limit, 1.5) ** 2
        )
        amplitude = amplitude * (1.0 - cfg.resonance_damping) + drive
        max_amplitude = max(max_amplitude, amplitude)
        if amplitude > cfg.resonance_threshold:
            resonance_danger_ticks += 1

        # --- progress (frozen while the drawbridge is open) ---
        if not draw_open and deck:
            still_crossing: List[_State] = []
            for state in deck:
                state.remaining -= 1
                if state.remaining <= 0:
                    vehicle = state.vehicle
                    completion = tick + 1
                    delay = completion - (vehicle.arrival + vehicle.crossing_ticks)
                    completed_delays.append(delay)
                    if vehicle.deadline is not None and completion > vehicle.deadline:
                        completed_late += 1
                    completed_by_class[vehicle.vehicle_class] = (
                        completed_by_class.get(vehicle.vehicle_class, 0) + 1
                    )
                    delay_by_class[vehicle.vehicle_class] = (
                        delay_by_class.get(vehicle.vehicle_class, 0) + delay
                    )
                else:
                    still_crossing.append(state)
            deck = still_crossing
        tick += 1

    spawned = len(demand)
    completed = len(completed_delays)
    unfinished_states = queue + deck
    unfinished = len(unfinished_states)

    deadline_misses = abandoned_with_deadline
    # Completed-late and unfinished-past-deadline vehicles also miss.
    deadline_misses += completed_late + sum(
        1
        for s in unfinished_states
        if s.vehicle.deadline is not None and s.vehicle.deadline < tick
    )

    if completed_delays:
        ordered_delays = sorted(completed_delays)
        mean_delay = sum(ordered_delays) / len(ordered_delays)
        p95_delay = ordered_delays[
            max(0, math.ceil(0.95 * len(ordered_delays)) - 1)
        ]
        max_delay = ordered_delays[-1]
    else:
        mean_delay = 0.0
        p95_delay = 0
        max_delay = 0

    service_ratios = []
    for cls, count in spawned_by_class.items():
        if count <= 0:
            continue
        done = completed_by_class.get(cls, 0)
        mean_class_delay = delay_by_class.get(cls, 0) / done if done else 0.0
        service_ratios.append((done / count) / (1.0 + mean_class_delay / 20.0))
    if service_ratios and sum(r * r for r in service_ratios) > 0:
        jain = (sum(service_ratios) ** 2) / (
            len(service_ratios) * sum(r * r for r in service_ratios)
        )
    else:
        jain = 0.0

    return {
        "spawned": spawned,
        "completed": completed,
        "abandoned": abandoned,
        "unfinished": unfinished,
        "deadline_misses": deadline_misses,
        "mean_delay": round(mean_delay, 4),
        "p95_delay": p95_delay,
        "max_delay": max_delay,
        "max_load_ratio": round(max_load_ratio, 4),
        "overload_ticks": overload_ticks,
        "resonance_danger_ticks": resonance_danger_ticks,
        "max_amplitude": round(max_amplitude, 4),
        "toll_revenue": round(toll_revenue, 4),
        "mean_toll": round(toll_revenue / admitted, 4) if admitted else 0.0,
        "jain_fairness": round(jain, 4),
        "closure_wait_ticks": closure_wait_ticks,
    }
