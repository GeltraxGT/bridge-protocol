"""Slice B tests: SPEC presence, CLI/bench refusal without core, and
CLI/bench success against a throwaway fake core in a temp directory.

The refusal tests copy bin/bridge and bench/bench.py into a temp tree
with no bridge package, so they stay valid after the real core merges.
The fake core exists only inside the temp dir to exercise the success
path; no fabricated results are committed to the repository.
"""

import importlib.util
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent

POLICIES = ["unlimited", "fixed", "dynamic", "managed"]
SCENARIOS = [
    "steady",
    "surge",
    "synchronised",
    "inspection_day",
    "drawbridge_rush",
    "mixed_heavy",
]

FAKE_CORE = '''
"""Throwaway test double for the bridge core (temp dir only)."""

POLICIES = %r
SCENARIOS = %r


def simulate(policy, scenario, seed=42, ticks=1000):
    return {
        "spawned": 10,
        "completed": 9,
        "abandoned": 1,
        "deadline_misses": 0,
        "mean_delay": 1.5,
        "p95_delay": 3.0,
        "max_delay": 4,
        "max_load_ratio": 0.9,
        "overload_ticks": 0,
        "resonance_danger_ticks": 0,
        "max_amplitude": 0.1,
        "toll_revenue": 12.0,
        "mean_toll": 1.333,
        "jain_fairness": 0.95,
        "closure_wait_ticks": 2,
    }
''' % (POLICIES, SCENARIOS)


def make_tree(with_fake_core=False):
    """Temp repo-shaped tree holding copies of bin/bridge + bench/bench.py."""
    tmp = tempfile.mkdtemp(prefix="bridge-slice-b-")
    root = pathlib.Path(tmp)
    (root / "bin").mkdir()
    (root / "bench").mkdir()
    shutil.copy(ROOT / "bin" / "bridge", root / "bin" / "bridge")
    shutil.copy(ROOT / "bench" / "bench.py", root / "bench" / "bench.py")
    if with_fake_core:
        pkg = root / "bridge"
        pkg.mkdir()
        (pkg / "__init__.py").write_text(FAKE_CORE)
    return root


def run(root, *argv):
    return subprocess.run(
        [sys.executable] + [str(a) for a in argv],
        cwd=str(root),
        capture_output=True,
        text=True,
        timeout=60,
    )


class SpecTest(unittest.TestCase):
    def test_spec_present_and_covers_contract_topics(self):
        spec_path = ROOT / "SPEC.md"
        self.assertTrue(spec_path.exists(), "SPEC.md missing")
        spec = spec_path.read_text().lower()
        for needle in [
            "not an ietf",
            "load limit",
            "toll",
            "inspection",
            "drawbridge",
            "resonance",
            "cross-service",
            "value lying",
            "sybil",
            "synchronisation as attack",
            "honest limits",
            "simulation only",
            "unlimited",
            "fixed",
            "dynamic",
            "managed",
        ] + SCENARIOS:
            self.assertIn(needle, spec, "SPEC.md missing topic: %s" % needle)


class BenchModuleTest(unittest.TestCase):
    def load_bench(self):
        spec = importlib.util.spec_from_file_location(
            "bridge_bench", ROOT / "bench" / "bench.py"
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_bench_defaults_cover_all_policies_scenarios_and_seeds(self):
        bench = self.load_bench()
        self.assertEqual(bench.POLICIES, POLICIES)
        self.assertEqual(bench.SCENARIOS, SCENARIOS)
        self.assertGreaterEqual(len(bench.SEEDS), 5)

    def test_results_json_not_committed_in_slice_b(self):
        # Integration generates results.json against the merged core;
        # slice B must not ship one. (If a later slice commits real
        # results, update this test in that slice.)
        if (ROOT / "bridge").exists():
            self.skipTest("core merged; results.json may be generated")
        self.assertFalse((ROOT / "bench" / "results.json").exists())


class RefusalWithoutCoreTest(unittest.TestCase):
    def setUp(self):
        self.root = make_tree(with_fake_core=False)
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def test_bench_refuses_exit_2_and_writes_no_file(self):
        proc = run(self.root, self.root / "bench" / "bench.py")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("absent", proc.stderr.lower())
        self.assertFalse((self.root / "bench" / "results.json").exists())

    def test_cli_demo_refuses_exit_2(self):
        proc = run(self.root, self.root / "bin" / "bridge", "demo")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("absent", proc.stderr.lower())

    def test_cli_sim_refuses_exit_2(self):
        proc = run(
            self.root,
            self.root / "bin" / "bridge",
            "sim",
            "--policy",
            "dynamic",
            "--scenario",
            "surge",
        )
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("absent", proc.stderr.lower())

    def test_cli_bench_refuses_exit_2_and_writes_no_file(self):
        proc = run(self.root, self.root / "bin" / "bridge", "bench")
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertFalse((self.root / "bench" / "results.json").exists())

    def test_cli_bad_usage_exit_2(self):
        proc = run(self.root, self.root / "bin" / "bridge", "sim",
                   "--policy", "warp-drive")
        self.assertEqual(proc.returncode, 2)
        proc = run(self.root, self.root / "bin" / "bridge")
        self.assertEqual(proc.returncode, 2)


class SuccessWithCoreTest(unittest.TestCase):
    def setUp(self):
        self.root = make_tree(with_fake_core=True)
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def test_cli_sim_exit_0_json_metrics(self):
        proc = run(
            self.root,
            self.root / "bin" / "bridge",
            "sim",
            "--policy",
            "managed",
            "--scenario",
            "synchronised",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["policy"], "managed")
        self.assertEqual(payload["scenario"], "synchronised")
        self.assertEqual(payload["metrics"]["completed"], 9)

    def test_cli_demo_exit_0_explains_counters(self):
        proc = run(self.root, self.root / "bin" / "bridge", "demo")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("simulation only", proc.stdout.lower())
        self.assertIn("resonance_danger_ticks", proc.stdout)

    def test_bench_exit_0_writes_all_policies_scenarios_seeds(self):
        proc = run(self.root, self.root / "bench" / "bench.py")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        results = json.loads(
            (self.root / "bench" / "results.json").read_text()
        )
        self.assertEqual(results["policies"], POLICIES)
        self.assertEqual(results["scenarios"], SCENARIOS)
        self.assertGreaterEqual(len(results["seeds"]), 5)
        self.assertEqual(
            len(results["runs"]),
            len(POLICIES) * len(SCENARIOS) * len(results["seeds"]),
        )
        self.assertEqual(
            len(results["summary"]), len(POLICIES) * len(SCENARIOS)
        )

    def test_cli_bench_exit_0(self):
        proc = run(self.root, self.root / "bin" / "bridge", "bench")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue((self.root / "bench" / "results.json").exists())


if __name__ == "__main__":
    unittest.main()
