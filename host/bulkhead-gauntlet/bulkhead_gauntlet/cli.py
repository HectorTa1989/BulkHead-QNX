# SPDX-License-Identifier: Apache-2.0
import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time

from .runner import Gauntlet, load_faults, validate_results


def _wait_port(host, port, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        try:
            socket.create_connection((host, port), timeout=1).close()
            return True
        except OSError:
            time.sleep(0.2)
    return False


def main(argv=None):
    ap = argparse.ArgumentParser(prog="bulkhead-gauntlet", description="Run the Bulkhead fault gauntlet and write results.json")
    ap.add_argument("--target", choices=["qnx", "linux-ref"], default="linux-ref")
    ap.add_argument("--guest", default="127.0.0.1", help="guest IP (qnx: from `mkqnximage --getip`)")
    ap.add_argument("--build-dir", default="build/linux", help="linux-ref: directory with the built binaries")
    ap.add_argument("--faults", default="", help="comma list, default: all supported")
    ap.add_argument("--modes", default="bulkhead,monolith")
    ap.add_argument("--baseline-secs", type=int, default=60)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default="runs-local")
    ap.add_argument("--label", default=None)
    ap.add_argument("--verify-seeds", action="store_true", help="run every selected fault twice and compare verdicts (AT5)")
    ap.add_argument("--postmortems", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args(argv)

    faults = load_faults()
    if a.list:
        for f in faults:
            print("%s %s %-40s requires=%s" % (f["id"], f["priority"], f["name"], ",".join(f["requires"]) or "-"))
        return 0
    if a.faults:
        want = a.faults.split(",")
        faults = [f for f in faults if f["id"] in want]
    modes = a.modes.split(",")

    proc = None
    if a.target == "linux-ref":
        run = tempfile.mkdtemp(prefix="bh-run-")
        env = dict(os.environ, BULKHEAD_RUN=run)
        sup = os.path.abspath(os.path.join(a.build_dir, "supervisor"))
        if not os.path.exists(sup):
            sys.exit("build first: make linux")
        proc = subprocess.Popen([sup], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, start_new_session=True)
        if not _wait_port("127.0.0.1", 7701):
            sys.exit("supervisor did not start")
        a.guest = "127.0.0.1"

    g = None
    try:
        g = Gauntlet(a.guest, a.out, seed=a.seed, label=a.label)
        runs = g.matrix(modes, faults, a.baseline_secs)
        if a.verify_seeds:
            ok = True
            for mode in modes:
                g.set_mode(mode)
                for f in faults:
                    r1, r2 = g.run_fault(mode, f), g.run_fault(mode, f)
                    same = r1["verdict"] == r2["verdict"]
                    ok &= same
                    print("verify-seeds %-9s %s %s vs %s %s" % (mode, f["id"], r1["verdict"], r2["verdict"], "OK" if same else "MISMATCH"))
            print("AT5 (same seed, same verdicts):", "PASS" if ok else "FAIL")
        res = g.results(runs)
        validate_results(res)
        os.makedirs(a.out, exist_ok=True)
        p = os.path.join(a.out, "results.json")
        with open(p, "w") as f:
            json.dump(res, f, indent=1)
        print("wrote", p)
        here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        if a.postmortems:
            ic = os.path.join(here, "incident-commander")
            pm = os.path.join(a.out, "postmortems")
            if os.path.isdir(ic):
                for r in runs:
                    if r["status"] == "ok":
                        subprocess.run([sys.executable, "-m", "incident_commander", "--events", os.path.join(a.out, r["evidence"]["events"]),
                                        "--metrics", os.path.join(g.rundir, r["run_id"] + ".metrics.json"), "--run-id", r["run_id"], "--out", pm], cwd=ic, check=False)
            else:
                print("warning: host/incident-commander missing; skipping postmortems")
        if a.report:
            rep = os.path.join(here, "bulkhead-report", "report.py")
            if os.path.exists(rep):
                subprocess.run([sys.executable, rep, p, "--postmortems", os.path.join(a.out, "postmortems"), "--out", os.path.join(a.out, "index.html")], check=False)
            else:
                print("warning: host/bulkhead-report missing; skipping report")
    finally:
        if g:
            try:
                g.ctl.call("shutdown", timeout=5)
            except Exception:
                pass
            g.close()
        if proc:
            time.sleep(0.5)
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
    return 0
