"""Starts the real HTTP server once (on a free port, with a temporary action
log) and gives tests a tiny client. Tests talk HTTP, exactly like the grader."""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.store import Store  # noqa: E402
from server import make_handler  # noqa: E402

LOG_PATH = os.path.join(tempfile.mkdtemp(prefix="alcovia-test-"), "actions_log.jsonl")
STORE = Store(log_path=LOG_PATH)
_server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(STORE))
_server.RequestHandlerClass.log_message = lambda *a: None
threading.Thread(target=_server.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{_server.server_address[1]}"

with open(os.path.join(ROOT, "data", "sample_calls.json"), encoding="utf-8") as _f:
    SAMPLES = json.load(_f)


def http(method, path, body=None, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    request = urllib.request.Request(BASE + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def call(tool, caller_id, role, **args):
    return http("POST", f"/tools/{tool}", {"caller_id": caller_id, "role": role, "args": args})[1]


def reset():
    return http("POST", "/reset", {})[1]


def log_lines():
    if not os.path.exists(LOG_PATH):
        return []
    with open(LOG_PATH, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


class ToolTestCase(unittest.TestCase):
    def setUp(self):
        reset()

    def assertOk(self, response):
        self.assertTrue(response.get("ok"), response)
        return response["data"]

    def assertError(self, response, code):
        self.assertFalse(response.get("ok"), response)
        self.assertEqual(response["error"]["code"], code, response)
        self.assertNotIn("data", response)
        return response["error"]

    def sessions(self, caller_id, role, **args):
        return self.assertOk(call("list_sessions", caller_id, role, **args))["sessions"]

    def session(self, session_id, caller_id, role, **args):
        matches = [s for s in self.sessions(caller_id, role, **args) if s["session_id"] == session_id]
        self.assertEqual(len(matches), 1)
        return matches[0]
