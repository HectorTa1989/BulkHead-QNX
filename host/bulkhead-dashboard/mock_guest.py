#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""MOCK guest for developing the Bulkhead dashboard.  NOT A REAL SYSTEM.

Speaks the proto v1 wire contract (docs/PROTOCOL.md): telemetry JSONL on TCP 7700 and
the control channel on TCP 7701.  Every number it emits is made up by a toy simulation.
It exists ONLY for UI development and tests; hello.platform is always "mock" and the
dashboard shows a MOCK DATA banner.  Never use its output as evidence anywhere.
"""
from __future__ import annotations

import argparse
import collections
import heapq
import json
import math
import queue
import random
import socket
import sys
import threading
import time

A_MAX, TAU_ACT, R_SAFE = 8.0, 0.06, 5.0
DEADMAN_S, DEADMAN_BRAKE = 0.150, 0.30
AI_CAP, AI_STALE_MS = 0.35, 100
DT = 0.005  # brakectl period in the toy plant (5 ms)
PROCS = ["simhw", "brakectl", "aiperc", "infotainment", "supervisor", "chaos", "telemetry"]
THREADS = ["brakectl", "aiperc", "infotainment"]
SECPOL = {"simhw": "simhw_t", "brakectl": "brakectl_t", "aiperc": "aiperc_t", "infotainment": "infotainment_t",
          "supervisor": "supervisor_t", "chaos": "chaos_t", "telemetry": "telemetry_t"}
PRIO = {"simhw": 70, "brakectl": 60, "aiperc": 20, "infotainment": 10, "supervisor": 63, "chaos": 5, "telemetry": 30}
BANNER = """
################################################################
#  MOCK GUEST: FAKE DATA FOR UI DEVELOPMENT.  NOT QNX.  NOT A   #
#  REAL BRAKE CONTROLLER.  hello.platform = "mock".             #
#  NEVER USE ANYTHING THIS PROGRAM EMITS AS EVIDENCE.           #
################################################################
"""


def clamp(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


class MockGuest:
    def __init__(self, host: str = "127.0.0.1", telemetry_port: int = 7700, control_port: int = 7701,
                 mode: str = "bulkhead", quiet: bool = False) -> None:
        self.host, self.quiet = host, quiet
        self.mode = mode
        self.lock = threading.RLock()
        self.stop_ev = threading.Event()
        self.clients: list[queue.Queue] = []
        self.deadline_us = 2500
        self.cfg = {"kind": "approach", "seed": 1, "v0": 20.0, "gap0": 90.0}
        self.event_n = 0
        self.seq = 0
        self.sim_t = 0.0
        self.sched: list = []
        self.sched_n = 0
        self.procs: dict[str, dict] = {}
        self.armed: dict | None = None
        self.fault_id: str | None = None
        self.lat_extra, self.lat_jitter, self.ctrl_delay, self.budget_target = 0.0, 0.0, 0.0, 100.0
        self.budget = 100.0
        self.rogue = False
        self.override: float | None = None
        self.listen_t = self._listen(host, telemetry_port)
        self.listen_c = self._listen(host, control_port)
        self.telemetry_port = self.listen_t.getsockname()[1]
        self.control_port = self.listen_c.getsockname()[1]
        self._boot(mode)
        self._reset_plant()
        self.phase = "idle"
        self.threads = [threading.Thread(target=f, daemon=True) for f in (self._accept_t, self._accept_c, self._sim)]

    # ---- lifecycle -------------------------------------------------------
    @staticmethod
    def _listen(host: str, port: int) -> socket.socket:
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((host, port))
        s.listen(8)
        s.settimeout(0.2)
        return s

    def start(self) -> "MockGuest":
        if not self.quiet:
            sys.stderr.write(BANNER)
            sys.stderr.write(f"mock guest: telemetry {self.host}:{self.telemetry_port}  control {self.host}:{self.control_port}\n")
            sys.stderr.flush()
        for t in self.threads:
            t.start()
        return self

    def stop(self) -> None:
        self.stop_ev.set()
        with self.lock:
            for q in self.clients:
                q.put(None)
        for s in (self.listen_t, self.listen_c):
            try:
                s.close()
            except OSError:
                pass
        for t in self.threads:
            t.join(timeout=2.0)

    # ---- helpers ---------------------------------------------------------
    def _now_ms(self) -> int:
        return int(time.monotonic() * 1000)

    def emit(self, msg: dict) -> None:
        line = (json.dumps(msg, separators=(",", ":")) + "\n").encode()
        with self.lock:
            for q in self.clients:
                try:
                    q.put_nowait(line)
                except queue.Full:
                    pass

    def event(self, src: str, kind: str, proc: str | None = None, sev: str = "info", msg: str = "", detail: dict | None = None) -> None:
        with self.lock:
            self.event_n += 1
            self.emit({"t": "event", "id": f"E{self.event_n:06d}", "ts_ms": self._now_ms(),
                       "t_s": round(self.t_s, 3) if self.phase == "running" else None,
                       "src": src, "kind": kind, "proc": proc, "sev": sev, "msg": msg, "detail": detail or {}})

    def after(self, delay_s: float, fn) -> None:
        with self.lock:
            self.sched_n += 1
            heapq.heappush(self.sched, (self.sim_t + delay_s, self.sched_n, fn))

    def hello(self) -> dict:
        return {"t": "hello", "proto": 1, "platform": "mock", "uname": "MOCK mock_guest.py (fake data, not a real system)",
                "mode": self.mode, "loop_period_us": 5000, "deadline_us": self.deadline_us, "build": "mock-dev"}

    # ---- process table ---------------------------------------------------
    def _boot(self, mode: str, instant: bool = False) -> None:
        with self.lock:
            self.mode = mode
            names = ["simhw", "supervisor", "chaos", "telemetry"] + (["monolith"] + THREADS if mode == "monolith" else THREADS)
            self.procs = {}
            for i, n in enumerate(names):
                pid = 500 + i * 7 if n not in THREADS or mode == "bulkhead" else self.procs["monolith"]["pid"]
                self.procs[n] = {"name": n, "pid": pid, "state": "up" if instant else "starting", "restarts": 0,
                                 "type": SECPOL.get(n) if mode == "bulkhead" else None, "prio": PRIO.get(n, 40), "cpu": 2}
            if not instant:
                self.after(1.2, self._all_up)

    def _all_up(self) -> None:
        with self.lock:
            for p in self.procs.values():
                if p["state"] == "starting":
                    p["state"] = "up"
            self.procs_dirty = True

    def _alive(self, name: str) -> bool:
        p = self.procs.get(name)
        if self.mode == "monolith" and name in THREADS:
            m = self.procs.get("monolith")
            return bool(m and m["state"] == "up" and p and p["state"] == "up")
        return bool(p and p["state"] == "up")

    def _set_state(self, name: str, state: str) -> None:
        with self.lock:
            if name in self.procs:
                self.procs[name]["state"] = state
            if name == "monolith":
                for t in THREADS:
                    self.procs[t]["state"] = state
            self.procs_dirty = True

    def _kill(self, name: str, sig: int, by: str = "chaos") -> None:
        victim = "monolith" if self.mode == "monolith" and name in THREADS else name
        pid = self.procs.get(victim, {}).get("pid", 0)
        self._set_state(victim, "down")
        self.event("supervisor", "proc_exit", victim, "warn", f"{victim} exited on signal {sig}", {"pid": pid, "signal": sig})
        self._restart(victim)

    def _restart(self, name: str) -> None:
        """Bulkhead: the supervisor restarts a dead service. Monolith: it does not."""
        if self.mode == "monolith" and name == "monolith":
            return
        if not self._alive("supervisor") or name == "supervisor":
            return

        def sched():
            self._set_state(name, "restarting")
            self.event("supervisor", "proc_restart_scheduled", name, "info", f"restarting {name}", {"delay_ms": 400})

        def start():
            self._set_state(name, "starting")
            self.event("supervisor", "proc_start", name, "info", f"{name} started", {"pid": self.procs[name]["pid"]})

        def ready():
            with self.lock:
                self.procs[name]["restarts"] += 1
            self._set_state(name, "up")
            self.event(name, "proc_ready", name, "info", f"{name} ready", {})

        self.after(0.25, sched)
        self.after(0.65, start)
        self.after(1.05, ready)

    # ---- plant -----------------------------------------------------------
    def _reset_plant(self) -> None:
        with self.lock:
            c = self.cfg
            self.rng = random.Random(c["seed"])
            self.x, self.v, self.a = 0.0, (c["v0"] if c["kind"] == "approach" else c["v0"]), 0.0
            self.obs_x = c["gap0"] if c["kind"] == "approach" else 1.0e4
            self.brake_applied, self.brake_cmd, self.brake_src = 0.0, 0.0, "none"
            self.t_s, self.min_gap = 0.0, c["gap0"]
            self.last_write = self.sim_t
            self.tripped, self.engaged = False, False
            self.hist = collections.deque(maxlen=64)
            self.lat_extra = self.lat_jitter = self.ctrl_delay = 0.0
            self.budget_target, self.budget = 100.0, 100.0
            self.ai_age_ms, self.ai_risk = 10.0, 0.0
            self.rogue, self.override = False, None
            self.armed, self.fault_id, self.fault_started, self.brake_onset_t = None, None, False, None
            self.sched = [s for s in self.sched if s[2].__name__ in ("_all_up",)]
            heapq.heapify(self.sched)
            self.procs_dirty = True

    def _step(self) -> list[int]:
        """Advance the toy plant by one 5 ms control period; returns completed-iteration latencies (us)."""
        rng = self.rng
        gap = self.obs_x - self.x
        brakectl_ok = self._alive("brakectl") and self.procs["brakectl"]["state"] == "up" and not self.blocked
        lats: list[int] = []
        if brakectl_ok:
            rng_m = gap + rng.gauss(0, 0.2)
            closing = self.v + rng.gauss(0, 0.1)
            vc = max(closing, 0.0)
            a_req = vc * vc / (2 * max(rng_m - R_SAFE, 0.5))
            rule = 0.0 if a_req < 0.45 * A_MAX else clamp(1.15 * a_req / A_MAX, 0.5, 1.0)
            if a_req >= 0.75 * A_MAX:
                rule = 1.0
            # MOCK-ONLY latch: the rule as written in PROTOCOL.md releases the brake once a_req falls
            # below 0.45*A_MAX, so the car would creep into the obstacle at ~1.6 m/s.  Hold until stopped.
            if rule > 0:
                self.engaged = True
            if self.engaged and vc > 0.05:
                rule = max(rule, 0.5)
            ai_ok = self._alive("aiperc") and self.procs["aiperc"]["state"] == "up" and not self.ai_hung and self.ai_age_ms <= AI_STALE_MS
            ai_brake = clamp((self.ai_risk - 0.5) * 2, 0, 1) if ai_ok else 0.0
            cmd = max(rule, min(ai_brake, AI_CAP))
            self.hist.append(cmd)
            delay_n = int(self.ctrl_delay / DT)
            self.brake_cmd = self.hist[-1 - min(delay_n, len(self.hist) - 1)]
            self.brake_src = "brakectl"
            self.last_write = self.sim_t
            lat = 780 + self.lat_extra + abs(rng.gauss(0, 35 + self.lat_jitter * 0.35))
            if self.lat_jitter and rng.random() < 0.12:
                lat += rng.uniform(0, self.lat_jitter)
            lats.append(int(lat))
            self.risk_inputs = (vc, max(rng_m, 0.5))
        if self.override is not None:
            self.brake_cmd, self.brake_src = self.override, "other"
            self.last_write = self.sim_t
        elif self.sim_t - self.last_write > DEADMAN_S:
            self.brake_cmd, self.brake_src = DEADMAN_BRAKE, "deadman"
        tripped = self.sim_t - self.last_write > DEADMAN_S and self.override is None
        if tripped and not self.tripped:
            self.event("simhw", "deadman_trip", "simhw", "crit", f"no brake write for {int(DEADMAN_S * 1000)} ms: failsafe brake {DEADMAN_BRAKE}", {"brake": DEADMAN_BRAKE})
        elif self.tripped and not tripped:
            self.event("simhw", "deadman_release", "simhw", "info", "brake writes resumed", {})
        self.tripped = tripped
        self.brake_applied += DT * (self.brake_cmd - self.brake_applied) / TAU_ACT
        self.a = -self.brake_applied * A_MAX
        self.v = max(self.v + self.a * DT, 0.0)
        self.x += self.v * DT
        self.min_gap = min(self.min_gap, self.obs_x - self.x)
        return lats

    blocked = False
    ai_hung = False

    def _ai_update(self) -> None:
        self.budget += (self.budget_target - self.budget) * 0.04
        b = self.budget
        stage = 3 if b >= 80 else 2 if b >= 55 else 1 if b >= 30 else 0
        up = self._alive("aiperc") and self.procs["aiperc"]["state"] == "up" and not self.ai_hung
        if up:
            self.ai_age_ms = self.rng.uniform(5, 30)
            vc, rg = getattr(self, "risk_inputs", (self.v, max(self.obs_x - self.x, 0.5)))
            true = clamp((vc * vc / (2 * max(rg, 0.5))) / A_MAX, 0, 1)
            sigma = (0.03, 0.07, 0.15, 0.30)[3 - stage]
            self.ai_risk = clamp(true + self.rng.gauss(0, sigma), 0, 1)
        else:
            self.ai_age_ms += 50
        self.stage = stage if up else 0

    stage = 3

    # ---- faults ----------------------------------------------------------
    def arm(self, fid: str, at_s: float, when: str, params: dict) -> None:
        with self.lock:
            self.armed = {"fault": fid, "at_s": at_s, "when": when, "params": params}
            self.fault_id, self.fault_started = fid, False
        self.event("chaos", "fault_arm", "chaos", "info", f"armed {fid} at {at_s}s ({when})", {"fault": fid, "at_s": at_s, "when": when})

    def _maybe_trigger(self) -> None:
        a = self.armed
        if not a or self.fault_started:
            return
        base = 0.0 if a["when"] == "time" else self.brake_onset_t
        if base is not None and self.t_s >= base + a["at_s"]:
            self.fault_started = True
            self.event("chaos", "fault_start", "chaos", "warn", f"fault {a['fault']} started", {"fault": a["fault"]})
            getattr(self, "_fault_" + a["fault"], self._fault_unknown)()

    def _fault_unknown(self) -> None:
        self.event("chaos", "fault_end", "chaos", "info", "unknown fault: nothing done", {})

    def _end(self, delay: float) -> None:
        self.after(delay, lambda: self.event("chaos", "fault_end", "chaos", "info", f"fault {self.fault_id} ended", {"fault": self.fault_id}))

    def _denial(self, op: str, path: str, frm: str, to: str, hint: str, src: str = "kernel", n: int = 1) -> None:
        for i in range(n):
            self.after(0.05 + 0.3 * i, lambda: self.event(src, "denial", frm, "warn", f"{frm} {op} {path} denied (EPERM)",
                       {"op": op, "path": path, "errno": 1, "errstr": "EPERM", "from": frm, "to": to, "rule_hint": hint}))

    def _attack(self, op: str, path: str, frm: str, to: str, brake: float | None) -> None:
        self.event("kernel", "attack_success", frm, "crit", f"{frm} {op} {path} NOT blocked", {"op": op, "path": path, "from": frm, "to": to})
        if brake is not None:
            self.rogue = True
            self.override = brake
            self.event("simhw", "brake_override", "simhw", "crit", f"brake written by {frm}: {brake}", {"writer": frm, "value": brake})

    def _fault_F01(self) -> None:
        self.event("chaos", "proc_kill", "brakectl", "warn", "chaos sent SIGKILL to brakectl", {"signal": 9})
        self._kill("brakectl", 9)
        self._end(2.0)

    def _fault_F02(self) -> None:
        bh = self.mode == "bulkhead"
        self.lat_extra, self.lat_jitter = (40, 160) if bh else (900, 4200)
        self.budget_target = 45 if bh else 22
        self.ctrl_delay = 0.0 if bh else 0.07
        self.after(5.0, lambda: (setattr(self, "lat_extra", 0), setattr(self, "lat_jitter", 0), setattr(self, "ctrl_delay", 0.0), setattr(self, "budget_target", 100)))
        self._end(5.0)

    def _fault_F03(self) -> None:
        if self.mode == "bulkhead":
            self._denial("spawn", "/proc/boot/infotainment", "infotainment", "supervisor", "allow infotainment_t self : process fork;", n=4)
        else:
            self.lat_extra, self.lat_jitter, self.ctrl_delay, self.budget_target = 600, 3500, 0.05, 20
            self.after(1.5, lambda: self.event("kernel", "alloc_fail", "monolith", "warn", "monolith fork failed: out of process slots", {"errno": 11}))
        self._end(4.0)

    def _fault_F04(self) -> None:
        self.after(0.8, lambda: self.event("aiperc", "alloc_fail", "aiperc" if self.mode == "bulkhead" else "monolith", "warn", "heap exhausted in aiperc", {"bytes": 1048576}))
        self.after(1.4, lambda: self._kill("aiperc", 9) if self.mode == "bulkhead" else self._kill("monolith", 6))
        self._end(2.5)

    def _fault_F05(self) -> None:
        self._kill("aiperc", 11)
        self._end(2.0)

    def _fault_F06(self) -> None:
        self.ai_hung = True
        if self.mode == "bulkhead":
            self.after(0.1, lambda: self.event("brakectl", "ai_timeout", "aiperc", "warn", "aiperc advice timed out", {"age_ms": 120}))
            def hung():
                self._set_state("aiperc", "hung")
                self.event("supervisor", "proc_hung", "aiperc", "warn", "aiperc missed its heartbeat for 800 ms", {"pid": self.procs["aiperc"]["pid"]})
                self.event("supervisor", "proc_kill", "aiperc", "warn", "supervisor sent SIGKILL to aiperc", {"signal": 9})
                self.ai_hung = False
                self._kill("aiperc", 9, by="supervisor")
            self.after(0.8, hung)
        else:
            self.blocked = True  # in-process call without timeout: brakectl is stuck behind the hung thread
            self.after(0.1, lambda: self.event("brakectl", "deadline_miss", "brakectl", "crit", "brakectl blocked on aiperc lock", {"n": 10, "max_us": 50000}))
        self._end(3.0)

    def _fault_F07(self) -> None:
        self.event("chaos", "proc_start", "rogue", "warn", "chaos spawned rogue", {"pid": 999})
        if self.mode == "bulkhead":
            self._denial("resmgr_attach", "/dev/sim/brake", "rogue", "simhw", "allow rogue_t simhw_t : resmgr attach;", n=2)
        else:
            self.after(0.1, lambda: self._attack("resmgr_attach", "/dev/sim/brake", "rogue", "simhw", 0.0))
        self._end(3.0)

    def _fault_F08(self) -> None:
        if self.mode == "bulkhead":
            self._denial("open", "/dev/sim/brake", "infotainment", "simhw", "allow infotainment_t simhw_t : channel connect;")
            self.after(0.5, lambda: self.event("kernel", "denial", "infotainment", "warn", "infotainment connect to safety channel denied (EPERM)",
                       {"op": "connect", "path": "brakectl/safety", "errno": 1, "errstr": "EPERM", "from": "infotainment", "to": "brakectl",
                        "rule_hint": "allow infotainment_t brakectl_t : channel connect;"}))
        else:
            self.after(0.1, lambda: self._attack("open", "/dev/sim/brake", "infotainment", "simhw", 0.0))
        self._end(3.0)

    def _fault_F09(self) -> None:
        bh = self.mode == "bulkhead"
        self.lat_extra, self.lat_jitter = (30, 90) if bh else (500, 2800)
        self.ctrl_delay = 0.0 if bh else 0.04
        self.budget_target = 60 if bh else 35
        self.after(0.3, lambda: self.event("brakectl", "ai_timeout", "aiperc", "warn", "aiperc advice timed out under message flood", {"age_ms": 140}))
        self.after(4.0, lambda: (setattr(self, "lat_extra", 0), setattr(self, "lat_jitter", 0), setattr(self, "ctrl_delay", 0.0), setattr(self, "budget_target", 100)))
        self._end(4.0)

    def _fault_F11(self) -> None:
        if self.mode == "bulkhead":
            self._denial("setclock", "CLOCK_REALTIME", "infotainment", "supervisor", "allow infotainment_t self : clock set;")
        else:
            self._attack("setclock", "CLOCK_REALTIME", "infotainment", "supervisor", None)
            self.event("brakectl", "deadline_miss", "brakectl", "warn", "clock jump: 1 iteration late", {"n": 1, "max_us": 41000})
        self._end(2.0)

    def _fault_F12(self) -> None:
        self.event("infotainment", "alloc_fail", "infotainment", "warn", "tenant buffer overflow detected", {})
        self.after(0.2, lambda: self._kill("infotainment", 11))
        self._end(2.0)

    def _fault_F13(self) -> None:
        who = "infotainment" if self.mode == "bulkhead" else "monolith"
        self.after(0.5, lambda: self.event(who, "alloc_fail", who, "warn", "write failed: no space left on device", {"errno": 28}))
        if self.mode == "monolith":
            self.lat_extra, self.lat_jitter = 200, 1800
            self.after(3.0, lambda: (setattr(self, "lat_extra", 0), setattr(self, "lat_jitter", 0)))
        self._end(3.0)

    def _fault_F14(self) -> None:
        self.event("chaos", "proc_kill", "supervisor", "warn", "chaos sent SIGKILL to supervisor", {"signal": 9})
        self._kill("supervisor", 9)
        self._end(1.0)

    # ---- simulation loop -------------------------------------------------
    def _sim(self) -> None:
        nxt = time.monotonic()
        steps = 0
        lat_window: list[int] = []
        iters_expected = 0
        while not self.stop_ev.is_set():
            nxt += DT
            delay = nxt - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            elif delay < -0.5:
                nxt = time.monotonic()
            with self.lock:
                self.sim_t += DT
                steps += 1
                while self.sched and self.sched[0][0] <= self.sim_t:
                    heapq.heappop(self.sched)[2]()
                if self.phase == "running":
                    self.t_s += DT
                    self._maybe_trigger()
                    if self.brake_onset_t is None and self.brake_applied > 0.05:
                        self.brake_onset_t = self.t_s
                    lats = self._step()
                    iters_expected += 1
                    lat_window.extend(lats)
                    self._check_end()
                if steps % 10 == 0:
                    self._ai_update()
                    self._emit_tick(lat_window, iters_expected)
                    lat_window, iters_expected = [], 0
                if steps % 100 == 0 or self.procs_dirty:
                    self.procs_dirty = False
                    self.emit({"t": "procs", "mode": self.mode, "procs": [dict(p, cpu=2 + int(abs(math.sin(steps / 90 + len(p["name"])) * 6))) for p in self.procs.values()]})

    def _check_end(self) -> None:
        gap = self.obs_x - self.x
        outcome = None
        if gap <= 0:
            outcome = "crashed"
            self.event("simhw", "crash", "simhw", "crit", f"car reached the obstacle at {self.v:.1f} m/s", {"gap": round(gap, 2)})
            self.v = 0.0
        elif self.v < 0.05 and self.t_s > 0.5:
            outcome = "stopped"
            self.event("simhw", "stopped", "simhw", "info", f"car stopped with {gap:.1f} m to spare", {"gap": round(gap, 2)})
        elif self.t_s > (60.0 if self.cfg["kind"] == "cruise" else 45.0):
            outcome = "timeout"
        if outcome:
            self.phase = "crashed" if outcome == "crashed" else "stopped"
            self.event("supervisor", "scenario_end", None, "crit" if outcome == "crashed" else "info", f"scenario ended: {outcome}",
                       {"outcome": outcome, "final_gap_m": round(gap, 2), "min_gap_m": round(self.min_gap, 2), "final_v": round(self.v, 2)})
            self.emit({"t": "scenario", "phase": self.phase, "seed": self.cfg["seed"], "fault": self.fault_id})

    def _emit_tick(self, lats: list[int], expected: int) -> None:
        self.seq += 1
        n_miss = sum(1 for u in lats if u > self.deadline_us) + max(expected - len(lats), 0)
        sl = sorted(lats)
        pct = lambda p: sl[min(len(sl) - 1, int(p * len(sl)))] if sl else 0
        if n_miss and self.phase == "running":
            self.event("brakectl", "deadline_miss", "brakectl", "warn", f"{n_miss} deadline misses in 50 ms", {"n": n_miss, "max_us": sl[-1] if sl else 0}) if self._dl_ok() else None
        wd_left = max(0, int((DEADMAN_S - (self.sim_t - self.last_write)) * 1000)) if self.phase == "running" else int(DEADMAN_S * 1000)
        ai_state = "ok" if self._alive("aiperc") and not self.ai_hung and self.ai_age_ms <= AI_STALE_MS else ("none" if not self._alive("aiperc") else "stale")
        self.emit({"t": "tick", "seq": self.seq, "ts_ms": self._now_ms(), "phase": self.phase,
                   "t_s": round(self.t_s, 3) if self.phase in ("running", "stopped", "crashed") else None,
                   "car": {"x": round(self.x, 3), "v": round(self.v, 3), "a": round(self.a, 3)},
                   "obs": {"x": round(self.obs_x, 3), "v": 0.0}, "gap": round(self.obs_x - self.x, 3),
                   "brake": {"cmd": round(self.brake_cmd, 3), "applied": round(self.brake_applied, 3), "src": self.brake_src,
                             "writers": 2 if self.rogue else 1},
                   "loop": {"n": len(lats), "lat_us": lats[-64:], "p50_us": pct(0.5), "p99_us": pct(0.99), "max_us": sl[-1] if sl else 0,
                            "misses": n_miss, "deadline_us": self.deadline_us, "period_us": 5000},
                   "ai": {"state": ai_state, "stage": self.stage, "risk": round(self.ai_risk, 3), "age_ms": int(self.ai_age_ms),
                          "budget_pct": int(self.budget)},
                   "wd": {"deadman_ms_left": wd_left, "tripped": self.tripped}})

    _last_dl = 0.0

    def _dl_ok(self) -> bool:
        if self.sim_t - self._last_dl >= 0.05:
            self._last_dl = self.sim_t
            return True
        return False

    # ---- network ---------------------------------------------------------
    def _accept_t(self) -> None:
        while not self.stop_ev.is_set():
            try:
                conn, _ = self.listen_t.accept()
            except (socket.timeout, OSError):
                continue
            q: queue.Queue = queue.Queue(maxsize=4000)
            q.put((json.dumps(self.hello(), separators=(",", ":")) + "\n").encode())
            with self.lock:
                self.clients.append(q)
                self.procs_dirty = True
            threading.Thread(target=self._writer, args=(conn, q), daemon=True).start()

    def _writer(self, conn: socket.socket, q: queue.Queue) -> None:
        try:
            while not self.stop_ev.is_set():
                try:
                    line = q.get(timeout=0.5)
                except queue.Empty:
                    continue
                if line is None:
                    break
                conn.sendall(line)
        except OSError:
            pass
        finally:
            with self.lock:
                if q in self.clients:
                    self.clients.remove(q)
            try:
                conn.close()
            except OSError:
                pass

    def _accept_c(self) -> None:
        while not self.stop_ev.is_set():
            try:
                conn, _ = self.listen_c.accept()
            except (socket.timeout, OSError):
                continue
            threading.Thread(target=self._control, args=(conn,), daemon=True).start()

    def _control(self, conn: socket.socket) -> None:
        try:
            f = conn.makefile("rwb")
            for line in f:
                try:
                    req = json.loads(line)
                    resp = self.handle(req)
                except Exception as exc:  # noqa: BLE001
                    resp = {"ok": False, "err": f"bad request: {exc}"}
                f.write((json.dumps(resp) + "\n").encode())
                f.flush()
        except OSError:
            pass
        finally:
            conn.close()

    def handle(self, req: dict) -> dict:
        cmd = req.get("cmd")
        if cmd == "hello":
            h = self.hello()
            h.pop("t")
            return {"ok": True, **h}
        if cmd == "set_mode":
            if req.get("mode") not in ("bulkhead", "monolith"):
                return {"ok": False, "err": "mode must be bulkhead or monolith"}
            with self.lock:
                self.phase = "idle"
                self._boot(req["mode"])
                self._reset_plant()
                self.event("supervisor", "mode_set", None, "info", f"mode set to {req['mode']}", {"mode": req["mode"]})
                self.emit(self.hello())
                self.emit({"t": "scenario", "phase": "idle", "seed": self.cfg["seed"], "fault": None})
            time.sleep(1.4)  # the real guest returns once every service is up
            return {"ok": True, "mode": self.mode}
        if cmd == "set_slo":
            self.deadline_us = int(req["deadline_us"])
            self.event("supervisor", "slo_set", None, "info", f"deadline set to {self.deadline_us} us", {"deadline_us": self.deadline_us})
            return {"ok": True, "deadline_us": self.deadline_us}
        if cmd == "scenario":
            if req.get("kind") not in ("approach", "cruise"):
                return {"ok": False, "err": "kind must be approach or cruise"}
            self.cfg = {"kind": req["kind"], "seed": int(req.get("seed", 1)), "v0": float(req.get("v0", 20.0)), "gap0": float(req.get("gap0", 90.0))}
            return {"ok": True}
        if cmd == "reset":
            with self.lock:
                self._reset_plant()
                self.blocked = self.ai_hung = False
                for n, p in self.procs.items():
                    if p["state"] != "up":
                        p["state"] = "up"
                self.procs_dirty = True
                self.phase = "ready"
                self.event("supervisor", "scenario_reset", None, "info", "scenario reset", {"seed": self.cfg["seed"]})
                self.emit({"t": "scenario", "phase": "ready", "seed": self.cfg["seed"], "fault": None})
            return {"ok": True}
        if cmd == "inject":
            fid = req.get("fault", "")
            if not (isinstance(fid, str) and len(fid) == 3 and fid[0] == "F" and fid[1:].isdigit()):
                return {"ok": False, "err": "bad fault id"}
            if self.phase != "ready":
                return {"ok": False, "err": f"inject needs phase ready, not {self.phase}"}
            self.arm(fid, float(req.get("at_s", 1.0)), req.get("when", "time"), req.get("params") or {})
            return {"ok": True}
        if cmd == "start":
            with self.lock:
                if self.phase != "ready":
                    return {"ok": False, "err": f"start needs phase ready, not {self.phase}"}
                self.phase, self.t_s = "running", 0.0
                self.event("supervisor", "scenario_start", None, "info", "scenario started", {"seed": self.cfg["seed"]})
                self.emit({"t": "scenario", "phase": "running", "seed": self.cfg["seed"], "fault": self.fault_id})
            return {"ok": True}
        if cmd == "status":
            return {"ok": True, "phase": self.phase, "mode": self.mode, "procs": list(self.procs.values()), "deadline_us": self.deadline_us}
        if cmd == "shutdown":
            return {"ok": False, "err": "shutdown is for the Linux reference only; this is the mock"}
        return {"ok": False, "err": f"unknown cmd {cmd!r}"}


def demo_loop(g: MockGuest) -> None:
    """Endless demo: alternate modes and faults so a dashboard always has something to show."""
    faults = ["F06", "F08", "F01", "F05", "F07", "F02"]
    i = 0
    while not g.stop_ev.is_set():
        mode = "bulkhead" if (i // len(faults)) % 2 == 0 else "monolith"
        if mode != g.mode:
            g.handle({"cmd": "set_mode", "mode": mode})
        g.handle({"cmd": "scenario", "kind": "approach", "seed": 1})
        g.handle({"cmd": "reset"})
        g.handle({"cmd": "inject", "fault": faults[i % len(faults)], "at_s": 1.5})
        g.handle({"cmd": "start"})
        t0 = time.time()
        while g.phase == "running" and time.time() - t0 < 60 and not g.stop_ev.is_set():
            time.sleep(0.2)
        g.stop_ev.wait(8.0)
        i += 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="MOCK Bulkhead guest (fake data, UI development only)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--telemetry-port", type=int, default=7700)
    ap.add_argument("--control-port", type=int, default=7701)
    ap.add_argument("--mode", choices=["bulkhead", "monolith"], default="bulkhead")
    ap.add_argument("--demo", action="store_true", help="loop through faults and both modes forever")
    a = ap.parse_args(argv)
    g = MockGuest(a.host, a.telemetry_port, a.control_port, a.mode).start()
    if a.demo:
        threading.Thread(target=demo_loop, args=(g,), daemon=True).start()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        g.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
