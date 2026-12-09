# SPDX-License-Identifier: Apache-2.0
"""Deterministic offline postmortem: sentences are built from event fields, so they pass the checker by construction."""
KEEP = ("fault_start", "proc_exit", "proc_hung", "proc_kill", "proc_restart_scheduled", "proc_ready", "ai_timeout", "ai_recovered",
        "denial", "attack_success", "deadman_trip", "deadman_release", "brake_override", "alloc_fail", "crash", "stopped", "scenario_end")


def build(events, metrics):
    evs = [e for e in events if e.get("t") == "event"]
    fs = next((e for e in evs if e["kind"] == "fault_start"), None)
    out = []
    if fs:
        out.append({"text": "The fault was injected: %s [evt:%s]" % (fs["msg"], fs["id"]), "cites": [fs["id"]]})
    shown = 0
    for e in evs:
        if e["kind"] not in KEEP or e is fs or e["kind"] == "scenario_end" or shown >= 10:
            continue
        if fs and e["ts_ms"] < fs["ts_ms"]:
            continue
        if fs:
            dt = e["ts_ms"] - fs["ts_ms"]
            out.append({"text": "%d ms after the fault started: %s [evt:%s] [evt:%s]" % (dt, e["msg"], e["id"], fs["id"]), "cites": [e["id"], fs["id"]]})
        else:
            out.append({"text": "%s [evt:%s]" % (e["msg"], e["id"]), "cites": [e["id"]]})
        shown += 1
    end = next((e for e in evs if e["kind"] == "scenario_end"), None)
    if end:
        out.append({"text": "Outcome: %s [evt:%s]" % (end["msg"], end["id"]), "cites": [end["id"]]})
    if metrics:
        mm = metrics.get("metrics", metrics)
        if "deadline_misses" in mm:
            out.append({"text": "Safety-loop deadline misses during the fault: %d [metrics]" % mm["deadline_misses"], "cites": ["metrics"]})
        if mm.get("crashed") is False and mm.get("stopping_margin_m") is not None:
            out.append({"text": "The vehicle did not crash and stopped with a margin of %.2f m [metrics]" % mm["stopping_margin_m"], "cites": ["metrics"]})
        if mm.get("crashed") is True:
            out.append({"text": "The vehicle crashed into the obstacle [metrics]", "cites": ["metrics"]})
        if mm.get("denials") or mm.get("attack_successes"):
            out.append({"text": "Kernel denials: %d; attacks not blocked: %d [metrics]" % (mm.get("denials", 0), mm.get("attack_successes", 0)), "cites": ["metrics"]})
    return out
