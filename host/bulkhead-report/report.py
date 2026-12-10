#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Containment Report: one self-contained offline HTML file from results.json (+ optional postmortems).
Usage: report.py results.json [--postmortems DIR] [--out report/index.html]
Everything shown comes from the input files; missing values render as an em dash. All strings are HTML-escaped."""
import argparse
import html
import json
import os

E = html.escape
DASH = "—"
CSS = """
:root{--bg:#f6f7f9;--fg:#15181d;--mut:#5b6573;--card:#fff;--line:#dfe3e8;--ok:#117a45;--okb:#dff5e8;--warn:#8a5a00;--warnb:#fdf0d0;--bad:#a4161a;--badb:#fde2e2;--na:#5b6573;--nab:#e8ebef;--acc:#1f4fd8}
@media (prefers-color-scheme:dark){:root{--bg:#0f1216;--fg:#e8ebef;--mut:#9aa5b4;--card:#171b21;--line:#2a313b;--ok:#5fd394;--okb:#12301f;--warn:#f0c15a;--warnb:#33280c;--bad:#ff8a8d;--badb:#3a1416;--na:#9aa5b4;--nab:#232932;--acc:#8fb0ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,Segoe UI,Roboto,sans-serif}
main{max-width:1180px;margin:0 auto;padding:20px 16px 60px}h1{font-size:26px;margin:.2em 0}h2{font-size:18px;margin:1.6em 0 .5em}
.banner{background:var(--badb);color:var(--bad);border:2px solid var(--bad);padding:10px 14px;border-radius:8px;font-weight:700;margin:10px 0}
.banner.ok{background:var(--okb);color:var(--ok);border-color:var(--ok)}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin:10px 0}
.sum{font-size:18px;font-weight:600}.mut{color:var(--mut)}.small{font-size:13px}
table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid var(--line);padding:8px 10px;text-align:left;vertical-align:top}th{font-size:13px;color:var(--mut)}
.chip{display:inline-block;padding:1px 9px;border-radius:99px;font-weight:700;font-size:12px;letter-spacing:.03em;text-transform:uppercase}
.contained{background:var(--okb);color:var(--ok)}.degraded{background:var(--warnb);color:var(--warn)}.failed{background:var(--badb);color:var(--bad)}.na{background:var(--nab);color:var(--na)}
details{margin-top:6px}summary{cursor:pointer;color:var(--acc);font-size:13px}dl{display:grid;grid-template-columns:max-content 1fr;gap:2px 14px;margin:8px 0;font-size:13px}dt{color:var(--mut)}dd{margin:0}
.cite{font:12px ui-monospace,monospace;background:var(--nab);border-radius:4px;padding:0 4px;color:var(--acc)}
svg text{fill:var(--fg);font:12px system-ui,sans-serif}.bar-b{fill:var(--ok)}.bar-m{fill:var(--bad)}
@media print{details{display:block}details>*{display:block}summary{display:none}}
"""


def chip(v):
    cls = {"contained": "contained", "degraded": "degraded", "failed": "failed"}.get(v, "na")
    return '<span class="chip %s">%s</span>' % (cls, E(str(v)))


def fmt(v, unit="", nd=2):
    if v is None:
        return DASH
    if isinstance(v, float):
        v = round(v, nd)
    return "%s%s" % (E(str(v)), unit)


def cites(text):
    import re
    return re.sub(r"\[(?:evt:)?(E\d{6}|metrics)\]", lambda m: '<span class="cite">%s</span>' % E(m.group(1)), E(text))


def summary(runs):
    parts = []
    for mode in ("bulkhead", "monolith"):
        rs = [r for r in runs if r["mode"] == mode]
        sup = [r for r in rs if r["status"] == "ok"]
        if not rs:
            continue
        c = sum(1 for r in sup if r["verdict"] == "contained")
        d = sum(1 for r in sup if r["verdict"] == "degraded")
        f = sum(1 for r in sup if r["verdict"] == "failed")
        crashes = sum(1 for r in sup if r["metrics"].get("crashed"))
        parts.append("%s: %d of %d supported faults contained, %d degraded, %d failed, %d crash%s." % (mode.capitalize(), c, len(sup), d, f, crashes, "" if crashes == 1 else "es"))
    return " ".join(parts) or "No runs."


def hist_svg(h, deadline):
    if not h:
        return ""
    w, ht = 560, 120
    mx = max(b["count"] for b in h) or 1
    bw = w / len(h)
    bars = "".join('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="var(--acc)" opacity=".8"/>' % (i * bw + 1, ht - 20 - (b["count"] / mx) * (ht - 30), bw - 2, (b["count"] / mx) * (ht - 30)) for i, b in enumerate(h))
    lo, hi = h[0]["lo_us"], h[-1]["hi_us"]
    line = ""
    if deadline and hi > lo and lo < deadline:
        import math
        off = deadline > hi
        x_dl = w - 2 if off else w * math.log(deadline / lo) / math.log(hi / lo)
        line = '<line x1="%.1f" x2="%.1f" y1="4" y2="%d" stroke="var(--bad)" stroke-width="2"%s/><text x="%.1f" y="14" text-anchor="end">deadline %s us%s</text>' % (
            x_dl, x_dl, ht - 20, ' stroke-dasharray="4 3"' if off else "", x_dl - 4, E(str(deadline)), " (beyond the baseline max)" if off else "")
    return '<svg viewBox="0 0 %d %d" width="100%%" style="max-width:560px" role="img" aria-label="baseline latency histogram (log scale)">%s%s<text x="0" y="%d">%s us</text><text x="%d" y="%d" text-anchor="end">%s us</text></svg>' % (w, ht, bars, line, ht - 4, E(str(lo)), w, ht - 4, E(str(hi)))


def margin_svg(faults, by):
    rows, h = [], 22
    scale = 12.0
    for i, f in enumerate(faults):
        y = 18 + i * (2 * h + 8)
        rows.append('<text x="0" y="%d">%s</text>' % (y + 12, E(f)))
        for k, mode in enumerate(("bulkhead", "monolith")):
            r = by.get((mode, f))
            yy = y + k * (h - 2) + 4
            if not r or r["status"] != "ok":
                rows.append('<text x="60" y="%d" class="mut">%s %s</text>' % (yy + 12, mode, "unsupported" if r else DASH))
                continue
            m = r["metrics"]
            if m.get("crashed"):
                rows.append('<rect x="60" y="%d" width="%d" height="14" class="bar-m"/><text x="%d" y="%d">%s CRASH</text>' % (yy, 40, 106, yy + 12, mode))
            else:
                mg = m.get("stopping_margin_m") or 0
                rows.append('<rect x="60" y="%d" width="%.1f" height="14" class="bar-b"/><text x="%.1f" y="%d">%s %.2f m</text>' % (yy, max(2, mg * scale), 66 + max(2, mg * scale), yy + 12, mode, mg))
    return '<svg viewBox="0 0 560 %d" width="100%%" style="max-width:560px" role="img" aria-label="stopping margin per fault">%s</svg>' % (18 + len(faults) * (2 * h + 8), "".join(rows))


def render(res, postmortems=None):
    postmortems = postmortems or {}
    runs = res.get("runs", [])
    label = res.get("label", "")
    plat = res.get("platform", {})
    notqnx = "NOT QNX" in label.upper() or "FIXTURE" in label.upper() or plat.get("kind") not in ("qnx",)
    slo = res.get("slo", {})
    base = slo.get("baseline", {})
    by = {(r["mode"], r["fault"]): r for r in runs}
    faults = sorted({r["fault"] for r in runs})
    names = {r["fault"]: r.get("fault_name", r["fault"]) for r in runs}
    out = ['<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Bulkhead containment report</title><style>%s</style></head><body><main>' % CSS]
    out.append("<h1>Bulkhead containment report</h1>")
    out.append('<div class="banner%s" role="note">%s</div>' % ("" if notqnx else " ok", E(label) or DASH))
    out.append('<p class="mut small">%s &middot; generated %s &middot; build %s</p>' % (E(plat.get("uname", "") or DASH), E(res.get("generated", DASH)), E(plat.get("build", "") or DASH)))
    out.append('<div class="card"><div class="sum">%s</div></div>' % E(summary(runs)))
    out.append('<div class="card"><b>Deadline (SLO):</b> %s us &middot; <span class="mut">%s</span><br><span class="small mut">baseline: %s s, n=%s, p50 %s us, p99 %s us, p99.9 %s us, max %s us</span><div style="margin-top:8px">%s</div></div>' % (
        fmt(slo.get("deadline_us")), E(slo.get("method", "")), fmt(base.get("duration_s")), fmt(base.get("n")), fmt(base.get("p50_us")), fmt(base.get("p99_us")), fmt(base.get("p999_us")), fmt(base.get("max_us")), hist_svg(base.get("hist"), slo.get("deadline_us"))))
    out.append("<h2>Scorecard</h2><div class=\"card\"><table><thead><tr><th>Fault</th><th>Bulkhead</th><th>Monolith</th></tr></thead><tbody>")
    for f in faults:
        out.append("<tr><td><b>%s</b><br><span class='small mut'>%s</span></td>" % (E(f), E(names[f])))
        for mode in ("bulkhead", "monolith"):
            r = by.get((mode, f))
            if not r:
                out.append("<td>%s</td>" % DASH)
                continue
            m = r.get("metrics", {})
            if r["status"] != "ok":
                out.append("<td>%s<br><span class='small mut'>%s</span></td>" % (chip("n/a"), E(r.get("unsupported_reason") or "; ".join(r.get("verdict_reasons", [])) or r["status"])))
                continue
            key = "%s-%s-seed%s" % (mode, f, res.get("seed"))
            pm = postmortems.get(r["run_id"]) or postmortems.get(key)
            det = "".join("<dt>%s</dt><dd>%s</dd>" % (E(k), E(json.dumps(v) if isinstance(v, (list, dict)) else str(v))) for k, v in m.items())
            det += "<dt>verdict reasons</dt><dd>%s</dd>" % E("; ".join(r.get("verdict_reasons", [])))
            det += "".join("<dt>evidence: %s</dt><dd>%s</dd>" % (E(k), E(v)) for k, v in r.get("evidence", {}).items())
            pmh = ""
            if pm:
                pmh = "<p class='small'><b>Postmortem</b> (%s, checker %s/%s)</p><ul class='small'>%s</ul>" % (E(pm.get("provider", "")), len(pm.get("sentences", [])), pm.get("checker", {}).get("checked", DASH), "".join("<li>%s</li>" % cites(s["text"]) for s in pm.get("sentences", [])))
                if pm.get("rejected"):
                    pmh += "<details><summary>rejected by checker (%d)</summary><ul class='small'>%s</ul></details>" % (len(pm["rejected"]), "".join("<li>%s <span class='mut'>(%s)</span></li>" % (E(x["text"]), E(x["reason"])) for x in pm["rejected"]))
            out.append("<td>%s<br><span class='small'>misses %s &middot; margin %s &middot; blast %s</span><details><summary>details</summary><dl>%s</dl>%s</details></td>" % (
                chip(r["verdict"]), fmt(m.get("deadline_misses")), "CRASH" if m.get("crashed") else fmt(m.get("stopping_margin_m"), " m"), len(m.get("blast_radius", [])), det, pmh))
        out.append("</tr>")
    out.append("</tbody></table></div>")
    if faults:
        out.append("<h2>Stopping margin per fault</h2><div class='card'>%s</div>" % margin_svg(faults, by))
    out.append("""<h2>How to read this, and its limits</h2><div class="card small"><ul>
<li>Timings come from a virtualised target (QEMU) or from a Linux reference build: <b>relative comparisons are valid, absolute microseconds are not</b>.</li>
<li>Verdicts follow one rule: failed = crash, margin below 1 m, or an attack that should be blocked was not; contained = no deadline misses and blast radius limited to the target; otherwise degraded.</li>
<li>The deadline is derived from a quiet baseline run (3 x p99.9, rounded up); every verdict is relative to it.</li>
<li>The failsafe level of the simulated actuator is a model parameter; results for faults that kill the controller depend on it.</li>
<li>This is an architecture demonstration. It is not hardware-validated and makes no certification claim (ISO 26262 or otherwise).</li>
<li>The AI postmortems are checked for grounding (cited events exist and support the numbers and names); the checker does not prove the explanation is correct.</li></ul></div>""")
    out.append("</main></body></html>")
    return "".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("results")
    ap.add_argument("--postmortems", default="")
    ap.add_argument("--out", default="report/index.html")
    a = ap.parse_args(argv)
    res = json.load(open(a.results))
    pms = {}
    if a.postmortems and os.path.isdir(a.postmortems):
        for fn in os.listdir(a.postmortems):
            if fn.endswith(".postmortem.json"):
                p = json.load(open(os.path.join(a.postmortems, fn)))
                pms[p["run_id"]] = p
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w") as f:
        f.write(render(res, pms))
    print("wrote", a.out)


if __name__ == "__main__":
    main()
