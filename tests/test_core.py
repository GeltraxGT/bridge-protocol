import unittest
from dataclasses import replace

from bridge import (
    POLICIES,
    SCENARIOS,
    BridgeConfig,
    Vehicle,
    default_config,
    generate_demand,
    simulate,
)

EXPECTED_KEYS = {
    "spawned",
    "completed",
    "abandoned",
    "unfinished",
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
}

LIMITED = ("fixed", "dynamic", "managed")


class ContractSurfaceTest(unittest.TestCase):
    def test_scenarios_and_policies(self):
        self.assertEqual(
            SCENARIOS,
            (
                "steady",
                "surge",
                "synchronised",
                "inspection_day",
                "drawbridge_rush",
                "mixed_heavy",
            ),
        )
        self.assertEqual(POLICIES, ("unlimited", "fixed", "dynamic", "managed"))

    def test_defaults(self):
        self.assertIsInstance(default_config(), BridgeConfig)
        self.assertGreater(default_config().load_limit, 0)
        vehicle = Vehicle()
        self.assertGreater(vehicle.weight, 0)
        self.assertGreater(vehicle.crossing_ticks, 0)

    def test_metric_keys(self):
        metrics = simulate("dynamic", "steady", ticks=120)
        self.assertEqual(set(metrics), EXPECTED_KEYS)

    def test_unknown_policy_and_scenario_rejected(self):
        with self.assertRaises(ValueError):
            simulate("teleport", "steady")
        with self.assertRaises(ValueError):
            simulate("fixed", "rush_hour")


class DeterminismTest(unittest.TestCase):
    def test_deterministic_per_policy_scenario_seed(self):
        for policy in POLICIES:
            first = simulate(policy, "surge", seed=7, ticks=300)
            second = simulate(policy, "surge", seed=7, ticks=300)
            self.assertEqual(first, second)

    def test_seed_changes_demand(self):
        self.assertNotEqual(
            generate_demand("steady", seed=1, ticks=200),
            generate_demand("steady", seed=2, ticks=200),
        )

    def test_identical_demand_across_policies(self):
        demand = generate_demand("synchronised", seed=42)
        self.assertEqual(demand, generate_demand("synchronised", seed=42))
        self.assertTrue(any(v.synchronised for v in demand))
        for scenario in ("steady", "surge", "synchronised", "mixed_heavy"):
            spawned = {
                simulate(policy, scenario)["spawned"] for policy in POLICIES
            }
            self.assertEqual(len(spawned), 1, scenario)


class SafetyTest(unittest.TestCase):
    def test_limited_policies_respect_load_limit(self):
        # Outside inspection partial closures (where capacity drops under
        # vehicles already on deck), a limited policy must never overload.
        for scenario in ("steady", "surge", "synchronised", "drawbridge_rush",
                         "mixed_heavy"):
            for policy in LIMITED:
                metrics = simulate(policy, scenario)
                self.assertEqual(metrics["overload_ticks"], 0, (policy, scenario))
                self.assertLessEqual(
                    metrics["max_load_ratio"], 1.0 + 1e-9, (policy, scenario)
                )

    def test_unlimited_is_unsafe_under_surge_and_synchronised(self):
        for scenario in ("surge", "synchronised"):
            metrics = simulate("unlimited", scenario)
            self.assertGreater(metrics["overload_ticks"], 0, scenario)
            self.assertGreater(metrics["max_load_ratio"], 1.5, scenario)
            # ...but it is fast: the danger is the price of the speed.
            self.assertLess(metrics["mean_delay"], 2.0, scenario)

    def test_inspection_capacity_drop_can_overload_limited_policies(self):
        # Physics exception, counted not hidden: capacity drops under a
        # loaded deck. Managed pre-holding reduces but need not erase it.
        dynamic = simulate("dynamic", "inspection_day")
        managed = simulate("managed", "inspection_day")
        self.assertGreater(dynamic["overload_ticks"], 0)
        self.assertLess(managed["overload_ticks"], dynamic["overload_ticks"])


class ResonanceTest(unittest.TestCase):
    def test_synchronised_resonance_exceeds_steady(self):
        for policy in ("unlimited", "fixed", "dynamic"):
            sync = simulate(policy, "synchronised")
            steady = simulate(policy, "steady")
            self.assertGreater(
                sync["resonance_danger_ticks"],
                steady["resonance_danger_ticks"],
                policy,
            )
            self.assertGreater(sync["max_amplitude"], steady["max_amplitude"], policy)

    def test_load_limit_alone_does_not_stop_resonance(self):
        # Fixed/dynamic respect the load limit yet still resonate: the
        # synchronised fraction, not just total load, drives amplitude.
        for policy in ("fixed", "dynamic"):
            metrics = simulate(policy, "synchronised")
            self.assertEqual(metrics["overload_ticks"], 0, policy)
            self.assertGreater(metrics["resonance_danger_ticks"], 0, policy)

    def test_managed_desync_suppresses_resonance_at_delay_cost(self):
        dynamic = simulate("dynamic", "synchronised")
        managed = simulate("managed", "synchronised")
        self.assertLess(
            managed["resonance_danger_ticks"], dynamic["resonance_danger_ticks"]
        )
        self.assertLess(managed["max_amplitude"], dynamic["max_amplitude"])
        self.assertGreater(managed["mean_delay"], dynamic["mean_delay"])


class TollTest(unittest.TestCase):
    def test_flat_toll_elasticity(self):
        cfg = default_config()
        free = simulate("fixed", "steady", config=replace(cfg, flat_toll=0.0))
        pricey = simulate("fixed", "steady", config=replace(cfg, flat_toll=6.0))
        self.assertEqual(free["abandoned"], 0)
        self.assertGreater(pricey["abandoned"], free["abandoned"])
        self.assertGreater(pricey["toll_revenue"], 0)

    def test_congestion_toll_elasticity(self):
        cfg = default_config()
        cheap = simulate(
            "dynamic", "surge",
            config=replace(cfg, toll_queue_k=0.0, toll_load_k=0.0),
        )
        steep = simulate(
            "dynamic", "surge", config=replace(cfg, toll_queue_k=0.5)
        )
        self.assertGreater(steep["abandoned"], cheap["abandoned"])

    def test_unlimited_charges_no_toll(self):
        metrics = simulate("unlimited", "surge")
        self.assertEqual(metrics["toll_revenue"], 0.0)
        self.assertEqual(metrics["mean_toll"], 0.0)
        self.assertEqual(metrics["abandoned"], 0)


class AdmissionTest(unittest.TestCase):
    def test_dynamic_protects_deadlines_better_than_fifo(self):
        fixed = simulate("fixed", "surge")
        dynamic = simulate("dynamic", "surge")
        self.assertLess(dynamic["deadline_misses"], fixed["deadline_misses"])
        self.assertLess(dynamic["mean_delay"], fixed["mean_delay"])

    def test_aging_prevents_starvation(self):
        cfg = default_config()
        no_aging = simulate(
            "dynamic", "surge", config=replace(cfg, aging_rate=0.0)
        )
        aging = simulate("dynamic", "surge")
        self.assertGreaterEqual(aging["completed"], no_aging["completed"])
        self.assertLess(aging["max_delay"], no_aging["max_delay"])

    def test_mixed_heavy_everyone_eventually_crosses_under_dynamic(self):
        metrics = simulate("dynamic", "mixed_heavy")
        self.assertEqual(metrics["unfinished"], 0)
        self.assertEqual(
            metrics["completed"] + metrics["abandoned"], metrics["spawned"]
        )


class ClosureTest(unittest.TestCase):
    def test_closures_hurt(self):
        cfg = default_config()
        with_closures = simulate("fixed", "inspection_day")
        without = simulate(
            "fixed", "inspection_day",
            config=replace(cfg, inspection_period=-1, drawbridge_period=-1),
        )
        self.assertGreater(with_closures["closure_wait_ticks"], 0)
        self.assertEqual(without["closure_wait_ticks"], 0)
        self.assertGreater(with_closures["mean_delay"], without["mean_delay"])

    def test_drawbridge_queues_form(self):
        rush = simulate("fixed", "drawbridge_rush")
        steady = simulate("fixed", "steady")
        self.assertGreater(rush["closure_wait_ticks"], steady["closure_wait_ticks"])
        self.assertGreater(rush["mean_delay"], steady["mean_delay"])


class TerminationTest(unittest.TestCase):
    def test_accounting_identity_and_termination(self):
        for policy in POLICIES:
            metrics = simulate(policy, "drawbridge_rush", ticks=200)
            self.assertEqual(
                metrics["spawned"],
                metrics["completed"] + metrics["abandoned"] + metrics["unfinished"],
                policy,
            )

    def test_tick_cap_counts_unfinished(self):
        cfg = replace(default_config(), drain_cap=0)
        metrics = simulate("fixed", "surge", config=cfg)
        self.assertGreater(metrics["unfinished"], 0)
        self.assertEqual(
            metrics["spawned"],
            metrics["completed"] + metrics["abandoned"] + metrics["unfinished"],
        )

    def test_small_horizon(self):
        for policy in POLICIES:
            metrics = simulate(policy, "steady", ticks=10)
            self.assertGreaterEqual(metrics["spawned"], 0)
            self.assertLessEqual(metrics["completed"], metrics["spawned"])


if __name__ == "__main__":
    unittest.main()
