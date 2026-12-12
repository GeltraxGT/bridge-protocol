"""Bridge Protocol core model: vehicles, configuration, demand generation.

Simulation only. A "bridge" is a shared link/dependency between services;
a "vehicle" is a request that must cross it. Each vehicle has a weight
(request cost), a value (willingness to pay / priority), an arrival tick,
an optional deadline, and a synchronised flag (coordinated clients
marching in step: retry fleets, cron herds, health-check stampedes).

Demand is generated first, from ``(scenario, seed, ticks)`` alone, and the
identical demand list is then run under each policy. That is what makes
policy comparisons honest: no policy gets luckier traffic.

Python standard library only.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

#: Policy names, in the order benchmarks should present them.
POLICIES: Tuple[str, ...] = ("unlimited", "fixed", "dynamic", "managed")

#: Scenario names (binding contract).
SCENARIOS: Tuple[str, ...] = (
    "steady",
    "surge",
    "synchronised",
    "inspection_day",
    "drawbridge_rush",
    "mixed_heavy",
)

#: Vehicle classes. Jain fairness is computed over these classes.
CLASSES: Tuple[str, ...] = ("bulk", "standard", "urgent")


@dataclass(frozen=True)
class Vehicle:
    """One request that wants to cross the bridge.

    ``value`` is the vehicle's willingness to pay a toll, in the same
    abstract units as tolls. ``toll_tolerance`` scales that willingness
    (urgent traffic tolerates paying above nominal value); ``patience``
    is how many ticks a vehicle will defer, waiting for a cheaper toll,
    before abandoning. Both are part of the generated demand, so they are
    identical across policies.
    """

    vehicle_id: int = 0
    arrival: int = 0
    weight: float = 10.0
    value: float = 5.0
    synchronised: bool = False
    deadline: Optional[int] = None
    crossing_ticks: int = 6
    vehicle_class: str = "standard"
    patience: int = 60
    toll_tolerance: float = 1.0


@dataclass(frozen=True)
class BridgeConfig:
    """Bridge and policy parameters.

    ``inspection_period`` / ``drawbridge_period`` use a sentinel:
    ``0`` means "use the scenario default", a positive value overrides
    the scenario, and a negative value disables that closure type.
    """

    load_limit: float = 100.0          # safe load limit L (sum of weights)
    crossing_base: int = 5             # free-flow crossing ticks, light vehicle
    flat_toll: float = 2.0             # fixed policy toll
    base_toll: float = 0.3             # dynamic/managed toll floor
    toll_queue_k: float = 0.04         # dynamic toll per queued vehicle
    toll_load_k: float = 1.5           # dynamic toll at load ratio 1 (quadratic)
    aging_rate: float = 0.02           # admission-score gain per tick waited
    resonance_threshold: float = 1.0   # amplitude above this = danger
    resonance_drive: float = 0.18      # amplitude drive coefficient
    resonance_damping: float = 0.08    # fractional amplitude decay per tick
    sync_load_cap_fraction: float = 0.55  # managed: max sync load / limit
    sync_admit_interval: int = 1       # managed: min ticks between sync admits
    defer_ticks: int = 8               # ticks a priced-out vehicle defers
    inspection_period: int = 0         # sentinel, see class docstring
    inspection_duration: int = 0       # 0 = scenario default
    inspection_capacity_fraction: float = 0.35  # partial-closure capacity
    drawbridge_period: int = 0         # sentinel, see class docstring
    drawbridge_duration: int = 0       # 0 = scenario default
    drain_cap: int = 600               # extra ticks after horizon to drain


def default_config() -> BridgeConfig:
    """Return the default bridge configuration."""
    return BridgeConfig()


@dataclass(frozen=True)
class _ScenarioSpec:
    base_rate: float                       # arrivals per tick, background
    sync_probability: float                # P(background vehicle synchronised)
    class_mix: Tuple[float, float, float]  # bulk, standard, urgent weights
    surge_window: Optional[Tuple[float, float, float]] = None  # start, end (frac), rate
    burst_period: int = 0                  # synchronised burst every N ticks
    burst_size: Tuple[int, int] = (0, 0)
    demand_wave_period: int = 0            # sinusoidal demand wave (inspection_day)
    inspection: Tuple[int, int] = (0, 0)   # (period, duration); 0 period = none
    drawbridge: Tuple[int, int] = (240, 8)


_SCENARIO_SPECS: Dict[str, _ScenarioSpec] = {
    # Mean load ~0.45 arrivals/tick * ~6 crossing ticks * ~14 weight ~= 46% of limit.
    "steady": _ScenarioSpec(0.45, 0.08, (0.20, 0.60, 0.20)),
    # Surge window demand far exceeds safe throughput (~1.4 vehicles/tick).
    "surge": _ScenarioSpec(
        0.50, 0.10, (0.20, 0.60, 0.20), surge_window=(0.25, 0.55, 2.4)
    ),
    # Coordinated herds arrive in lock-step bursts; resonance is the hazard,
    # not raw volume (mean rate is modest).
    "synchronised": _ScenarioSpec(
        0.30, 0.30, (0.15, 0.65, 0.20), burst_period=40, burst_size=(16, 20)
    ),
    # Demand waves with lulls; default inspection windows land near peaks,
    # so a managed schedule that moves them into lulls can help.
    "inspection_day": _ScenarioSpec(
        0.80, 0.08, (0.20, 0.60, 0.20),
        demand_wave_period=160, inspection=(90, 25),
    ),
    # Frequent drawbridge openings plus a surge: queues form and discharge.
    "drawbridge_rush": _ScenarioSpec(
        0.75, 0.10, (0.20, 0.60, 0.20),
        surge_window=(0.20, 0.60, 1.6), drawbridge=(70, 18),
    ),
    # Heavy low-value bulk competing with light urgent traffic.
    "mixed_heavy": _ScenarioSpec(0.52, 0.08, (0.45, 0.20, 0.35)),
}


def scenario_spec(scenario: str) -> _ScenarioSpec:
    try:
        return _SCENARIO_SPECS[scenario]
    except KeyError:
        raise ValueError(
            "unknown scenario %r; expected one of %s" % (scenario, SCENARIOS)
        ) from None


def _poisson(rng: random.Random, rate: float) -> int:
    if rate <= 0:
        return 0
    # Knuth's algorithm; rates here are small (< 5).
    limit = math.exp(-rate)
    count = 0
    product = 1.0
    while True:
        product *= rng.random()
        if product <= limit:
            return count
        count += 1


def _make_vehicle(
    rng: random.Random,
    vehicle_id: int,
    arrival: int,
    spec: _ScenarioSpec,
    config: BridgeConfig,
    synchronised: Optional[bool] = None,
) -> Vehicle:
    roll = rng.random()
    bulk_w, standard_w, _ = spec.class_mix
    if roll < bulk_w:
        vehicle_class = "bulk"
        weight = rng.uniform(22.0, 40.0)
        value = rng.uniform(1.0, 5.0)
        deadline = None
        patience = rng.randint(120, 220)
        tolerance = rng.uniform(0.8, 1.2)
    elif roll < bulk_w + standard_w:
        vehicle_class = "standard"
        weight = rng.uniform(7.0, 16.0)
        value = rng.uniform(3.0, 12.0)
        deadline = arrival + rng.randint(120, 240) if rng.random() < 0.4 else None
        patience = rng.randint(80, 160)
        tolerance = rng.uniform(0.9, 1.4)
    else:
        vehicle_class = "urgent"
        weight = rng.uniform(3.0, 8.0)
        value = rng.uniform(10.0, 30.0)
        deadline = arrival + rng.randint(35, 70)
        patience = rng.randint(40, 90)
        tolerance = rng.uniform(1.2, 2.0)
    if synchronised is None:
        synchronised = rng.random() < spec.sync_probability
    crossing = config.crossing_base + int(weight // 12)
    return Vehicle(
        vehicle_id=vehicle_id,
        arrival=arrival,
        weight=round(weight, 3),
        value=round(value, 3),
        synchronised=synchronised,
        deadline=deadline,
        crossing_ticks=crossing,
        vehicle_class=vehicle_class,
        patience=patience,
        toll_tolerance=round(tolerance, 3),
    )


def _rate_at(spec: _ScenarioSpec, tick: int, ticks: int) -> float:
    rate = spec.base_rate
    if spec.surge_window is not None:
        start_frac, end_frac, surge_rate = spec.surge_window
        if start_frac * ticks <= tick < end_frac * ticks:
            rate = surge_rate
    if spec.demand_wave_period:
        # Peaks at tick ~= period/4 + k*period, lulls half a period later.
        phase = 2.0 * math.pi * tick / spec.demand_wave_period
        rate *= 1.0 + 0.55 * math.sin(phase)
    return max(rate, 0.0)


def generate_demand(
    scenario: str,
    seed: int = 42,
    ticks: int = 600,
    config: Optional[BridgeConfig] = None,
) -> List[Vehicle]:
    """Generate the demand for a scenario. Identical for every policy.

    ``ticks`` is the arrival horizon: vehicles arrive in ``[0, ticks)``.
    """
    if ticks <= 0:
        raise ValueError("ticks must be positive")
    spec = scenario_spec(scenario)
    cfg = config or default_config()
    rng = random.Random("bridge:%s:%d" % (scenario, seed))
    vehicles: List[Vehicle] = []
    next_id = 0
    for tick in range(ticks):
        for _ in range(_poisson(rng, _rate_at(spec, tick, ticks))):
            vehicles.append(_make_vehicle(rng, next_id, tick, spec, cfg))
            next_id += 1
        if spec.burst_period and tick > 0 and tick % spec.burst_period == 0:
            burst = rng.randint(spec.burst_size[0], spec.burst_size[1])
            for _ in range(burst):
                vehicles.append(
                    _make_vehicle(rng, next_id, tick, spec, cfg, synchronised=True)
                )
                next_id += 1
    vehicles.sort(key=lambda v: (v.arrival, v.vehicle_id))
    return vehicles
