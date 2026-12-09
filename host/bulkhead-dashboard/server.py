#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bulkhead dashboard server (Python 3.10+, standard library only).

* connects to the guest telemetry stream (TCP JSONL, proto v1) and auto-reconnects
* fans every message out to browsers over Server-Sent Events at /stream
* proxies the control channel (one short-lived TCP connection per API call)
* serves the static UI from ./ui and a few read-only JSON endpoints
* records every telemetry line it receives to <record>/dashboard-<UTC>.jsonl

The server never invents telemetry. Messages it originates itself carry t="bridge"
and only describe the state of the host-to-guest connection.
"""
from __future__ import annotations

import argparse
import collections
import datetime as _dt
import json
import mimetypes
import os
import queue
import re
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
UI_DIR = os.path.join(HERE, "ui")

REPLAY_EVENTS = 200
SUBSCRIBER_QUEUE = 4000
HEARTBEAT_S = 15.0
CONTROL_TIMEOUT_S = 10.0
SET_MODE_TIMEOUT_S = 40.0  # guest set_mode may take up to 30 s
MAX_BODY = 64 * 1024
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

# Used only when --faults is missing. Targets/priorities are unknown here on purpose.
BUILTIN_FAULTS = [
    ("F01", "SIGKILL brakectl"),
    ("F02", "CPU hog"),
    ("F03", "Fork bomb"),
    ("F04", "Memory leak in aiperc"),
    ("F05", "Segfault in aiperc"),
    ("F06", "Hang in aiperc"),
    ("F07", "Rogue resmgr_attach /dev/sim/brake"),
    ("F08", "Infotainment opens brake / connects to safety channel"),
    ("F09", "Message flood"),
    ("F11", "Set system clock"),
    ("F12", "Stack smash in tenant"),
    ("F13", "Disk flood"),
    ("F14", "Kill supervisor"),
]


def utc_stamp() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def split_hostport(text: str, default_port: int) -> tuple[str, int]:
    text = text.strip()
    if text.startswith("["):  # [v6]:port
        host, _, rest = text[1:].partition("]")
        port = int(rest[1:]) if rest.startswith(":") and rest[1:] else default_port
        return host, port
    if text.count(":") == 1:
        host, port = text.split(":")
        return host or "127.0.0.1", int(port) if port else default_port
    return text or "127.0.0.1", default_port


class Hub:
    """Holds replay state and fans messages out to subscribers."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.subs: set[queue.Queue] = set()
        self.hello: dict | None = None
        self.procs: dict | None = None
        self.scenario: dict | None = None
        self.tick: dict | None = None
        self.events: collections.deque = collections.deque(maxlen=REPLAY_EVENTS)
        self.last_event_id: str | None = None
        self.epoch = 0
        self.bridge = {"t": "bridge", "connected": False, "guest": "", "epoch": 0, "error": None, "since": time.time()}
        self.stats = {"lines": 0, "bad_lines": 0, "dropped": 0}

    # -- state updates (called from the telemetry thread) ------------------
    def set_bridge(self, **kw) -> None:
        with self.lock:
            self.bridge = {**self.bridge, **kw, "t": "bridge", "epoch": self.epoch}
            msg = dict(self.bridge)
        self._publish(msg)

    def ingest(self, msg: dict) -> None:
        t = msg.get("t")
        bridge_msg = None
        with self.lock:
            self.stats["lines"] += 1
            if t == "hello":
                self.hello = msg
            elif t == "procs":
                self.procs = msg
            elif t == "scenario":
                self.scenario = msg
            elif t == "tick":
                self.tick = msg
            elif t == "event":
                eid = msg.get("id")
                if isinstance(eid, str) and self.last_event_id and eid <= self.last_event_id:
                    # ids are strictly increasing within a guest boot: a smaller id means a new boot
                    self.events.clear()
                    self.epoch += 1
                    self.bridge = {**self.bridge, "epoch": self.epoch}
                    bridge_msg = dict(self.bridge)
                if isinstance(eid, str):
                    self.last_event_id = eid
                self.events.append(msg)
        if bridge_msg:
            self._publish(bridge_msg)
        self._publish(msg)

    def _publish(self, msg: dict) -> None:
        data = json.dumps(msg, separators=(",", ":"))
        is_tick = msg.get("t") == "tick"
        with self.lock:
            subs = list(self.subs)
        for q in subs:
            try:
                q.put_nowait(data)
            except queue.Full:
                # slow browser: shed load, newest ticks first; never block the telemetry thread
                self.stats["dropped"] += 1
                if not is_tick:
                    try:
                        q.get_nowait()
                        q.put_nowait(data)
                    except (queue.Empty, queue.Full):
                        pass

    # -- subscribers --------------------------------------------------------
    def subscribe(self) -> tuple[queue.Queue, list[str]]:
        """Register a subscriber and return (queue, replay lines) atomically."""
        q: queue.Queue = queue.Queue(maxsize=SUBSCRIBER_QUEUE)
        with self.lock:
            replay: list[dict] = [dict(self.bridge)]
            for m in (self.hello, self.procs, self.scenario):
                if m is not None:
                    replay.append(m)
            replay.extend(self.events)
            if self.tick is not None:
                replay.append(self.tick)
            self.subs.add(q)
        return q, [json.dumps(m, separators=(",", ":")) for m in replay]

    def unsubscribe(self, q: queue.Queue) -> None:
        with self.lock:
            self.subs.discard(q)

    def subscriber_count(self) -> int:
        with self.lock:
            return len(self.subs)


class TelemetryClient(threading.Thread):
    """Reads the guest telemetry stream; reconnects with exponential backoff."""

    def __init__(self, hub: Hub, host: str, port: int, record_dir: str | None) -> None:
        super().__init__(name="telemetry-client", daemon=True)
        self.hub, self.host, self.port = hub, host, port
        self.stop_event = threading.Event()
        self.sock: socket.socket | None = None
        self.record_path: str | None = None
        self._rec = None
        if record_dir:
            os.makedirs(record_dir, exist_ok=True)
            self.record_path = os.path.join(record_dir, f"dashboard-{utc_stamp()}.jsonl")
            self._rec = open(self.record_path, "ab", buffering=0)

    def stop(self) -> None:
        self.stop_event.set()
        s = self.sock
        if s:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass

    def run(self) -> None:
        backoff = 0.25
        guest = f"{self.host}:{self.port}"
        while not self.stop_event.is_set():
            try:
                s = socket.create_connection((self.host, self.port), timeout=3.0)
            except OSError as exc:
                self.hub.set_bridge(connected=False, guest=guest, error=f"{type(exc).__name__}: {exc}", since=time.time())
                if self.stop_event.wait(backoff):
                    break
                backoff = min(backoff * 1.7, 5.0)
                continue
            backoff = 0.25
            self.sock = s
            s.settimeout(30.0)  # ticks arrive every 50 ms: 30 s of silence means a dead peer
            self.hub.set_bridge(connected=True, guest=guest, error=None, since=time.time())
            err = "connection closed by guest"
            try:
                buf = b""
                while not self.stop_event.is_set():
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                    while True:
                        nl = buf.find(b"\n")
                        if nl < 0:
                            break
                        line, buf = buf[:nl], buf[nl + 1:]
                        if line.strip():
                            self._handle_line(line)
                    if len(buf) > 4 * 1024 * 1024:
                        buf = b""  # runaway line without a newline: resync
            except OSError as exc:
                err = f"{type(exc).__name__}: {exc}"
            finally:
                try:
                    s.close()
                except OSError:
                    pass
                self.sock = None
            if self.stop_event.is_set():
                break
            self.hub.set_bridge(connected=False, guest=guest, error=err, since=time.time())
            self.stop_event.wait(0.25)

    def _handle_line(self, line: bytes) -> None:
        if self._rec:
            try:
                self._rec.write(line.rstrip(b"\r") + b"\n")
            except OSError:
                pass
        try:
            msg = json.loads(line.decode("utf-8", "replace"))
        except ValueError:
            self.hub.stats["bad_lines"] += 1
            return
        if isinstance(msg, dict):
            self.hub.ingest(msg)
        else:
            self.hub.stats["bad_lines"] += 1


class ControlError(Exception):
    pass


class ControlProxy:
    """One short-lived TCP connection per API call, serialised by a lock."""

    def __init__(self, host: str, port: int) -> None:
        self.host, self.port = host, port
        self.lock = threading.Lock()

    def _exchange(self, sock: socket.socket, rfile, req: dict) -> dict:
        timeout = SET_MODE_TIMEOUT_S if req.get("cmd") == "set_mode" else CONTROL_TIMEOUT_S
        sock.settimeout(timeout)
        sock.sendall((json.dumps(req, separators=(",", ":")) + "\n").encode("utf-8"))
        line = rfile.readline()
        if not line:
            raise ControlError("control channel closed before a response")
        try:
            resp = json.loads(line.decode("utf-8", "replace"))
        except ValueError as exc:
            raise ControlError(f"unparseable control response: {exc}") from exc
        if not isinstance(resp, dict):
            raise ControlError("control response is not an object")
        return resp

    def call_many(self, reqs: list[dict], stop_on_error: bool = True) -> list[dict]:
        """Send requests in order on one connection; returns one response per request sent."""
        out: list[dict] = []
        with self.lock:
            try:
                sock = socket.create_connection((self.host, self.port), timeout=3.0)
            except OSError as exc:
                raise ControlError(f"cannot reach control channel {self.host}:{self.port}: {exc}") from exc
            try:
                rfile = sock.makefile("rb")
                for req in reqs:
                    try:
                        resp = self._exchange(sock, rfile, req)
                    except (OSError, ControlError) as exc:
                        raise ControlError(f"{req.get('cmd')}: {exc}") from exc
                    out.append(resp)
                    if stop_on_error and not resp.get("ok", False):
                        break
            finally:
                try:
                    sock.close()
                except OSError:
                    pass
        return out

    def call(self, req: dict) -> dict:
        return self.call_many([req])[0]


def normalise_faults(doc) -> list[dict]:
    items = doc.get("faults") if isinstance(doc, dict) else doc
    if not isinstance(items, list):
        raise ValueError("faults file must be a list or {\"faults\": [...]}")
    return [f for f in items if isinstance(f, dict) and f.get("id")]


class App:
    """Everything the HTTP handler needs."""

    def __init__(self, guest: tuple[str, int], control: tuple[str, int], results: str | None = None,
                 reports: str | None = None, faults: str | None = None, record: str | None = "./runs-local",
                 ui_dir: str = UI_DIR) -> None:
        self.hub = Hub()
        self.telemetry = TelemetryClient(self.hub, guest[0], guest[1], record)
        self.control = ControlProxy(*control)
        self.results_path, self.reports_dir, self.faults_path = results, reports, faults
        self.ui_dir = ui_dir

    # -- read-only data -------------------------------------------------------
    def faults(self) -> dict:
        if self.faults_path and os.path.isfile(self.faults_path):
            try:
                with open(self.faults_path, "r", encoding="utf-8") as fh:
                    return {"faults": normalise_faults(json.load(fh)), "source": "file", "path": self.faults_path}
            except (OSError, ValueError) as exc:
                note = f"could not read {self.faults_path}: {exc}"
            else:
                note = ""
        else:
            note = "faults file not found" if self.faults_path else "no --faults given"
        return {"faults": [{"id": i, "name": n} for i, n in BUILTIN_FAULTS], "source": "builtin", "note": note}

    def results(self) -> dict | None:
        if self.results_path and os.path.isfile(self.results_path):
            with open(self.results_path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        return None

    def postmortem_path(self, run_id: str) -> str | None:
        if not self.reports_dir or not RUN_ID_RE.match(run_id):
            return None
        p = os.path.join(self.reports_dir, f"{run_id}.postmortem.json")
        return p if os.path.isfile(p) else None

    def postmortem_ids(self) -> list[str]:
        if not self.reports_dir or not os.path.isdir(self.reports_dir):
            return []
        suffix = ".postmortem.json"
        return sorted(n[: -len(suffix)] for n in os.listdir(self.reports_dir) if n.endswith(suffix))


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "BulkheadDashboard/1"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # quiet by default
            if os.environ.get("BULKHEAD_DASH_VERBOSE"):
                sys.stderr.write("[http] " + (fmt % args) + "\n")

        # -- helpers --------------------------------------------------------
        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, code: int, obj) -> None:
            self._send(code, json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8")

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise ValueError("request body too large")
            raw = self.rfile.read(n) if n else b""
            if not raw.strip():
                return {}
            obj = json.loads(raw.decode("utf-8"))
            if not isinstance(obj, dict):
                raise ValueError("request body must be a JSON object")
            return obj

        # -- routing --------------------------------------------------------
        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            url = urlparse(self.path)
            path = url.path
            if path == "/stream":
                return self._stream()
            if path == "/api/faults":
                return self._json(200, app.faults())
            if path == "/api/results":
                try:
                    res = app.results()
                except (OSError, ValueError) as exc:
                    return self._json(500, {"ok": False, "err": f"results file unreadable: {exc}"})
                if res is None:
                    return self._json(404, {"ok": False, "err": "no results file"})
                return self._json(200, res)
            if path == "/api/postmortem":
                run = (parse_qs(url.query).get("run") or [""])[0]
                if not RUN_ID_RE.match(run):
                    return self._json(400, {"ok": False, "err": "bad or missing run id"})
                p = app.postmortem_path(run)
                if not p:
                    return self._json(404, {"ok": False, "err": f"no postmortem for {run}"})
                try:
                    with open(p, "rb") as fh:
                        return self._send(200, fh.read(), "application/json; charset=utf-8")
                except OSError as exc:
                    return self._json(500, {"ok": False, "err": str(exc)})
            if path == "/api/postmortems":
                return self._json(200, {"runs": app.postmortem_ids()})
            if path == "/api/status":
                return self._status()
            if path.startswith("/api/"):
                return self._json(404, {"ok": False, "err": "unknown endpoint"})
            return self._static(path)

        def do_POST(self):
            path = urlparse(self.path).path
            try:
                body = self._body()
            except (ValueError, UnicodeDecodeError) as exc:
                return self._json(400, {"ok": False, "err": f"bad request body: {exc}"})
            try:
                if path == "/api/mode":
                    mode = body.get("mode")
                    if mode not in ("bulkhead", "monolith"):
                        return self._json(400, {"ok": False, "err": "mode must be bulkhead or monolith"})
                    return self._json(200, app.control.call({"cmd": "set_mode", "mode": mode}))
                if path == "/api/scenario":
                    req = {"cmd": "scenario", "kind": body.get("kind", "approach"), "seed": int(body.get("seed", 1))}
                    for k in ("v0", "gap0"):
                        if k in body:
                            req[k] = float(body[k])
                    return self._json(200, app.control.call(req))
                if path == "/api/inject":
                    req = self._inject_req(body)
                    return self._json(200, app.control.call(req))
                if path == "/api/slo":
                    return self._json(200, app.control.call({"cmd": "set_slo", "deadline_us": int(body["deadline_us"])}))
                if path == "/api/run":
                    return self._run(body)
            except (KeyError, TypeError, ValueError) as exc:
                return self._json(400, {"ok": False, "err": f"bad request: {exc}"})
            except ControlError as exc:
                return self._json(502, {"ok": False, "err": str(exc)})
            return self._json(404, {"ok": False, "err": "unknown endpoint"})

        @staticmethod
        def _inject_req(body: dict) -> dict:
            fault = body.get("fault")
            if not isinstance(fault, str) or not re.match(r"^F\d{2}$", fault):
                raise ValueError("fault must look like F06")
            req = {"cmd": "inject", "fault": fault, "at_s": float(body.get("at_s", 1.0))}
            when = body.get("when", "time")
            if when not in ("time", "brake_onset"):
                raise ValueError("when must be time or brake_onset")
            req["when"] = when
            if isinstance(body.get("params"), dict):
                req["params"] = body["params"]
            return req

        def _run(self, body: dict) -> None:
            reqs: list[dict] = []
            # `scenario` configures the NEXT reset; send it first when the caller names a seed/kind
            if "seed" in body or "kind" in body:
                sc = {"cmd": "scenario", "kind": body.get("kind", "approach"), "seed": int(body.get("seed", 1))}
                for k in ("v0", "gap0"):
                    if k in body:
                        sc[k] = float(body[k])
                reqs.append(sc)
            reqs.append({"cmd": "reset"})
            if body.get("fault"):
                reqs.append(self._inject_req(body))
            reqs.append({"cmd": "start"})
            try:
                resps = app.control.call_many(reqs)
            except ControlError as exc:
                return self._json(502, {"ok": False, "err": str(exc)})
            out = {"ok": len(resps) == len(reqs) and all(r.get("ok") for r in resps),
                   "responses": resps, "scenario": None, "reset": None, "inject": None, "start": None}
            for req, resp in zip(reqs, resps):
                out[{"scenario": "scenario", "reset": "reset", "inject": "inject", "start": "start"}[req["cmd"]]] = resp
            if not out["ok"]:
                bad = resps[-1]
                out["err"] = f"{reqs[len(resps) - 1]['cmd']} failed: {bad.get('err', 'unknown error')}"
            self._json(200, out)

        def _status(self) -> None:
            with app.hub.lock:
                bridge = dict(app.hub.bridge)
                last = app.hub.scenario
            info = {"bridge": bridge, "subscribers": app.hub.subscriber_count(), "stats": dict(app.hub.stats),
                    "last_scenario": last, "record": app.telemetry.record_path}
            try:
                resp = app.control.call({"cmd": "status"})
            except ControlError as exc:
                return self._json(502, {"ok": False, "err": str(exc), **info})
            self._json(200, {**resp, **info})

        # -- SSE ------------------------------------------------------------
        def _stream(self) -> None:
            q, replay = app.hub.subscribe()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache, no-store")
                self.send_header("Connection", "close")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()
                self.close_connection = True
                w = self.wfile
                w.write(b"retry: 1000\n\n")
                for data in replay:
                    w.write(b"data: " + data.encode("utf-8") + b"\n\n")
                w.flush()
                last_beat = time.monotonic()
                while True:
                    try:
                        data = q.get(timeout=1.0)
                    except queue.Empty:
                        if time.monotonic() - last_beat >= HEARTBEAT_S:
                            w.write(b": ping\n\n")
                            w.flush()
                            last_beat = time.monotonic()
                        continue
                    # batch whatever else is queued into one write
                    chunks = [b"data: " + data.encode("utf-8") + b"\n\n"]
                    for _ in range(255):
                        try:
                            chunks.append(b"data: " + q.get_nowait().encode("utf-8") + b"\n\n")
                        except queue.Empty:
                            break
                    w.write(b"".join(chunks))
                    w.flush()
                    last_beat = time.monotonic()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                app.hub.unsubscribe(q)

        # -- static ---------------------------------------------------------
        def _static(self, path: str) -> None:
            rel = "index.html" if path in ("/", "") else path.lstrip("/")
            full = os.path.realpath(os.path.join(app.ui_dir, rel))
            root = os.path.realpath(app.ui_dir)
            if os.path.commonpath([root, full]) != root or not os.path.isfile(full):
                return self._json(404, {"ok": False, "err": "not found"})
            ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
                ctype += "; charset=utf-8"
            with open(full, "rb") as fh:
                self._send(200, fh.read(), ctype)

    return Handler


class DashboardServer:
    """Embeddable server (used by the tests and by tools/screenshot.py)."""

    def __init__(self, app: App, bind: str = "127.0.0.1", port: int = 8080) -> None:
        self.app = app
        self.httpd = ThreadingHTTPServer((bind, port), make_handler(app))
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, name="http", daemon=True)

    def start(self) -> "DashboardServer":
        self.app.telemetry.start()
        self._thread.start()
        return self

    def stop(self) -> None:
        self.app.telemetry.stop()
        self.httpd.shutdown()
        self.httpd.server_close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Bulkhead dashboard server")
    ap.add_argument("--guest", default="127.0.0.1:7700", help="guest telemetry HOST[:7700]")
    ap.add_argument("--control", default=None, help="guest control HOST[:7701] (default: --guest host, port 7701)")
    ap.add_argument("--port", type=int, default=8080, help="HTTP port (default 8080)")
    ap.add_argument("--bind", default="127.0.0.1", help="HTTP bind address (default 127.0.0.1)")
    ap.add_argument("--results", help="results.json (bulkhead.results/1) to serve at /api/results")
    ap.add_argument("--reports", help="directory holding <run_id>.postmortem.json files")
    ap.add_argument("--faults", help="faults.json (host/bulkhead-gauntlet/faults.json)")
    ap.add_argument("--record", default="./runs-local", help="directory for dashboard-<UTC>.jsonl (default ./runs-local)")
    a = ap.parse_args(argv)

    ghost, gport = split_hostport(a.guest, 7700)
    chost, cport = split_hostport(a.control, 7701) if a.control else (ghost, 7701)
    app = App((ghost, gport), (chost, cport), a.results, a.reports, a.faults, a.record)
    srv = DashboardServer(app, a.bind, a.port)
    srv.start()
    print(f"bulkhead-dashboard: http://{a.bind}:{srv.port}/  telemetry={ghost}:{gport} control={chost}:{cport}", flush=True)
    if app.telemetry.record_path:
        print(f"recording telemetry to {app.telemetry.record_path}", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        srv.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
