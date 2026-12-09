# SPDX-License-Identifier: Apache-2.0
# Uses mock_guest.py (MOCK DATA, not a real system) only to exercise the server plumbing.
import json
import os
import socket
import sys
import tempfile
import time
import unittest
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import mock_guest  # noqa: E402
import server  # noqa: E402


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def get(url):
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.loads(r.read())


def post(url, obj):
    req = urllib.request.Request(url, json.dumps(obj).encode(), {"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read())


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tp, cp = free_port(), free_port()
        cls.g = mock_guest.MockGuest("127.0.0.1", tp, cp).start()
        cls.rec = tempfile.mkdtemp()
        faults = os.path.join(HERE, "..", "..", "bulkhead-gauntlet", "faults.json")
        cls.app = server.App(("127.0.0.1", tp), ("127.0.0.1", cp), None, None, faults, cls.rec)
        cls.srv = server.DashboardServer(cls.app, "127.0.0.1", 0).start()
        cls.base = "http://127.0.0.1:%d" % cls.srv.port
        time.sleep(0.8)

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls.g.stop()

    def test_static_ui_served(self):
        with urllib.request.urlopen(self.base + "/", timeout=5) as r:
            html = r.read().decode()
        self.assertIn("Bulkhead", html)
        self.assertIn("EventSource('/stream')", html)

    def test_faults_from_file(self):
        j = get(self.base + "/api/faults")
        self.assertEqual(j["source"], "file")
        self.assertIn("F05", [f["id"] for f in j["faults"]])

    def test_stream_hello_is_mock_and_recorded(self):
        req = urllib.request.Request(self.base + "/stream")
        got = []
        with urllib.request.urlopen(req, timeout=5) as r:
            end = time.time() + 4
            while time.time() < end and not any(m.get("t") == "tick" for m in got):
                line = r.readline().decode()
                if line.startswith("data:"):
                    got.append(json.loads(line[5:]))
        hello = [m for m in got if m.get("t") == "hello"]
        self.assertTrue(hello and hello[0]["platform"] == "mock")
        self.assertTrue(any(m.get("t") == "tick" for m in got))
        self.assertTrue(os.listdir(self.rec))

    def test_run_and_bad_input(self):
        j = post(self.base + "/api/run", {"seed": 1, "fault": "F05"})
        self.assertTrue(j["ok"], j)
        self.assertFalse(post(self.base + "/api/mode", {"mode": "nonsense"})["ok"])
        self.assertFalse(post(self.base + "/api/inject", {"fault": "../etc"})["ok"])
        with self.assertRaises(urllib.error.HTTPError):
            get(self.base + "/api/postmortem?run=../../etc/passwd")


if __name__ == "__main__":
    unittest.main()
