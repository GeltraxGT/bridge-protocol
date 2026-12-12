# Bridge Protocol — binding contract

Cross-service bridges with load limits, congestion tolls, inspection
closures, drawbridge openings for batch traffic, and resonance danger from
synchronised load. Simulation only; labelled everywhere. Python stdlib
only. No credentials, no backdating. GeltraxGT only.

## Model (Slice A owns `bridge/core.py`, `bridge/sim.py`, `bridge/__init__.py`)
Requests ("vehicles") arrive to cross a shared bridge between services.
Each has weight/size, value/priority, arrival tick, optional deadline, and
a synchronised flag (coordinated clients marching in step — retries, cron
fleets, health-check herds). Crossing takes several ticks; load on deck is
the sum of weights currently crossing. Safe load limit L: exceeding it is
an overload/safety violation, counted, never hidden.
Resonance: synchronised load drives an oscillation amplitude that grows
with synchronised fraction and load ratio and decays with damping/desync
spacing; amplitude above threshold = resonance danger ticks, counted.
Inspection closures: periodic windows where capacity drops (partial or
full closure). Drawbridge openings: periodic windows where road crossing
stops so batch traffic (boats) passes; queues form and discharge.
Tolls: crossing price; dynamic toll rises with queue/load. Low-value
requests may defer or abandon when toll exceeds value (elasticity), and
that loss must be counted, not hidden.

Policies compared on identical seeded demand:
- `unlimited`: no limit, no toll, closures still happen (physics), admit all.
- `fixed`: hard load limit + flat toll, FIFO admission.
- `dynamic`: load limit + congestion toll pricing queue/load, value-aware
  admission with aging so low-value traffic cannot starve forever.
- `managed`: dynamic + resonance desync (stagger synchronised admissions),
  inspection scheduled/announced into low demand where the model allows,
  drawbridge batching coordinated with queue discharge.

API:
- `Vehicle` dataclass; `BridgeConfig` dataclass; `default_config()`.
- `simulate(policy, scenario, seed=42, ticks=...) -> dict` metrics:
  spawned, completed, abandoned, deadline_misses, mean_delay, p95_delay,
  max_delay, max_load_ratio, overload_ticks, resonance_danger_ticks,
  max_amplitude, toll_revenue, mean_toll, jain_fairness (over classes or
  value bands), closure_wait_ticks. Delay = completion minus free-flow
  completion (arrival + crossing time), ticks.
- `SCENARIOS`: steady, surge, synchronised (resonance), inspection_day,
  drawbridge_rush (batch windows + surge), mixed_heavy (heavy low-value
  bulk vs light urgent).
- Deterministic per (policy, scenario, seed). Identical demand across
  policies for a given scenario+seed (generate demand first, then run).
  Simulation must terminate: tick cap, unfinished counted.

## Slice B: `SPEC.md`, `bench/bench.py`, `bin/bridge`
RFC-style SPEC (explicitly not IETF): load limits, toll pricing,
inspection closures, drawbridge batching, resonance model, mapping to
cross-service links (bridge=shared dependency/link, weight=request cost,
toll=admission price/quota, inspection=maintenance window, drawbridge=
batch window, synchronised load=retry/cron herds), abuse (value lying,
toll evasion/Sybil splitting, synchronisation as attack), honest limits.
Bench: all policies x scenarios, >=5 seeds, writes `bench/results.json`;
refuses (exit 2, no fabricated file) if core absent. Do NOT commit
results.json in slice B; integration generates it against merged core.
CLI `bin/bridge demo|bench|sim [--policy P] [--scenario S]`, exit 0/2/1.

## Slice C: `web/` demo + root `index.html` redirect
Bridge over water with vehicles crossing, load gauge vs limit, toll price,
inspection/drawbridge states, resonance amplitude meter; policy toggle
(unlimited/fixed/dynamic/managed) and scenario controls (surge,
synchronised) on identical demand; counters in words (completed, delay,
overload, danger), status not colour alone, loading state, keyboard +
reduced-motion, zero external resources, honestly labelled in-browser
simulation mirroring core rules.

## Integration
Real benchmark vs merged core, screenshots/GIF (headless Chromium, unique
port; ffmpeg), full README with honest losses, exec-bit fix if API push
drops it, fresh-clone tests, CI green on final main, Pages 200 by curl.
