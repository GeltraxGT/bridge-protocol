#!/usr/bin/env python3
"""Benchmark Bridge Protocol policies x scenarios over multiple seeds.

Simulation only. Writes ``bench/results.json`` next to this file, containing
only metrics actually returned by the core simulation
(``bridge.simulate`` per CONTRACT.md).

If the core is absent or does not expose ``simulate``, this script refuses:
it exits 2 and writes no results file. It never fabricates numbers.

Exit codes: 0 success, 2 refusal (core absent / bad usage), 1 runtime error.
Python standard library only.
"""

import argparse
import json
import pathlib
import statistics
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
RESULTS_PATH = pathlib.Path(__file__).resolve().parent / "results.json"

# Contract-fixed policy and scenario names (CONTRACT.md). When the core is
# present its SCENARIOS / POLICIES, if exposed, take precedence for the sweep.
POLICIES = ["unlimited", "fixed", "dynamic", "managed"]
SCENARIOS = [
    "steady",
    "surge",
    "synchronised",
    "inspection_day",
    "drawbridge_rush",
    "mixed_heavy",
]
SEEDS = [42, 43, 44, 45, 46]  # >= 5 seeds, per contract

METRIC_KEYS = [
    "spawned",
    "completed",
    "abandoned",
    "deadline_misses",
    "mean_delay",
    "p95_delay",
    "max_delay",
    "max_load_ratio",
    "overload_ticks",
    "resonance_danger_ticks",
    "max_amplitude",
    "toll_revenue",
    "mean_toll",
    "jain_fairness",
    "closure_wait_ticks",
]


class CoreAbsentError(Exception):
    """Raised when the bridge core simulation cannot be imported."""


def load_core():
    """Return (simulate, policies, scenarios) from the bridge core.

    Raises CoreAbsentError if the core package or its ``simulate``
    entry point is missing. Tries ``bridge.simulate`` first (the contract
    API), then ``bridge.sim.simulate``.
    """
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    try:
        import bridge
    except Exception as exc:  # ImportError and any package-init failure
        raise CoreAbsentError(
            "bridge core is absent (cannot import 'bridge': %s). "
            "Refusing to fabricate benchmark results." % exc
        ) from exc

    simulate = getattr(bridge, "simulate", None)
    if simulate is None:
        try:
            from bridge.sim import simulate as sim_simulate
        except Exception as exc:
            raise CoreAbsentError(
                "bridge core is present but exposes no simulate() "
                "(neither bridge.simulate nor bridge.sim.simulate: %s). "
                "Refusing to fabricate benchmark results." % exc
            ) from exc
        simulate = sim_simulate
    if not callable(simulate):
        raise CoreAbsentError(
            "bridge.simulate is not callable. "
            "Refusing to fabricate benchmark results."
        )

    policies = _names(getattr(bridge, "POLICIES", None)) or list(POLICIES)
    scenarios = _names(getattr(bridge, "SCENARIOS", None)) or list(SCENARIOS)
    return simulate, policies, scenarios


def _names(value):
    """Normalise a core POLICIES/SCENARIOS export to a list of names."""
    if value is None:
        return None
    if isinstance(value, dict):
        names = list(value.keys())
    elif isinstance(value, (list, tuple, set)):
        names = list(value)
    else:
        return None
    names = [str(n) for n in names]
    return names or None


def run_bench(simulate, policies, scenarios, seeds):
    """Run every policy x scenario x seed; return (runs, summary)."""
    runs = []
    for scenario in scenarios:
        for policy in policies:
            for seed in seeds:
                metrics = simulate(policy, scenario, seed=seed)
                if not isinstance(metrics, dict):
                    raise TypeError(
                        "simulate(%r, %r, seed=%r) returned %r, expected dict"
                        % (policy, scenario, seed, type(metrics).__name__)
                    )
                runs.append(
                    {
                        "policy": policy,
                        "scenario": scenario,
                        "seed": seed,
                        "metrics": metrics,
                    }
                )
    return runs, summarise(runs)


def summarise(runs):
    """Mean of each numeric metric per (scenario, policy) over seeds."""
    groups = {}
    for run in runs:
        groups.setdefault((run["scenario"], run["policy"]), []).append(run)
    summary = []
    for (scenario, policy) in sorted(groups):
        group = groups[(scenario, policy)]
        means = {}
        keys = set()
        for run in group:
            keys.update(run["metrics"].keys())
        for key in sorted(keys):
            values = [
                run["metrics"][key]
                for run in group
                if isinstance(run["metrics"].get(key), (int, float))
                and not isinstance(run["metrics"].get(key), bool)
            ]
            if values:
                means[key] = statistics.fmean(values)
        summary.append(
            {
                "scenario": scenario,
                "policy": policy,
                "seeds": [run["seed"] for run in group],
                "mean_metrics": means,
            }
        )
    return summary


def write_results(runs, summary, policies, scenarios, seeds, path=RESULTS_PATH):
    payload = {
        "simulation_only": True,
        "note": (
            "Bridge Protocol simulation benchmark. Every number was "
            "returned by bridge.simulate in this run; see SPEC.md for "
            "model, metrics, and honest limits."
        ),
        "policies": list(policies),
        "scenarios": list(scenarios),
        "seeds": list(seeds),
        "runs": runs,
        "summary": summary,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    return path


def print_summary(summary):
    for row in summary:
        m = row["mean_metrics"]
        print(
            "%-16s %-10s completed=%s abandoned=%s mean_delay=%s "
            "overload_ticks=%s resonance_danger_ticks=%s jain_fairness=%s"
            % (
                row["scenario"],
                row["policy"],
                _fmt(m.get("completed")),
                _fmt(m.get("abandoned")),
                _fmt(m.get("mean_delay")),
                _fmt(m.get("overload_ticks")),
                _fmt(m.get("resonance_danger_ticks")),
                _fmt(m.get("jain_fairness")),
            )
        )


def _fmt(value):
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return "%.3f" % value
    return str(value)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Benchmark all Bridge Protocol policies x scenarios over "
            ">=5 seeds and write bench/results.json. Refuses (exit 2, "
            "no file written) if the bridge core is absent."
        )
    )
    parser.add_argument(
        "--policy",
        choices=POLICIES,
        default=None,
        help="run only this policy (default: all policies)",
    )
    parser.add_argument(
        "--scenario",
        choices=SCENARIOS,
        default=None,
        help="run only this scenario (default: all scenarios)",
    )
    parser.add_argument(
        "--seeds",
        type=int,
        nargs="+",
        default=None,
        metavar="SEED",
        help="seeds to run (default: %s); at least 5 required"
        % " ".join(str(s) for s in SEEDS),
    )
    args = parser.parse_args(argv)

    seeds = list(args.seeds) if args.seeds else list(SEEDS)
    if len(seeds) < 5:
        parser.error("at least 5 seeds are required (got %d)" % len(seeds))

    try:
        simulate, policies, scenarios = load_core()
    except CoreAbsentError as exc:
        print("bench: %s" % exc, file=sys.stderr)
        return 2

    if args.policy:
        policies = [args.policy]
    if args.scenario:
        scenarios = [args.scenario]

    try:
        runs, summary = run_bench(simulate, policies, scenarios, seeds)
        path = write_results(runs, summary, policies, scenarios, seeds)
    except Exception as exc:
        print("bench: error: %s" % exc, file=sys.stderr)
        return 1

    print_summary(summary)
    print(
        "bench: %d runs (%d policies x %d scenarios x %d seeds) -> %s"
        % (len(runs), len(policies), len(scenarios), len(seeds), path)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
