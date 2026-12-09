# SPDX-License-Identifier: Apache-2.0
# FIXTURE: SYNTHETIC TEST DATA. These events are invented for unit tests and are never presented as real runs.
import json
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from incident_commander import agent, checker, cli, templated  # noqa: E402


def ev(i, kind, proc, msg, ts, detail=None):
    return {"t": "event", "id": "E%06d" % i, "ts_ms": ts, "t_s": None, "src": "supervisor", "kind": kind, "sev": "info", "proc": proc, "msg": msg, "detail": detail or {}}


EVENTS = [ev(10, "fault_start", "aiperc", "fault F05 started: segfault mid-transaction", 1000),
          ev(11, "proc_exit", "aiperc", "aiperc (pid 752) died on signal 11", 1010, {"pid": 752, "signal": 11}),
          ev(12, "proc_ready", "aiperc", "aiperc is up and heartbeating (pid 760)", 1080, {"pid": 760}),
          ev(13, "scenario_end", "simhw", "scenario ended: stopped, final gap 5.12 m", 9000, {"outcome": "stopped", "final_gap_m": 5.12})]
METRICS = {"deadline_misses": 0, "crashed": False, "stopping_margin_m": 5.12, "blast_radius": ["aiperc"]}


def chk(text, cites):
    return checker.check([{"text": text, "cites": cites}], EVENTS, METRICS)


class CheckerTruthTable(unittest.TestCase):
    def test_good(self):
        self.assertTrue(chk("aiperc died on signal 11 [evt:E000011]", ["E000011"])["ok"])
        self.assertTrue(chk("It was back 70 ms later [evt:E000011] [evt:E000012]", ["E000011", "E000012"])["ok"])  # difference of timestamps
        self.assertTrue(chk("The vehicle did not crash and stopped 5.12 m short [metrics]", ["metrics"])["ok"])

    def test_missing_cite(self):
        self.assertEqual(chk("aiperc died", [])["rejected"][0]["reason"], "no citation")

    def test_unknown_id(self):
        self.assertIn("unknown id", chk("aiperc died [evt:E000999]", ["E000999"])["rejected"][0]["reason"])

    def test_hallucinated_number(self):
        self.assertIn("number 12", chk("aiperc died on signal 12 [evt:E000011]", ["E000011"])["rejected"][0]["reason"])

    def test_wrong_process(self):
        self.assertIn("process brakectl", chk("brakectl died on signal 11 [evt:E000011]", ["E000011"])["rejected"][0]["reason"])

    def test_real_id_unsupported_claim(self):
        self.assertFalse(chk("aiperc restarted [evt:E000010]", ["E000010"])["ok"])  # fault_start does not support a restart

    def test_absence_claims(self):
        self.assertTrue(chk("There were no deadline misses [metrics]", ["metrics"])["ok"])
        self.assertFalse(chk("There were no deadline misses [evt:E000011]", ["E000011"])["ok"])  # must cite metrics
        bad = checker.check([{"text": "There were no deadline misses [metrics]", "cites": ["metrics"]}], EVENTS, dict(METRICS, deadline_misses=3))
        self.assertFalse(bad["ok"])

    def test_crash_claims(self):
        self.assertFalse(chk("The vehicle crashed [metrics]", ["metrics"])["ok"])
        self.assertFalse(chk("The vehicle did not crash [evt:E000013]", ["E000013"])["ok"])


class Templated(unittest.TestCase):
    def test_always_valid(self):
        rnd = random.Random(7)
        kinds = ["proc_exit", "proc_hung", "denial", "attack_success", "deadman_trip", "ai_timeout", "proc_ready", "crash"]
        for _ in range(200):
            evs = [ev(1, "fault_start", "aiperc", "fault F0%d started: x" % rnd.randint(1, 9), 1000)]
            for i in range(rnd.randint(0, 9)):
                k = rnd.choice(kinds)
                evs.append(ev(2 + i, k, rnd.choice(["aiperc", "brakectl", "simhw"]), "%s event with %d things at %.1f" % (k, rnd.randint(0, 999), rnd.random() * 9), 1000 + rnd.randint(0, 5000)))
            evs.append(ev(50, "scenario_end", "simhw", "scenario ended: %s, final gap %.2f m" % (rnd.choice(["stopped", "crashed"]), rnd.random() * 9), 9000))
            m = {"deadline_misses": rnd.randint(0, 9), "crashed": rnd.random() < 0.5, "stopping_margin_m": round(rnd.random() * 9, 2), "denials": rnd.randint(0, 3), "attack_successes": rnd.randint(0, 2)}
            sents = templated.build(evs, m)
            res = checker.check(sents, evs, m)
            self.assertEqual(res["rejected"], [], res["rejected"])
            self.assertTrue(len(sents) >= 2)


class Providers(unittest.TestCase):
    def setUp(self):
        for k in ("BULKHEAD_LLM_PROVIDER", "BULKHEAD_LLM_MODEL", "ANTHROPIC_API_KEY", "BULKHEAD_LLM_API_KEY", "BULKHEAD_LLM_BASE_URL"):
            os.environ.pop(k, None)

    def test_hallucinating_llm_is_rejected(self):
        os.environ.update(ANTHROPIC_API_KEY="x", BULKHEAD_LLM_MODEL="m")
        reply = {"sentences": [{"text": "aiperc died on signal 11 [evt:E000011]", "cites": ["E000011"]},
                               {"text": "brakectl was also corrupted, causing 37 misses [evt:E000011]", "cites": ["E000011"]}]}
        fake = lambda url, h, body: {"content": [{"type": "text", "text": json.dumps(reply)}]}
        pm = cli.make(EVENTS, METRICS, "r1", provider="anthropic", transport=fake)
        self.assertTrue(any("brakectl was also corrupted" in r["text"] for r in pm["rejected"]))
        self.assertFalse(any("brakectl was also corrupted" in s["text"] for s in pm["sentences"]))
        self.assertIn("templated-fallback", pm["provider"])  # fewer than 3 survived

    def test_openai_compatible_path(self):
        os.environ.update(BULKHEAD_LLM_BASE_URL="http://x", BULKHEAD_LLM_MODEL="m")
        fake = lambda url, h, body: {"choices": [{"message": {"content": json.dumps({"sentences": []})}}]}
        self.assertEqual(agent.propose(EVENTS, METRICS, "openai-compatible", transport=fake), [])

    def test_no_key_falls_back_offline(self):
        pm = cli.make(EVENTS, METRICS, "r2", provider="anthropic")
        self.assertTrue(len(pm["sentences"]) >= 3)
        self.assertTrue(pm["checker"]["checked"] >= 3)


if __name__ == "__main__":
    unittest.main()
