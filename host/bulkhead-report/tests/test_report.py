# SPDX-License-Identifier: Apache-2.0
# FIXTURE: SYNTHETIC TEST DATA: invented values, never presented as a real run.
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import report  # noqa: E402


def run(mode, fault, verdict, **m):
    base = {"deadline_misses": 0, "crashed": False, "stopping_margin_m": 5.0, "blast_radius": [], "denials": 0, "attack_successes": 0}
    base.update(m)
    return {"run_id": "%s-%s-seed1" % (mode, fault), "mode": mode, "fault": fault, "fault_name": "<script>alert(1)</script>", "status": "ok", "unsupported_reason": None,
            "verdict": verdict, "verdict_reasons": ["x"], "metrics": base, "event_ids": [], "evidence": {}}


RES = {"schema": "bulkhead.results/1", "generated": "FIXTURE", "label": "FIXTURE: SYNTHETIC TEST DATA", "platform": {"kind": "fixture", "uname": "<b>u</b>"},
       "slo": {"deadline_us": 2500, "method": "m", "baseline": {"duration_s": 60, "n": 10, "p50_us": 1, "p99_us": 2, "p999_us": 3, "max_us": 4}}, "scenario": {}, "seed": 1,
       "runs": [run("bulkhead", "F05", "contained"), run("monolith", "F05", "failed", crashed=True, stopping_margin_m=None),
                {"run_id": "bulkhead-F07-seed1", "mode": "bulkhead", "fault": "F07", "status": "unsupported", "unsupported_reason": "needs secpol", "verdict": "n/a", "verdict_reasons": [], "metrics": {}, "event_ids": [], "evidence": {}}]}


class T(unittest.TestCase):
    def test_escape_and_banner(self):
        h = report.render(RES)
        self.assertNotIn("<script>alert", h)
        self.assertIn("&lt;script&gt;", h)
        self.assertIn('class="banner"', h)
        self.assertNotIn("http://", h.replace("http://www.w3.org", ""))

    def test_summary(self):
        s = report.summary(RES["runs"])
        self.assertIn("Bulkhead: 1 of 1 supported faults contained", s)
        self.assertIn("Monolith: 0 of 1 supported faults contained, 0 degraded, 1 failed, 1 crash.", s)

    def test_missing_fields(self):
        r = dict(RES, slo={}, platform={})
        self.assertIn("—", report.render(r))


if __name__ == "__main__":
    unittest.main()
