"""The telegram service's real delivery loop against a real core, sending through the real
Bot API client to a fake Telegram on a loopback port.

Run with the TELEGRAM service's interpreter, `PYTHONPATH=<repo>/telegram`: the agent's venv
does not carry the service. argv: core's URL, the telegram front token, a JSON object of the
chats the fake Telegram refuses (`{"<chat_id>" or "*": [status, description]}`; every other
chat gets its message) and the number of loop turns. Prints one JSON object: the chat of each
send Telegram was asked for, in order, and the loop's log lines.
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from wm_telegram import delivery, tgapi
from wm_telegram.core import Core
from wm_telegram.holder import BotHolder

BOT_ID = 123456
TOKEN = f"{BOT_ID}:" + "x" * 35


def main(core_url: str, front_token: str, refusals_json: str, turns: str) -> None:
    refusals = json.loads(refusals_json)
    asked: list[int] = []

    class Telegram(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            chat = body["chat_id"]
            asked.append(chat)
            refusal = refusals.get(str(chat)) or refusals.get("*")
            if refusal:
                status, answer = refusal[0], {"ok": False, "error_code": refusal[0],
                                              "description": refusal[1]}
            else:
                status, answer = 200, {"ok": True, "result": {"message_id": 1000 + len(asked)}}
            data = json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Telegram)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    tgapi.API_BASE = f"http://127.0.0.1:{server.server_port}"
    holder = BotHolder()
    holder.swap(TOKEN, BOT_ID, 1)
    left = [int(turns)]

    def should_stop() -> bool:
        left[0] -= 1
        return left[0] < 0

    lines: list[str] = []
    delivery.delivery_loop(Core(core_url, front_token), holder, should_stop,
                           sleep_fn=lambda _seconds: None, log=lines.append)
    server.shutdown()
    print(json.dumps({"asked": asked, "log": lines}))


if __name__ == "__main__":
    main(*sys.argv[1:])
