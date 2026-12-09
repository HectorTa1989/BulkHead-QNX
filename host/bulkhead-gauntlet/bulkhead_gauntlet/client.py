# SPDX-License-Identifier: Apache-2.0
"""Telemetry reader (background thread) and control-channel client."""
import json
import socket
import threading
import time


class Telemetry:
    def __init__(self, host, port=7700):
        self.host, self.port = host, port
        self.msgs, self.raw, self.lock, self.hello = [], [], threading.Lock(), None
        self._stop = False
        end = time.time() + 30
        while True:  # telemetry starts a moment after the supervisor
            try:
                self.sock = socket.create_connection((host, port), timeout=10)
                break
            except OSError:
                if time.time() > end:
                    raise
                time.sleep(0.3)
        self.sock.settimeout(1.0)
        self.th = threading.Thread(target=self._run, daemon=True)
        self.th.start()

    def _run(self):
        buf = b""
        while not self._stop:
            try:
                d = self.sock.recv(65536)
                if not d:
                    raise OSError("closed")
            except socket.timeout:
                continue
            except OSError:
                buf = b""
                while not self._stop:  # the stream can drop (e.g. telemetry restarted): reconnect
                    try:
                        self.sock = socket.create_connection((self.host, self.port), timeout=5)
                        self.sock.settimeout(1.0)
                        break
                    except OSError:
                        time.sleep(0.3)
                continue
            buf += d
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                try:
                    m = json.loads(line)
                except ValueError:
                    continue
                with self.lock:
                    if m.get("t") == "hello":
                        self.hello = m
                    self.msgs.append(m)
                    self.raw.append(line.decode())

    def mark(self):
        with self.lock:
            return len(self.msgs)

    def since(self, i):
        with self.lock:
            return self.msgs[i:], self.raw[i:]

    def wait_event(self, i, kind, timeout):
        """Block until an event of `kind` appears after index i; returns it or None."""
        end = time.time() + timeout
        while time.time() < end:
            msgs, _ = self.since(i)
            for m in msgs:
                if m.get("t") == "event" and m.get("kind") == kind:
                    return m
            time.sleep(0.05)
        return None

    def close(self):
        self._stop = True
        try:
            self.sock.close()
        except OSError:
            pass


class Control:
    def __init__(self, host, port=7701):
        self.host, self.port = host, port

    def call(self, cmd, timeout=60, **kw):
        with socket.create_connection((self.host, self.port), timeout=timeout) as s:
            s.sendall((json.dumps(dict(cmd=cmd, **kw)) + "\n").encode())
            line = s.makefile().readline()
        if not line:
            raise ConnectionError("control channel closed")
        return json.loads(line)
