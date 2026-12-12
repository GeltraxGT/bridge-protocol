# Bridge Protocol

```
Network Working Group                                          GeltraxGT
Request for Comments: XXXX (unassigned)                    December 2026
Category: Experimental (simulation only)

        Cross-Service Bridges with Load Limits, Congestion Tolls,
        Inspection Closures, Drawbridge Batching, and Resonance Danger
```

## Status of This Memo

This document is written in the style of an RFC for readability. It is
**explicitly not an IETF document**: it has not been submitted to, reviewed
by, or published by the Internet Engineering Task Force, it has no RFC
number, and it defines no Internet standard. "XXXX (unassigned)" above is a
placeholder, not an allocation.

This memo describes an experimental **simulation**. Nothing here is a
deployed protocol, a wire format, or advice for operating real bridges,
real services, or real traffic. Where this document and `CONTRACT.md`
disagree, `CONTRACT.md` is binding for this repository.

## Abstract

Services share links the way vehicles share a bridge. The shared resource
has a safe load limit; exceeding it is a safety violation, not merely
slowness. Congestion can be priced with a toll that rises with queue and
load, and low-value traffic may defer or abandon when the price exceeds its
value — a real loss that must be counted. Capacity periodically drops for
inspection, and periodically stops entirely so batch traffic can pass
through a drawbridge opening. Load that arrives synchronised — retries,
cron fleets, and health-check herds marching in step — can drive a
resonance-like oscillation whose amplitude is dangerous even when average
load looks acceptable.

This specification defines the model, four admission policies
(`unlimited`, `fixed`, `dynamic`, `managed`), six demand scenarios, and the
metrics by which policies are compared on identical seeded demand. It also
maps the model onto cross-service links, discusses abuse, and states the
honest limits of the simulation.

## Table of Contents

1. Introduction
2. Terminology
3. Model
4. Load Limits
5. Toll Pricing
6. Inspection Closures
7. Drawbridge Batching
8. Resonance
9. Admission Policies
10. Scenarios
11. Metrics
12. Mapping to Cross-Service Links
13. Abuse and Adversarial Behaviour
14. Security Considerations
15. Honest Limits
16. IANA Considerations
17. References

## 1. Introduction

Admission control for a shared dependency is usually discussed as a queue
length or a rate. This model adds three things a plain queue hides:

1. **Weight.** Requests differ in cost. Ten heavy requests are not ten
   light ones, and the resource fails on total concurrent weight, not on
   count.
2. **Synchronisation.** Correlated arrivals (a retry storm after a deploy,
   a fleet of cron jobs on the minute boundary) are more dangerous than
   the same volume spread out. The model gives that danger a state
   variable — oscillation amplitude — instead of treating it as ordinary
   congestion.
3. **Scheduled unavailability.** Maintenance windows and batch windows are
   not surprises; they are periodic capacity changes that a good policy
   can anticipate and a bad one discovers by queueing into them.

The point of the simulation is comparison, not prediction: run the same
seeded demand through each policy and read the trade-offs off the metrics,
including the losses (abandonment, deadline misses, unfairness) that a
policy would prefer not to report.

## 2. Terminology

The key words "MUST", "MUST NOT", "REQUIRED", "SHALL", "SHALL NOT",
"SHOULD", "SHOULD NOT", "RECOMMENDED", "MAY", and "OPTIONAL" in this
document are to be interpreted as described in RFC 2119 / RFC 8174 when,
and only when, they appear in all capitals. (Citing RFC 2119 does not make
this an IETF document; see Status of This Memo.)

- **Vehicle / request**: one unit of demand that wants to cross. The two
  words are used interchangeably; "vehicle" is the simulation's name,
  "request" is the service reading.
- **Weight**: the load a vehicle places on the deck while crossing
  (request cost: CPU, memory, downstream fan-out, lock hold time).
- **Value**: the worth of completing the crossing, used for toll
  elasticity and value-aware admission (priority, revenue, urgency).
- **Deck load**: the sum of weights of vehicles currently crossing.
- **Load limit `L`**: the safe deck load. Exceeding it is an overload.
- **Load ratio**: deck load divided by `L`. A ratio above 1.0 is unsafe
  by definition in this model.
- **Toll**: the admission price charged to cross, in abstract units
  comparable to value.
- **Inspection closure**: a periodic window in which capacity is reduced
  (partial closure) or zero (full closure).
- **Drawbridge opening**: a periodic window in which road crossing stops
  so batch traffic ("boats") can pass.
- **Synchronised load**: arrivals flagged as coordinated — marching in
  step rather than independent.
- **Amplitude**: the resonance state variable driven by synchronised load.
- **Tick**: one discrete simulation step. All times are in ticks.

## 3. Model

### 3.1 Vehicles

Each vehicle has at least:

- an arrival tick;
- a weight (positive);
- a value (non-negative);
- an optional deadline tick;
- a synchronised flag;
- a crossing duration in ticks (free-flow crossing time).

A vehicle that is admitted occupies deck load equal to its weight for its
crossing duration, then completes. A vehicle that is not admitted waits in
a queue, subject to the policy's admission rule, its deadline, and toll
elasticity (Section 5.2).

### 3.2 Demand generation and fairness of comparison

For a given `(scenario, seed)`, demand MUST be generated first and then
replayed identically under every policy. A comparison in which each policy
sees different demand is not a comparison. The simulation MUST be
deterministic per `(policy, scenario, seed)`: same inputs, same metrics,
on any machine, using only the Python standard library.

The simulation MUST terminate. A tick cap bounds every run; vehicles
unfinished at the cap MUST be counted (as not completed), never silently
dropped from the accounting.

### 3.3 Accounting identity

For every run, the spawned vehicles MUST be accounted for across
completed, abandoned, and unfinished-at-cap outcomes. Metrics that flatter
a policy by losing vehicles from the denominator are non-conformant.

## 4. Load Limits

The bridge has a safe load limit `L` (part of `BridgeConfig`). At any
tick, deck load is the sum of weights of vehicles currently crossing.

- A policy with a hard limit MUST NOT admit a vehicle if admission would
  push deck load above `L`, except where the policy definition explicitly
  says otherwise (only `unlimited` admits without a limit).
- Overload MUST be counted, never hidden: `overload_ticks` counts ticks
  with load ratio above 1.0, and `max_load_ratio` records the worst
  excursion. A policy that "wins" on delay by overloading the deck must
  show that cost in the same table.
- Closures (Sections 6 and 7) are physics, not policy: they apply under
  every policy including `unlimited`. During a full closure, no new
  admission occurs; vehicles already crossing finish or are held
  according to the implementation's documented rule, and waiting time
  attributable to closures is reported as `closure_wait_ticks`.

A load limit trades delay for safety: holding vehicles at the gate
increases queueing delay and can cause deadline misses, while admitting
everything minimises delay until the deck is unsafe. Neither side of that
trade is free, and the metrics (Section 11) report both.

## 5. Toll Pricing

### 5.1 Price formation

The toll is the price of admission, in the same abstract units as vehicle
value.

- `fixed` charges a flat toll regardless of conditions.
- `dynamic` and `managed` charge a congestion toll that rises with queue
  length and/or load ratio. The exact pricing function is an
  implementation parameter (recorded in `BridgeConfig`), but it MUST be
  monotone non-decreasing in congestion: a busier bridge MUST NOT be
  cheaper to cross than an emptier one, all else equal.
- Toll revenue and mean toll MUST be reported (`toll_revenue`,
  `mean_toll`). Revenue is a transfer, not a benefit in itself; it is
  reported so the price level is visible, not as a score to maximise.

### 5.2 Elasticity: deferral and abandonment

A vehicle whose value is below the current toll MAY defer (wait for a
cheaper crossing) or abandon (leave unserved), according to the
implementation's documented elasticity rule. This is the mechanism by
which pricing sheds load — and it is a real loss:

- Abandoned vehicles MUST be counted (`abandoned`), and their lost value
  SHOULD be visible in analysis even where the headline metric is a count.
- A pricing policy MUST NOT be declared better than a non-pricing policy
  on delay alone while its abandonment is unreported. Shedding every
  low-value vehicle produces excellent delay statistics for the survivors;
  that is survivorship bias, not performance.

### 5.3 Fairness and starvation

Value-aware admission MUST include aging: a waiting vehicle's effective
priority grows with waiting time so that low-value traffic cannot starve
forever behind a stream of high-value arrivals. Fairness across classes
or value bands is reported as `jain_fairness` (Jain's fairness index,
1.0 = perfectly equal shares). A policy with high throughput and a low
fairness index is serving someone at someone else's expense; the table
must say so.

## 6. Inspection Closures

Inspection is a periodic window in which capacity drops: a partial
closure reduces the effective load limit (fewer lanes open), a full
closure reduces it to zero.

- Inspection windows are part of the scenario/configuration, known to the
  simulation in advance. Whether a policy may use that knowledge is a
  policy property: `managed` MAY schedule or announce inspection into
  low-demand periods where the model allows; other policies take the
  closure as it comes.
- Vehicles MUST NOT be admitted beyond the reduced capacity during a
  partial closure, and MUST NOT be admitted at all during a full closure.
- Queueing caused by inspection is not the queueing policy's fault, but it
  is still delay experienced by vehicles. It MUST be included in delay
  metrics and additionally attributed via `closure_wait_ticks` so the two
  effects can be separated.

Service reading: inspection is a maintenance window, a deploy freeze, a
dependency upgrade — capacity you plan to lose. The interesting question
is whether admission control before the window (draining, deferring
low-value work, warning clients) beats discovering the closure with a
full queue.

## 7. Drawbridge Batching

A drawbridge opening is a periodic window in which road crossing stops
entirely so batch traffic ("boats") can pass underneath. Unlike
inspection, the opening serves other traffic rather than maintaining the
bridge; the cost to road vehicles is the same shape: zero capacity for a
window, a queue forms, then the queue discharges when the bridge lowers.

- During an opening, road admission MUST stop. Batch traffic itself is
  outside the vehicle metrics unless an implementation explicitly models
  it; if it does, batch throughput MUST be reported alongside road delay,
  not instead of it.
- The discharge after an opening is a synchronisation hazard: a queued
  fleet released at once is correlated load (Section 8). `managed` MAY
  coordinate batching with queue discharge — for example metering the
  release — and any such metering MUST show up as delay traded against
  amplitude.
- Opening frequency and duration are configuration. A scenario such as
  `drawbridge_rush` combines openings with a demand surge, which is when
  naive policies queue worst.

Service reading: the drawbridge is a batch window — a nightly ETL job, a
compaction, a bulk export — that monopolises the shared dependency on a
schedule. Road traffic is online requests. The design question is the
same as in real systems: how much online delay buys how much batch
progress, and who decided?

## 8. Resonance

### 8.1 The phenomenon being modelled

Soldiers break step on bridges because synchronised footfalls can excite
a structure's natural frequency. The service analogue is real even if the
physics is a metaphor: retries aligned by a fixed backoff, cron fleets on
the minute, and health-check herds produce load that is correlated in
time, and correlated load drives downstream systems into oscillation —
thundering herds, retry storms, metastable failures — at average loads
that look safe on a dashboard.

### 8.2 Model

The simulation carries an oscillation **amplitude** state variable:

- Amplitude **grows** with the synchronised fraction of deck load and
  with the load ratio: synchronised weight on a heavily loaded deck is
  the dangerous combination.
- Amplitude **decays** with damping, and with desync spacing: admissions
  staggered in time excite the oscillation less than admissions released
  together.
- Amplitude above a configured threshold constitutes **resonance
  danger**. Ticks spent above threshold MUST be counted
  (`resonance_danger_ticks`), and the peak MUST be reported
  (`max_amplitude`). Danger ticks are a safety metric like overload
  ticks: counted, never hidden, never averaged away.

Exact growth/decay coefficients and the danger threshold are
implementation parameters in `BridgeConfig`. An implementation MUST
document them, and a benchmark MUST NOT compare amplitudes across
different coefficient sets as if they were the same quantity.

### 8.3 Desync as a policy

`managed` includes resonance desync: staggering synchronised admissions
(jitter, spacing, metering after closures) so correlated arrivals do not
land on the deck in step. Desync costs delay by construction — holding a
vehicle to break step is waiting — so its benefit MUST be judged on
danger ticks and amplitude against the delay it adds. In scenarios without
synchronised load, desync SHOULD be a no-op or near-no-op; a policy that
pays delay for desync when nothing is synchronised is misconfigured, and
the `steady` scenario exists partly to catch that.

## 9. Admission Policies

Four policies are compared on identical seeded demand (Section 3.2):

### 9.1 `unlimited`

No load limit, no toll; admit everything immediately. Closures still
happen (physics). This is the control group: it shows what demand alone
does to the deck, including overload and resonance that other policies
exist to prevent. It will often win on delay. That is the point of
including it — and of reporting overload beside delay.

### 9.2 `fixed`

Hard load limit `L` plus a flat toll, FIFO admission. The simple,
predictable policy: safety is enforced, price does not adapt, order is
arrival order. FIFO is fair in one sense and blind in another: a heavy
low-value vehicle at the head of the queue blocks light urgent vehicles
behind it (head-of-line blocking), which `mixed_heavy` is designed to
expose.

### 9.3 `dynamic`

Load limit plus a congestion toll pricing queue/load (Section 5.1),
value-aware admission with aging (Section 5.3), and elasticity: low-value
vehicles may defer or abandon when the toll exceeds their value
(Section 5.2). Dynamic pricing should shed or defer exactly the load
that values crossing least, at the cost of abandonment and fairness
pressure that must be reported.

### 9.4 `managed`

Everything in `dynamic`, plus:

- resonance desync (Section 8.3);
- inspection scheduled/announced into low demand where the model allows
  (Section 6);
- drawbridge batching coordinated with queue discharge (Section 7).

`managed` is the most complex policy and therefore the one most able to
hide costs in mechanism. Its results MUST be read against `dynamic` (what
the extra mechanisms bought) and against `unlimited` (what safety cost in
delay), not in isolation.

## 10. Scenarios

`SCENARIOS` defines at least:

- `steady`: roughly constant demand near capacity. The sanity baseline;
  elaborate mechanisms should not hurt here.
- `surge`: a demand spike well above capacity. Tests queueing, pricing,
  and abandonment under overload pressure.
- `synchronised`: coordinated arrivals marching in step. Tests resonance
  (Section 8); the scenario where average load lies.
- `inspection_day`: inspection closures (Section 6) against otherwise
  ordinary demand. Tests closure handling and scheduling.
- `drawbridge_rush`: drawbridge openings (Section 7) combined with a
  surge. Tests batch-window queueing and discharge behaviour.
- `mixed_heavy`: heavy low-value bulk traffic mixed with light urgent
  traffic. Tests head-of-line blocking, value-aware admission, aging, and
  fairness.

Scenario parameters (arrival processes, weight/value distributions,
closure schedules) are implementation-defined but MUST be fixed per
scenario name, documented, and identical across policies for a given seed.

## 11. Metrics

`simulate(policy, scenario, seed=42, ticks=...)` returns a dict with at
least:

| Metric | Meaning |
|---|---|
| `spawned` | vehicles generated |
| `completed` | vehicles that finished crossing |
| `abandoned` | vehicles that left unserved (elasticity/deadline) |
| `deadline_misses` | vehicles completing after, or abandoning at, deadline |
| `mean_delay` | mean delay in ticks |
| `p95_delay` | 95th-percentile delay in ticks |
| `max_delay` | worst delay in ticks |
| `max_load_ratio` | peak deck load / `L` |
| `overload_ticks` | ticks with load ratio > 1.0 |
| `resonance_danger_ticks` | ticks with amplitude above threshold |
| `max_amplitude` | peak resonance amplitude |
| `toll_revenue` | total tolls collected |
| `mean_toll` | mean toll per completed crossing |
| `jain_fairness` | Jain index over classes or value bands |
| `closure_wait_ticks` | waiting attributable to closures/openings |

**Delay** is completion tick minus free-flow completion tick
(arrival + crossing duration), in ticks. Delay therefore measures what
the bridge and the policy added, not the crossing itself.

Reporting rules:

- Safety metrics (`overload_ticks`, `resonance_danger_ticks`,
  `max_load_ratio`, `max_amplitude`) MUST be reported wherever delay is
  reported. A delay-only table is non-conformant.
- Loss metrics (`abandoned`, `deadline_misses`) MUST be reported wherever
  throughput (`completed`) is reported.
- Benchmarks MUST run at least 5 seeds per (policy, scenario) pair and
  report aggregates over seeds, not a single cherry-picked seed. The
  bench in this repository refuses to fabricate results when the core
  simulation is absent (exit code 2, no results file written).

## 12. Mapping to Cross-Service Links

| Bridge model | Cross-service reading |
|---|---|
| Bridge | Shared dependency / link: a database, a downstream API, a connection pool, a rate-limited third party |
| Vehicle | One request / job wanting the dependency |
| Weight | Request cost: CPU, memory, fan-out, lock hold, payload size |
| Value | Request worth: priority class, revenue, user-facing vs background |
| Load limit `L` | Safe concurrency / capacity of the dependency |
| Deck load | Current in-flight cost against that capacity |
| Overload | Dependency saturation: the regime where latency and errors compound |
| Toll | Admission price: quota cost, token bucket charge, priority budget spend |
| Congestion toll | Price that rises with queue/load: adaptive quota, load-shedding signal clients can react to |
| Defer / abandon | Client backs off, serves stale, or drops optional work when priced out |
| Inspection closure | Maintenance window, deploy, dependency upgrade, partial outage by plan |
| Drawbridge opening | Batch window: ETL, compaction, bulk export monopolising the dependency |
| Boats | Batch jobs that the window exists to serve |
| Synchronised load | Retry storms, cron fleets, health-check herds, cache-expiry stampedes |
| Resonance amplitude | Oscillation state: metastable failure pressure from correlated load |
| Desync / stagger | Jittered backoff, randomised cron offsets, metered release after an outage |
| Aging | Anti-starvation: low-priority work eventually runs |
| Jain fairness | Whether classes/tenants share the dependency equitably |

The mapping is an analogy for design discussion. It does not claim that
services are bridges, that tolls should be literal money between internal
services, or that resonance coefficients transfer to any real system.

## 13. Abuse and Adversarial Behaviour

Any admission system that prices by declared value and weight invites
gaming. The simulation assumes honest declarations; real deployments must
not. Known abuse shapes:

### 13.1 Value lying

If admission prefers high declared value, clients inflate value. Every
request becomes "urgent", value-aware admission degenerates to FIFO with
extra steps, and genuinely urgent traffic loses its protection.
Mitigations in real systems include charging against a budget (declaring
high value costs quota), auditing declared vs realised value, and capping
the share any one client can claim. In this simulation, value lying is
out of scope for the core policies and MUST be named as an assumption
whenever results are quoted.

### 13.2 Toll evasion and Sybil splitting

If tolls or limits apply per vehicle, a client can split one heavy
request into many light ones (Sybil splitting) to slip under a weight
threshold, dodge a per-vehicle toll, or multiply its FIFO positions.
Per-identity accounting, weight-based (not count-based) pricing, and
minimum charges per admission reduce the gain. The model prices by
crossing and limits by total weight, which blunts splitting against the
load limit, but a per-vehicle flat toll remains splittable in principle
and that weakness SHOULD be acknowledged when `fixed` is discussed.

### 13.3 Synchronisation as attack

Synchronised load need not be accidental. An adversary (or a misconfigured
fleet, which is operationally identical) that aligns arrivals can drive
amplitude into the danger zone at modest average load — a resonance
attack that rate limiters tuned on averages will miss. Defences are the
`managed` mechanisms: desync spacing, jitter, metering discharge after
closures, and monitoring correlation, not just volume. Conversely, desync
itself can be abused if an attacker can force the bridge to hold honest
traffic by faking synchronisation; spacing budgets SHOULD be bounded so
the cure cannot become a denial of service.

### 13.4 Other gaming

- **Weight under-reporting**: declaring light, crossing heavy. Real
  systems meter actual cost after the fact and settle up; the simulation
  trusts declared weight.
- **Deadline theatre**: declaring false deadlines to jump the queue.
  Aging plus bounded deadline preference limits the gain.
- **Queue flooding**: many low-value vehicles to dilute fairness metrics
  or exhaust aging. Per-client share caps are the usual answer.
- **Closure timing**: bursting just before an announced inspection to
  force either overload or mass deadline misses. Announced windows help
  honest clients plan and help attackers aim; both effects are real.

## 14. Security Considerations

This is a simulation; it has no wire protocol, no credentials, and no
network surface. The security content is the abuse analysis in Section 13
and a warning: do not lift toll, limit, or desync parameters from a
simulation into a production admission controller without load testing,
abuse modelling against your actual clients, and a rollback plan.
Parameters that are safe against seeded synthetic demand say nothing about
adversarial demand.

## 15. Honest Limits

- **Simulation only.** No real bridge, service, or traffic was measured.
  Every number this project produces is a property of the model and its
  parameters, not of the world.
- **Resonance is a metaphor with a state variable.** Amplitude growth and
  decay coefficients are chosen, not measured. Danger ticks compare
  policies inside the model; they do not predict structural or system
  failure outside it.
- **Elasticity is assumed.** That low-value traffic defers or abandons
  when priced out, and at what rate, is an input. Real clients retry,
  escalate, complain, or route around — sometimes increasing load.
- **Honest declarations are assumed** (Section 13). Value, weight, and
  deadlines are taken at face value.
- **Identical seeded demand** makes policy comparison fair and also
  artificial: real demand reacts to the policy (clients adapt, retry
  differently, leave). The simulation captures only the modelled
  elasticity reaction.
- **Tick discretisation** quantises arrivals, crossings, and closures.
  Effects smaller than a tick, and ordering within a tick, are modelling
  artefacts.
- **Single bridge.** No routing choice, no alternative path, no network
  of bridges. Real admission problems often have somewhere else to go.
- **Fairness is one index.** Jain's index over classes or value bands
  summarises distribution; it does not decide what distribution is just.
- **Benchmarks need the core.** The bench refuses (exit 2, no fabricated
  results file) when the simulation core is absent. Numbers in any
  results file must come from running the merged core, never from
  expectation, interpolation, or this document.
- Policies that lose on some metric in some scenario are expected.
  `unlimited` winning delay while overloading, or `managed` paying delay
  for desync that a scenario did not need, are findings, not bugs to be
  tuned away silently. Honest losses belong in the README next to wins.

## 16. IANA Considerations

None. This document requests no allocations and, not being an IETF
document, could not receive any.

## 17. References

- `CONTRACT.md` in this repository — the binding contract for model,
  policies, scenarios, metrics, and slice ownership.
- RFC 2119 / RFC 8174 — key words for requirement levels (cited for
  terminology only).
- Jain, R., Chiu, D., Hawe, W. — "A Quantitative Measure of Fairness and
  Discrimination for Resource Allocation in Shared Computer Systems"
  (Jain's fairness index).
- The `bench/` and `bin/bridge` tools in this repository — how the
  metrics in Section 11 are produced and refused-when-absent.
