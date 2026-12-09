# SPDX-License-Identifier: Apache-2.0
import argparse
import json
import os
import sys

from . import agent, checker, templated


def load_events(path):
    out = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def write_md(pm, path):
    with open(path, "w") as f:
        f.write("# Postmortem %s\n\nprovider: %s %s (checker: %d/%d sentences grounded)\n\n" % (pm["run_id"], pm["provider"], pm["model"], len(pm["sentences"]), pm["checker"]["checked"]))
        for s in pm["sentences"]:
            f.write("- " + s["text"] + "\n")
        if pm["rejected"]:
            f.write("\n## Rejected by the checker\n")
            for r in pm["rejected"]:
                f.write("- %s (%s)\n" % (r["text"], r["reason"]))


def make(events, metrics, run_id, provider=None, model=None, transport=None):
    provider = provider or os.environ.get("BULKHEAD_LLM_PROVIDER", "templated")
    mm = metrics.get("metrics", metrics)
    rejected, used = [], provider
    sents = []
    if provider != "templated":
        try:
            kw = {"transport": transport} if transport else {}
            res = checker.check(agent.propose(events, mm, provider, model, **kw), events, mm)
            sents, rejected = res["valid"], res["rejected"]
        except Exception as ex:  # network/parse failure: fall back, say so
            rejected = [{"text": "(LLM call failed)", "reason": str(ex)[:160]}]
    if len(sents) < 3:
        sents = sents + templated.build(events, mm)
        used = provider if sents and provider == "templated" else provider + "+templated-fallback" if provider != "templated" else "templated"
    final = checker.check(sents, events, mm)
    return {"run_id": run_id, "provider": used, "model": model or os.environ.get("BULKHEAD_LLM_MODEL", ""),
            "sentences": [{"text": s["text"], "cites": s.get("cites", [])} for s in final["valid"]],
            "rejected": rejected + final["rejected"], "checker": {"ok": final["ok"] and not rejected, "checked": final["checked"]}}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="incident_commander")
    sub = ap.add_subparsers(dest="sub")
    v = sub.add_parser("verify", help="re-check an existing postmortem.json against its events")
    v.add_argument("postmortem"); v.add_argument("--events", required=True); v.add_argument("--metrics", required=True)
    ap.add_argument("--events"); ap.add_argument("--metrics"); ap.add_argument("--run-id"); ap.add_argument("--out", default=".")
    ap.add_argument("--provider"); ap.add_argument("--model")
    a = ap.parse_args(argv)
    if a.sub == "verify":
        pm = json.load(open(a.postmortem))
        mm = json.load(open(a.metrics)); mm = mm.get("metrics", mm)
        res = checker.check(pm["sentences"], load_events(a.events), mm)
        print("verified %d sentence(s): %d valid, %d rejected" % (res["checked"], len(res["valid"]), len(res["rejected"])))
        for r in res["rejected"]:
            print("  REJECTED:", r["text"][:100], "->", r["reason"])
        return 0 if res["ok"] else 1
    if not (a.events and a.metrics and a.run_id):
        ap.error("--events, --metrics and --run-id are required")
    pm = make(load_events(a.events), json.load(open(a.metrics)), a.run_id, a.provider, a.model)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, a.run_id + ".postmortem.json"), "w") as f:
        json.dump(pm, f, indent=1)
    write_md(pm, os.path.join(a.out, a.run_id + ".postmortem.md"))
    print("%s: %d grounded sentence(s), %d rejected (%s)" % (a.run_id, len(pm["sentences"]), len(pm["rejected"]), pm["provider"]))
    return 0
