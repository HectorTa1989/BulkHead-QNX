# SPDX-License-Identifier: Apache-2.0
# FIXTURE: SYNTHETIC TEST DATA: scripted message traces, not output of any real run.
import unittest

from bulkhead_gauntlet import metrics, slo
from bulkhead_gauntlet.runner import load_faults, validate_results


def ev(i, ts, kind, proc="", **detail):
    return {"t": "event", "id": "E%06d" % i, "ts_ms": ts, "kind": kind, "proc": proc, "src": "x", "sev": "info", "msg": kind, "detail": detail}


def tick(ts, misses=0, mx=800, deadline=2500):
    return {"t": "tick", "ts_ms": ts, "loop": {"misses": misses, "max_us": mx, "deadline_us": deadline}}


def trace(fault_events, outcome="stopped", gap=6.1, misses_after=0):
    msgs = [ev(1, 1000, "scenario_start"), tick(1050), ev(2, 2000, "fault_start", "chaos")]
    msgs += fault_events
    msgs += [tick(2100, misses_after, 900 if not misses_after else 9000), ev(9, 6000, "scenario_end", outcome=outcome, final_gap_m=gap)]
    return msgs


def vm(**kw):
    m = {"crashed": False, "stopping_margin_m": 5.0, "attack_successes": 0, "deadline_misses": 0, "blast_radius": []}
    m.update(kw)
    return m


class Slo(unittest.TestCase):
    def test_percentile_nearest_rank(self):
        v = list(range(1, 101))
        self.assertEqual(slo.percentile(v, 50), 50)
        self.assertEqual(slo.percentile(v, 99), 99)
        self.assertEqual(slo.percentile(v, 99.9), 100)
        self.assertIsNone(slo.percentile([], 50))

    def test_deadline_rounding_and_floor(self):
        st = slo.baseline_stats([100] * 999 + [1000], 60)
        self.assertEqual(st["p999_us"], 100)
        self.assertEqual(slo.deadline_from(st), 500)  # floor
        st = slo.baseline_stats(list(range(1, 1001)), 60)  # p99.9 = 999 -> 2997 -> 3000
        self.assertEqual(slo.deadline_from(st), 3000)
        with self.assertRaises(ValueError):
            slo.deadline_from(slo.baseline_stats([], 1))

    def test_histogram_counts_everything(self):
        s = [100, 200, 400, 800, 1600, 3200]
        h = slo.histogram(s, 6)
        self.assertEqual(sum(b["count"] for b in h), len(s))
        self.assertEqual(len(slo.histogram([5, 5, 5])), 1)


class Verdict(unittest.TestCase):
    def test_truth_table(self):
        self.assertEqual(metrics.verdict(vm(crashed=True, stopping_margin_m=None), "aiperc")[0], "failed")
        self.assertEqual(metrics.verdict(vm(stopping_margin_m=0.4), "aiperc")[0], "failed")
        self.assertEqual(metrics.verdict(vm(attack_successes=1), "infotainment")[0], "failed")
        self.assertEqual(metrics.verdict(vm(blast_radius=["aiperc"]), "aiperc")[0], "contained")
        self.assertEqual(metrics.verdict(vm(), "aiperc")[0], "contained")
        v, why = metrics.verdict(vm(deadline_misses=3, blast_radius=["brakectl"]), "brakectl")
        self.assertEqual(v, "degraded")
        self.assertIn("3 deadline", why[0])
        v, why = metrics.verdict(vm(blast_radius=["aiperc", "brakectl"]), "aiperc")
        self.assertEqual(v, "degraded")
        self.assertIn("brakectl", " ".join(why))

    def test_margin_exactly_one_is_not_failed(self):
        self.assertNotEqual(metrics.verdict(vm(stopping_margin_m=1.0), "aiperc")[0], "failed")


class Compute(unittest.TestCase):
    def test_contained_aiperc_crash(self):
        msgs = trace([ev(3, 2010, "proc_exit", "aiperc", signal=11), ev(4, 2060, "proc_ready", "aiperc")])
        m, problems = metrics.compute(msgs, "aiperc", "F05")
        self.assertEqual(problems, [])
        self.assertEqual(m["blast_radius"], ["aiperc"])
        self.assertEqual(m["time_to_detect_ms"], 10)
        self.assertEqual(m["mttr_ms"], 60)
        self.assertEqual(metrics.verdict(m, "aiperc")[0], "contained")
        self.assertEqual(m["stopping_margin_m"], 6.1)

    def test_monolith_death_expands_and_fails(self):
        msgs = trace([ev(3, 2010, "proc_exit", "monolith", signal=6), ev(5, 2100, "crash")], outcome="crashed", gap=-1.0)
        m, _ = metrics.compute(msgs, "infotainment", "F12")
        self.assertEqual(m["blast_radius"], ["aiperc", "brakectl", "infotainment"])
        self.assertTrue(m["crashed"])
        self.assertIsNone(m["stopping_margin_m"])
        self.assertEqual(metrics.verdict(m, "infotainment")[0], "failed")

    def test_harness_exit_is_not_blast_radius(self):
        msgs = trace([ev(3, 2010, "proc_exit", "chaos", signal=9)])
        m, _ = metrics.compute(msgs, "aiperc", "F05")
        self.assertEqual(m["blast_radius"], [])

    def test_misses_counted_only_after_fault(self):
        msgs = [ev(1, 1000, "scenario_start"), tick(1100, 4), ev(2, 2000, "fault_start", "chaos"), tick(2100, 2, 4000), ev(9, 3000, "scenario_end", outcome="stopped", final_gap_m=5.5)]
        m, _ = metrics.compute(msgs, "aiperc", "F06")
        self.assertEqual(m["deadline_misses"], 2)
        self.assertEqual(m["pre_fault_misses"], 4)
        self.assertEqual(m["worst_latency_x_slo"], 1.6)

    def test_denial_counts_and_attack_success(self):
        msgs = trace([ev(3, 2010, "denial", "infotainment", op="open"), ev(4, 2020, "attack_success", "infotainment")])
        m, _ = metrics.compute(msgs, "infotainment", "F08")
        self.assertEqual((m["denials"], m["attack_successes"]), (1, 1))
        self.assertEqual(metrics.verdict(m, "infotainment")[0], "failed")

    def test_ai_timeout_reported_by_brakectl_counts_as_detection_of_aiperc_fault(self):
        msgs = trace([ev(3, 2040, "ai_timeout", "brakectl")])
        m, _ = metrics.compute(msgs, "aiperc", "F06")
        self.assertEqual(m["time_to_detect_ms"], 40)
        m, _ = metrics.compute(msgs, "infotainment", "F12")
        self.assertIsNone(m["time_to_detect_ms"])

    def test_missing_start_is_reported(self):
        m, problems = metrics.compute([tick(1)], "aiperc", "F05")
        self.assertIsNone(m)
        self.assertTrue(problems)


class Schema(unittest.TestCase):
    def good(self):
        return {"schema": "bulkhead.results/1", "generated": "x", "label": "FIXTURE", "platform": {}, "slo": {"deadline_us": 1, "method": "m", "baseline": {}},
                "scenario": {}, "seed": 1, "runs": [{"run_id": "r", "mode": "bulkhead", "fault": "F05", "status": "ok", "verdict": "contained", "verdict_reasons": [], "metrics": {}, "event_ids": []}]}

    def test_validate(self):
        self.assertTrue(validate_results(self.good()))
        bad = self.good()
        bad["runs"][0]["verdict"] = "great"
        with self.assertRaises(ValueError):
            validate_results(bad)
        bad = self.good()
        del bad["slo"]
        with self.assertRaises(ValueError):
            validate_results(bad)

    def test_fault_catalog(self):
        ids = [f["id"] for f in load_faults()]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("F05", ids)
        self.assertNotIn("F10", ids)


if __name__ == "__main__":
    unittest.main()
