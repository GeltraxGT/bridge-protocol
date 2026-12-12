# Bridge Protocol

Cross-service bridges with load limits, congestion tolls, inspection
closures, drawbridge openings for batch traffic, and resonance danger from
synchronised load.

**Live demo:** https://geltraxgt.github.io/bridge-protocol/
**Spec:** [SPEC.md](SPEC.md) · **Contract:** [CONTRACT.md](CONTRACT.md)

![Demo — managed policy, synchronised herd, deck at the limit but safe](docs/screenshots/demo.png)
![Unlimited policy — overload and resonance danger, in words](docs/screenshots/resonance.png)
![Drawbridge scenario under the managed policy](docs/screenshots/bridge.gif)

## The idea

A shared link between services is a bridge. Requests are vehicles: each has
a weight (cost), a value, maybe a deadline, and some arrive marching in
step — retry herds, cron fleets, health-check storms. Admit everything and
the deck overloads; let synchronised load excite it and the deck resonates.
Closures happen regardless of policy: inspection windows (maintenance) and
drawbridge openings (batch windows) stop the road, queues form, then
discharge.

Four admission policies face **identical seeded demand**:

- **unlimited** — no limit, no toll, admit everyone. Closures still happen:
  physics is not a policy.
- **fixed** — hard load limit, flat toll, first-in-first-out.
- **dynamic** — load limit plus a congestion toll that rises with queue and
  deck load; low-value requests defer or abandon (counted, never hidden);
  aging so nobody starves forever.
- **managed** — dynamic plus resonance desync (synchronised admissions are
  staggered and sync load is capped), inspection windows shifted into
  demand lulls, and drawbridge openings batched less often for longer.

## Benchmark (real run, `bench/results.json`)

4 policies × 6 scenarios × 5 seeds (42–46), 600-tick arrival horizon.
Means across seeds. Delay is ticks beyond free-flow crossing.

| scenario | policy | completed | abandoned | mean delay | deadline misses | max load ratio | overload ticks | resonance danger | Jain |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| steady | unlimited | 258.8 | 0.0 | 0.23 | 0.0 | 1.46 | 18.4 | 0.0 | 1.000 |
| steady | fixed | 245.0 | 13.8 | 0.27 | 0.0 | 0.98 | 0.0 | 0.0 | 0.977 |
| steady | dynamic | 258.8 | 0.0 | 0.37 | 0.0 | 1.00 | 0.0 | 0.0 | 1.000 |
| steady | managed | 258.8 | 0.0 | 0.48 | 0.0 | 1.00 | 0.0 | 0.0 | 0.999 |
| surge | unlimited | 648.6 | 0.0 | 0.34 | 0.0 | 5.42 | 202.4 | 1.2 | 1.000 |
| surge | fixed | 618.2 | 30.4 | 67.38 | 54.0 | 1.00 | 0.0 | 0.0 | 0.869 |
| surge | dynamic | 588.4 | 60.2 | 22.86 | 5.8 | 1.00 | 0.0 | 0.0 | 0.704 |
| surge | managed | 592.2 | 56.4 | 22.05 | 5.2 | 1.00 | 0.0 | 0.0 | 0.710 |
| synchronised | unlimited | 426.8 | 0.0 | 0.74 | 0.0 | 3.57 | 94.2 | 187.4 | 1.000 |
| synchronised | fixed | 412.4 | 14.4 | 3.90 | 0.0 | 1.00 | 0.0 | 189.4 | 0.974 |
| synchronised | dynamic | 426.8 | 0.0 | 3.49 | 0.0 | 1.00 | 0.0 | 204.8 | 0.975 |
| synchronised | **managed** | 426.4 | 0.4 | 12.67 | 0.0 | 1.00 | 0.0 | **0.0** | 0.874 |
| inspection_day | unlimited | 486.0 | 0.0 | 1.18 | 0.0 | 4.21 | 211.6 | 1.2 | 1.000 |
| inspection_day | fixed | 460.8 | 25.2 | 8.28 | 1.4 | 1.00 | 18.2 | 0.0 | 0.939 |
| inspection_day | dynamic | 483.8 | 2.2 | 10.88 | 0.0 | 1.00 | 22.6 | 0.0 | 0.886 |
| inspection_day | managed | 485.6 | 0.4 | 11.41 | 0.0 | 1.00 | 9.6 | 0.0 | 0.885 |
| drawbridge_rush | unlimited | 667.4 | 0.0 | 3.73 | 0.0 | 7.07 | 286.4 | 10.4 | 1.000 |
| drawbridge_rush | fixed | 636.6 | 30.8 | 87.67 | 70.6 | 1.00 | 0.0 | 0.0 | 0.869 |
| drawbridge_rush | dynamic | 602.6 | 64.8 | 30.74 | 5.4 | 1.00 | 0.0 | 1.4 | 0.695 |
| drawbridge_rush | managed | 612.0 | 55.4 | 29.17 | 3.8 | 1.00 | 0.0 | 0.0 | 0.720 |
| mixed_heavy | unlimited | 309.4 | 0.0 | 0.29 | 0.0 | 2.41 | 114.4 | 0.2 | 1.000 |
| mixed_heavy | fixed | 272.4 | 37.0 | 0.89 | 0.0 | 1.00 | 0.0 | 0.0 | 0.975 |
| mixed_heavy | dynamic | 309.4 | 0.0 | 2.35 | 0.0 | 1.00 | 0.0 | 0.0 | 0.992 |
| mixed_heavy | managed | 309.4 | 0.0 | 2.53 | 0.0 | 1.00 | 0.0 | 0.0 | 0.991 |

## Honest reading

- **Unlimited is fastest everywhere — and unsafe everywhere.** Peak load
  reaches 7.07× the safe limit in drawbridge rush, 5.42× in surge, with
  hundreds of overload ticks. Even steady traffic overloads 18 ticks.
  Safety is what the other policies buy, and they pay in delay,
  abandonment, or fairness.
- **A load limit alone does not stop resonance.** Fixed and dynamic hold
  the deck at the limit yet still resonate for ~190–205 danger ticks under
  synchronised load. Only managed desync brings danger to **0** — at mean
  delay 12.67 vs dynamic's 3.49. Breaking step costs time.
- **Congestion tolls protect deadlines by shedding the low-value.**
  In surge, dynamic cuts deadline misses 54.0 → 5.8 and mean delay
  67.4 → 22.9 vs fixed, but abandons 60.2 vs 30.4 and Jain fairness
  falls 0.869 → 0.704. The toll is a transfer, not a score; who gets
  priced out is the real question.
- **Inspection still bites managed.** Shifting windows into lulls cuts
  overload ticks 22.6 → 9.6 vs dynamic, but mean delay rises 10.88 →
  11.41, and limited policies can still overload when capacity drops
  under an already-loaded deck. Physics again.
- **Drawbridge batching helps, modestly.** Managed deadline misses fall
  5.4 → 3.8 vs dynamic, while fixed FIFO collapses (mean delay 87.7,
  70.6 deadline misses) when queues discharge blindly.
- In steady traffic all the machinery is mostly overhead: managed is
  slowest of the safe policies (0.48 vs fixed 0.27) for no safety gain
  that dynamic didn't already provide.

## Run it

```sh
./bin/bridge demo
./bin/bridge sim --policy managed --scenario synchronised
./bin/bridge bench        # writes bench/results.json
python3 -m unittest discover -s tests
```

Python 3.10+ standard library only. Exit codes: 0 ok, 2 usage/core
absent (bench refuses rather than fabricating results), 1 runtime error.

## Honest limits

Simulation only: tick-quantised crossing, invented demand classes
(bulk/standard/urgent), chosen constants, a scalar resonance model
(sync-fraction × load² drive with damping) that is a metaphor with precise
rules, not structural engineering. Value and weight are trusted as
declared — value lying, toll evasion by splitting, and synchronisation as
an attack are discussed in [SPEC.md](SPEC.md), not solved. No transport,
auth, persistence, or multi-bridge routing. The demo is a labelled
in-browser simulation mirroring the rules; its numbers will not match the
Python benchmark exactly.

## Future work

Adaptive toll controllers, per-tenant fairness floors, signed weight/value
attestation, multi-bridge route choice, second implementation against
SPEC.md.

MIT licensed.
