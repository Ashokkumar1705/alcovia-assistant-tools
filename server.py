"""HTTP entry point. Run:  python server.py  (or python3)  [--port 8000]

Routes:
  GET  /tools               tool names, descriptions and argument schemas
  POST /tools/<tool_name>   {"caller_id", "role", "args"} -> {"ok", "data" | "error"}
  POST /reset               restore the original dataset and clear actions_log.jsonl
"""
import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app.store import Store
from app.tools import call_tool, describe_tools


def make_handler(store):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status, body):
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _read_json(self):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            if not raw.strip():
                return {}
            try:
                return json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None

        def do_GET(self):
            path = self.path.split("?")[0].rstrip("/")
            if path == "/tools":
                self._send(200, {"tools": describe_tools()})
            elif path == "/health":
                self._send(200, {"ok": True})
            else:
                self._send(404, {"ok": False, "error": {"code": "not_found", "message": "Unknown route."}})

        def do_POST(self):
            path = self.path.split("?")[0].rstrip("/")
            if path == "/reset":
                store.reset()
                self._send(200, {"ok": True, "data": {"reset": True}})
            elif path.startswith("/tools/"):
                body = self._read_json()
                if body is None:
                    body = "invalid"  # call_tool turns this into invalid_request
                # Tool outcomes, including refusals, are normal results for the
                # model to read, so they are always sent with HTTP 200.
                self._send(200, call_tool(store, path[len("/tools/"):], body))
            else:
                self._send(404, {"ok": False, "error": {"code": "not_found", "message": "Unknown route."}})

        def log_message(self, fmt, *args):
            if os.environ.get("QUIET") != "1":
                super().log_message(fmt, *args)

    return Handler


def main():
    parser = argparse.ArgumentParser(description="Alcovia assistant tool service")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    options = parser.parse_args()

    store = Store()
    for warning in store.warnings:
        print("data:", warning)
    server = ThreadingHTTPServer((options.host, options.port), make_handler(store))
    print(f"Alcovia tools listening on http://{options.host}:{options.port}  (now = {store.now.isoformat()})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
