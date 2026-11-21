"""A stdlib stand-in for core.

A real socket, so the client's headers, bodies, timeouts and status handling
are exercised for real rather than monkeypatched away. `calls` and `headers`
are what the literal-body and bearer tests assert against; `hang_seconds` makes
a wedged core.

Two ways to answer. `reply()` registers one canned (status, body) per
(method, path) and is enough for a client test. `router` is a callable
`(method, path, body) -> (status, obj) | None` consulted first, for the answers
that depend on what earlier requests did: the outbox claim hands out one row
per call.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeCore:
    def __init__(self):
        self.calls = []            # list of (method, path, parsed_body_or_None)
        self.headers = []          # request headers, one dict per call
        self.responses = {}        # (method, path) -> (status, obj)
        self.router = None         # callable(method, path, body) -> (status, obj)|None
        self.default = (200, {})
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
                    answer = outer.responses.get(
                        (self.command, self.path.split("?")[0]), outer.default
                    )
                status, obj = answer
                payload = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = _handle
            do_POST = _handle
            do_PUT = _handle

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"

    def start(self):
        # poll_interval, not the 0.5s default: shutdown() blocks until the loop
        # next wakes, and this fixture is now torn down ~150 times a run, which
        # at the default is a minute of the fifth suite spent waiting on select.
        threading.Thread(target=lambda: self._httpd.serve_forever(0.01),
                         daemon=True).start()
        return self

    def stop(self):
        # Idempotent: a test that stops the server to make the core unreachable
        # is still torn down by the fixture afterwards.
        if self._stopped:
            return
        self._stopped = True
        self._httpd.shutdown()
        self._httpd.server_close()

    def reply(self, method, path, status, obj):
        self.responses[(method, path)] = (status, obj)
