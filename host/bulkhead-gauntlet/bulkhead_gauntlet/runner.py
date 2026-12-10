# SPDX-License-Identifier: Apache-2.0
"""Orchestration: baseline -> SLO -> fault matrix in both modes -> results.json (docs/PROTOCOL.md section 7)."""
import datetime
import json
import os
import time
import zlib

from . import metrics as mx
from . import slo
from .client import Control, Telemetry

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_faults():
    with open(os.path.join(HERE, "faults.json")) as f:
        return json.load(f)["faults"]


def validate_results(o):
    """Raises ValueError if o does not match bulkhead.results/1."""
    def need(d, keys, where):
        for k in keys:
            if k not in d:
                raise ValueError("%s: missing %s" % (where, k))
    need(o, ["schema", "generated", "label", "platform", "slo", "scenario", "seed", "runs"], "results")
    if o["schema"] != "bulkhead.results/1":
        raise ValueError("bad schema")
    need(o["slo"], ["deadline_us", "method", "baseline"], "slo")
    for r in o["runs"]:
        need(r, ["run_id", "mode", "fault", "status", "verdict", "verdict_reasons", "metrics", "event_ids"], "run")
        if r["status"] not in ("ok", "unsupported", "error"):
            raise ValueError("bad status")
        if r["verdict"] not in ("contained", "degraded", "failed", "n/a"):
            raise ValueError("bad verdict")
    return True


class Gauntlet:
    def __init__(self, host, out, seed=1, label=None, log=print):
        self.host, self.out, self.seed, self.log = host, out, seed, log
        self.tel = Telemetry(host)
        self.ctl = Control(host)
        time.sleep(0.5)
        self.hello = self.ctl.call("hello")
        self.platform = self.hello["platform"]
        self.label = label or ("LINUX REFERENCE RUN: NOT QNX" if self.platform != "qnx" else "QNX 8.0 x86_64 in QEMU")
        self.stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self.rundir = os.path.join(out, "runs", self.stamp)
        os.makedirs(self.rundir, exist_ok=True)
        self.slo = None

    # ---- steps ----
    def set_mode(self, mode):
        r = self.ctl.call("set_mode", mode=mode, timeout=60)
        if not r.get("ok"):
            raise RuntimeError("set_mode %s: %s" % (mode, r))

    def baseline(self, secs):
        self.log("baseline: %d s quiet run" % secs)
        self.ctl.call("scenario", kind="cruise", seed=self.seed)
        self.ctl.call("reset")
        i = self.tel.mark()
        self.ctl.call("start")
        time.sleep(secs)
        msgs, raw = self.tel.since(i)
        samples = []
        t0 = None
        for m in msgs:
            if m.get("t") == "tick":
                t0 = t0 or m["ts_ms"]
                if m["ts_ms"] - t0 > 2000:  # skip warm-up
                    samples.extend(m["loop"]["lat_us"])
        stats = slo.baseline_stats(samples, secs)
        stats["hist"] = slo.histogram(samples)
        stats["note"] = "samples are the per-iteration response times reported in tick.loop.lat_us (up to 64 largest per 50 ms window)"
        dl = slo.deadline_from(stats)
        self.ctl.call("set_slo", deadline_us=dl)
        with open(os.path.join(self.rundir, "baseline.telemetry.jsonl"), "w") as f:
            f.write("\n".join(raw) + "\n")
        self.slo = {"deadline_us": dl, "method": "3 x p99.9 of the quiet baseline, rounded up to 100 us (floor 500 us)", "baseline": stats}
        self.log("  SLO deadline %d us (p99.9 %s us, n=%d)" % (dl, stats["p999_us"], stats["n"]))

    def run_fault(self, mode, fault, seed_override=None):
        fid = fault["id"]
        run_id = "%s-%s-seed%d" % (mode, fid, self.seed)
        base = {"run_id": run_id, "mode": mode, "fault": fid, "fault_name": fault["name"], "target": fault["target"],
                "unsupported_reason": None, "event_ids": [], "evidence": {}, "notes": ""}
        d = fault["inject_default"]
        fseed = (seed_override if seed_override is not None else self.seed) + (zlib.crc32(fid.encode()) % 1000)
        base["scenario_seed"] = fseed
        # Every run starts from a freshly started stack: a hung thread, a leaked 600 MB or a dead service left by the
        # previous fault must not leak into this run (in Monolith mode nothing restarts the process by itself).
        self.set_mode(mode)
        if self.slo:
            self.ctl.call("set_slo", deadline_us=self.slo["deadline_us"])
        self.ctl.call("scenario", kind="approach", seed=fseed)
        i = self.tel.mark()
        r = self.ctl.call("reset")
        if not r.get("ok"):
            return dict(base, status="error", verdict="n/a", verdict_reasons=["reset failed: %s" % r.get("err")], metrics={}, notes=str(r))
        time.sleep(0.3)
        req = {"fault": fid, "at_s": d.get("at_s", 1.0), "when": d.get("when", "time")}
        req.update(d.get("params", {}))
        r = self.ctl.call("inject", **req)
        if not r.get("ok"):
            reason = r.get("err", "")
            return dict(base, status="unsupported", unsupported_reason=reason, verdict="n/a", verdict_reasons=[reason], metrics={})
        self.ctl.call("start")
        end = self.tel.wait_event(i, "scenario_end", 30)
        time.sleep(1.5 if end else 0)  # let trailing events (restarts, fault_end) arrive
        msgs, raw = self.tel.since(i)
        m, problems = mx.compute(msgs, fault["target"], fid)
        base["evidence"] = {}
        for ext, content in (("telemetry.jsonl", raw), ("events.jsonl", [json.dumps(x) for x in msgs if x.get("t") == "event"])):
            p = os.path.join(self.rundir, "%s.%s" % (run_id, ext))
            with open(p, "w") as f:
                f.write("\n".join(content) + "\n")
            base["evidence"][ext.split(".")[0]] = os.path.relpath(p, self.out)
        if m is None or end is None:
            note = "; ".join(problems) or ""
            if end is None:
                note = (note + "; scenario did not end within 30 s").strip("; ")
            return dict(base, status="error", verdict="n/a", verdict_reasons=[note], metrics=m or {}, notes=note)
        if fault.get("expect_detect") and m["time_to_detect_ms"] is None:
            # A fault that must leave a trace (a process dies, hangs, times out) left none: the injection most likely failed.
            # Reporting that as "contained" would be a false pass, so it is an error instead.
            note = "fault produced no observable effect (no exit, hang or timeout event): injection probably failed"
            return dict(base, status="error", verdict="n/a", verdict_reasons=[note], metrics=m, notes=note)
        v, reasons = mx.verdict(m, fault["target"])
        base["event_ids"] = [x["id"] for x in msgs if x.get("t") == "event"]
        with open(os.path.join(self.rundir, run_id + ".metrics.json"), "w") as f:
            json.dump({"run_id": run_id, "metrics": m, "verdict": v}, f, indent=1)
        return dict(base, status="ok", verdict=v, verdict_reasons=reasons, metrics=m, notes="; ".join(problems))

    def matrix(self, modes, faults, baseline_secs):
        runs = []
        self.set_mode(modes[0])
        self.baseline(baseline_secs)
        for mode in modes:
            if mode != modes[0]:
                self.set_mode(mode)
            for f in faults:
                self.log("%-9s %s %s" % (mode, f["id"], f["name"]))
                res = self.run_fault(mode, f)
                self.log("   -> %s %s" % (res["verdict"], "; ".join(res["verdict_reasons"])))
                runs.append(res)
        return runs

    def results(self, runs):
        return {"schema": "bulkhead.results/1", "generated": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                "label": self.label,
                "platform": {"kind": self.platform, "uname": self.hello.get("uname", ""), "build": self.hello.get("build", ""),
                             "qemu": os.environ.get("BULKHEAD_QEMU", ""), "sdp": os.environ.get("BULKHEAD_SDP", ""), "qcc": os.environ.get("BULKHEAD_QCC", "")},
                "slo": self.slo,
                "scenario": {"kind": "approach", "v0": 20.0, "gap0": 90.0, "a_max": 8.0, "r_safe": 5.0, "loop_period_us": self.hello.get("loop_period_us")},
                "seed": self.seed, "runs": runs}

    def close(self):
        self.tel.close()
