# SPDX-License-Identifier: Apache-2.0
"""Deterministic citation checker (docs/PROTOCOL.md section 8).

A sentence is valid only if: it cites at least one id; every cited id exists (or is the pseudo-id `metrics`); every
number it states is grounded in the cited events/metrics (a stored value, a number in a cited message, or the difference
of two cited timestamps); every process name it mentions appears in a cited event; and claims of absence or outcome
(no deadline misses, no crash, crashed, restarted) match the cited evidence.
This checks GROUNDING, not causal reasoning: a grounded sentence can still be a poor explanation.
"""
import json
import re

PROCS = ("simhw", "brakectl", "aiperc", "infotainment", "supervisor", "chaos", "telemetry", "monolith", "rogue")
CITE_RE = re.compile(r"\[(?:evt:)?(E\d{6}|metrics)\]")
NUM_RE = re.compile(r"(?<![A-Za-z0-9_.])-?\d+(?:\.\d+)?(?![A-Za-z0-9_])")


def _nums_in(obj, out):
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        out.add(float(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            _nums_in(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _nums_in(v, out)
    elif isinstance(obj, str):
        for n in NUM_RE.findall(obj):
            out.add(float(n))


def _grounded(x, text, pool):
    d = len(text.split(".")[1]) if "." in text else 0
    tol = 0.5 * 10 ** (-d) + 1e-9
    return any(abs(x - v) <= tol for v in pool)


def strip_cites(text):
    return CITE_RE.sub("", text)


def check_sentence(text, cites, by_id, metrics):
    """Returns (ok, reason)."""
    cites = list(cites or [])
    found = CITE_RE.findall(text)
    for c in found:
        if c not in cites:
            cites.append(c)
    if not cites:
        return False, "no citation"
    for c in cites:
        if c != "metrics" and c not in by_id:
            return False, "unknown id %s" % c
    evs = [by_id[c] for c in cites if c != "metrics"]
    use_metrics = "metrics" in cites
    body = strip_cites(text)

    pool = set()
    for e in evs:
        _nums_in({k: v for k, v in e.items() if k not in ("id", "t")}, pool)
    if use_metrics:
        _nums_in(metrics, pool)
    ts = [e["ts_ms"] for e in evs if "ts_ms" in e]
    for i in range(len(ts)):
        for j in range(len(ts)):
            if i != j:
                dd = abs(ts[i] - ts[j])
                pool.update((float(dd), dd / 1000.0))
    for n in NUM_RE.findall(body):
        if not _grounded(float(n), n, pool):
            return False, "number %s not supported by the cited events" % n

    hay = json.dumps(evs, sort_keys=True).lower() + (json.dumps(metrics, sort_keys=True).lower() if use_metrics else "")
    low = body.lower()
    for p in PROCS:
        if re.search(r"\b%s\b" % p, low) and p not in hay:
            return False, "process %s not mentioned in the cited events" % p

    if re.search(r"\b(no|zero|without any|without)\b[^.]*\bdeadline miss", low) or re.search(r"\bno deadline misses\b", low):
        if not use_metrics or metrics.get("deadline_misses") != 0:
            return False, "claim of no deadline misses is not supported by metrics"
    if re.search(r"\b(did not crash|no crash|without crash|avoided (the )?(crash|collision))", low):
        if not use_metrics or metrics.get("crashed") is not False:
            return False, "no-crash claim is not supported by metrics"
    elif re.search(r"\b(crashed|collision|collided)\b", low):
        ok = (use_metrics and metrics.get("crashed") is True) or any(e.get("kind") in ("crash", "scenario_end") and "crash" in json.dumps(e).lower() for e in evs)
        if not ok:
            return False, "crash claim is not supported by a crash event or metrics"
    if re.search(r"\b(restarted|came back|recovered)\b", low):
        if not any(e.get("kind") in ("proc_start", "proc_ready", "proc_restart_scheduled", "ai_recovered", "deadman_release") for e in evs):
            return False, "restart/recovery claim needs a proc_start/proc_ready/restart event"
    return True, ""


def check(sentences, events, metrics):
    by_id = {e["id"]: e for e in events if e.get("t") == "event" and "id" in e}
    good, rejected = [], []
    for s in sentences:
        ok, why = check_sentence(s.get("text", ""), s.get("cites", []), by_id, metrics or {})
        (good if ok else rejected).append(s if ok else {"text": s.get("text", ""), "reason": why})
    return {"ok": not rejected, "checked": len(sentences), "valid": good, "rejected": rejected}
