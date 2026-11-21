"""A stdlib stand-in for the panel's internal listener.

A real socket, like `fake_core.py`, so `PanelInput`'s headers, bodies, timeouts and
status handling run for real. `calls` and `headers` are what the tests assert against;
`hang_seconds` makes a wedged panel.

Two ways to answer. `script` is a list of `(status, body)` consumed one per call (the
last entry repeats once the list is down to one). `router` is a callable
`(method, path, body) -> (status, body) | None` consulted first. A `str` body is
written as is, so a test can send a garbled answer; anything else is JSON.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakePanel:
    def __init__(self):
        self.calls = []            # list of (method, path, parsed_body_or_None)
        self.headers = []          # request headers, one dict per call
        self.script = [(200, {"sent": True})]
        self.router = None         # callable(method, path, body) -> (status, body)|None
        self.hang_seconds = 0.0
        self._stopped = False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _handle(self):
                if outer.hang_seconds:
                    threading.Event().wait(outer.hang_seconds)
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw = self.rfile.read(length) if length else b""
                body = json.loads(raw) if raw else None
                outer.calls.append((self.command, self.path, body))
                outer.headers.append(dict(self.headers))
                answer = None
                if outer.router is not None:
                    answer = outer.router(self.command, self.path, body)
                if answer is None:
                    answer = outer.script.pop(0) if len(outer.script) > 1 else outer.script[0]
                status, obj = answer
                payload = obj.encode() if isinstance(obj, str) else json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = _handle
            do_POST = _handle

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"

    def start(self):
        threading.Thread(target=lambda: self._httpd.serve_forever(0.01),
                         daemon=True).start()
        return self

    def stop(self):
        # Idempotent: a test that stops the server to make the panel unreachable is
        # still torn down by its fixture afterwards.
        if self._stopped:
            return
        self._stopped = True
        self._httpd.shutdown()
        self._httpd.server_close()
