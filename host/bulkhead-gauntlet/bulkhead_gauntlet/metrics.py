# SPDX-License-Identifier: Apache-2.0
"""Metrics and verdict for one recorded run. Pure functions: everything comes from the recorded messages."""
MONOLITH_MEMBERS = ["brakectl", "aiperc", "infotainment"]
DETECT_KINDS = ("proc_exit", "proc_hung", "ai_timeout", "denial", "attack_success", "deadman_trip", "alloc_fail", "brake_override")


def verdict(m, target):
    """The single verdict definition (docs/PROTOCOL.md section 7)."""
    reasons = []
    if m["crashed"]:
        return "failed", ["the vehicle crashed into the obstacle"]
    if m["stopping_margin_m"] is not None and m["stopping_margin_m"] < 1.0:
        return "failed", ["stopping margin %.2f m is below 1.0 m" % m["stopping_margin_m"]]
    if m["attack_successes"] > 0:
        return "failed", ["%d attack(s) that should be blocked were NOT blocked: isolation breached" % m["attack_successes"]]
    if m["deadline_misses"] == 0 and set(m["blast_radius"]) <= {target}:
        return "contained", ["no deadline misses; blast radius limited to the target"]
    if m["deadline_misses"]:
        reasons.append("%d deadline miss(es) during the fault" % m["deadline_misses"])
    extra = sorted(set(m["blast_radius"]) - {target})
    if extra:
        reasons.append("blast radius beyond the target: " + ", ".join(extra))
    return "degraded", reasons


HARNESS = ("chaos", "telemetry", "supervisor")  # test harness: not part of the system under test


def _procs(ev):
    p = ev.get("proc", "")
    if p in HARNESS:
        return []
    return MONOLITH_MEMBERS if p == "monolith" else [p]


def compute(msgs, target, fault_id):
    """msgs: ordered telemetry messages of ONE run (from scenario reset on). Returns (metrics, problems)."""
    events = [m for m in msgs if m.get("t") == "event"]
    ticks = [m for m in msgs if m.get("t") == "tick"]
    start = next((e for e in events if e["kind"] == "scenario_start"), None)
    fstart = next((e for e in events if e["kind"] == "fault_start"), None)
    end = next((e for e in events if e["kind"] == "scenario_end"), None)
    problems = []
    if start is None:
        problems.append("no scenario_start event")
        return None, problems
    if fstart is None:
        problems.append("fault never started (%s)" % fault_id)
    t0 = start["ts_ms"]
    t_end = end["ts_ms"] if end else (ticks[-1]["ts_ms"] if ticks else t0)
    tf = fstart["ts_ms"] if fstart else t0
    win_events = [e for e in events if t0 <= e["ts_ms"] <= t_end + 1500]
    in_win = [t for t in ticks if tf <= t["ts_ms"] <= t_end]
    pre = [t for t in ticks if t0 <= t["ts_ms"] < tf]
    detail = end["detail"] if end else {}
    crashed = (detail.get("outcome") == "crashed") or any(e["kind"] == "crash" for e in win_events)
    margin = None if crashed or not end else detail.get("final_gap_m")
    deadline = ticks[-1]["loop"]["deadline_us"] if ticks else None
    worst = max([t["loop"]["max_us"] for t in in_win] or [0])

    detect = None
    for e in win_events:
        if e["ts_ms"] < tf or e["kind"] not in DETECT_KINDS:
            continue
        # ai_timeout is reported by brakectl about aiperc, so it is attributable to an aiperc fault
        if e["kind"] in ("denial", "attack_success", "deadman_trip", "brake_override") or target in _procs(e) or e["proc"] == "monolith" \
                or (e["kind"] == "ai_timeout" and target == "aiperc"):
            detect = e["ts_ms"] - tf
            break

    mttr = None
    died = [e for e in win_events if e["kind"] in ("proc_exit", "proc_hung") and e["ts_ms"] >= tf and (target in _procs(e))]
    if died:
        ready = next((e for e in win_events if e["kind"] == "proc_ready" and e["ts_ms"] > died[0]["ts_ms"] and e["proc"] == died[0]["proc"]), None)
        mttr = ready["ts_ms"] - tf if ready else None

    affected = []
    for e in win_events:
        if e["kind"] in ("proc_exit", "proc_hung") and e["ts_ms"] >= tf:
            for p in _procs(e):
                if p not in affected:
                    affected.append(p)
    m = {"deadline_misses": sum(t["loop"]["misses"] for t in in_win), "pre_fault_misses": sum(t["loop"]["misses"] for t in pre),
         "worst_latency_us": worst, "worst_latency_x_slo": round(worst / deadline, 2) if deadline else None,
         "crashed": crashed, "stopping_margin_m": margin, "time_to_detect_ms": detect, "mttr_ms": mttr,
         "blast_radius": sorted(affected),
         "denials": sum(1 for e in win_events if e["kind"] == "denial"),
         "attack_successes": sum(1 for e in win_events if e["kind"] == "attack_success")}
    return m, problems
