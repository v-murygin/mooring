"""A stdlib stand-in for core on a real socket, so the client's headers, bodies, timeouts and
statuses run for real; `hang_seconds` makes a wedged core.

`reply()` registers one canned (status, body) per (method, path); `router`, consulted first,
answers what depends on earlier requests. `Schedules` serves core's schedule shapes and refusal
texts over in-memory rows; a test sets `next_run_at` itself.
"""
import json
import re
import threading
from datetime import UTC, datetime, timedelta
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
                if status in (204, 304):  # core sends no body on these (http._send)
                    self.send_response(status)
                    self.end_headers()
                    return
                payload = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            do_GET = _handle
            do_POST = _handle
            do_PUT = _handle
            do_PATCH = _handle
            do_DELETE = _handle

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


# --- schedules ---------------------------------------------------------------------------------

NO_PROMPT = "This session has no first prompt - create the schedule in the panel"
PASSED = "That time has passed"
OWNER_TZ = "America/New_York"
_FIELDS = {"name", "machine_id", "cwd", "prompt", "title", "model", "effort", "permission_mode",
           "switch_to", "worktree", "recurrence", "tz", "overlap", "catch_up_minutes", "enabled"}
_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _iso(at: datetime) -> str:
    return at.isoformat()


def in_seconds(seconds: float) -> str:
    """An ISO time `seconds` from now (negative: in the past), as core writes one."""
    return _iso(datetime.now(UTC) + timedelta(seconds=seconds))


def describe(rule: dict, tz: str = OWNER_TZ) -> str:
    """core's `recurrence.describe` for the rules these tests use."""
    if rule["kind"] == "once":
        day = datetime.fromisoformat(rule["date"])
        words = f"Once on {_DAYS[day.weekday()]} {day:%b} {day.day} at {rule['time']}"
    elif rule["kind"] == "daily":
        days = rule.get("days") or []
        if not days or len(days) == 7:
            words = f"Every day at {rule['time']}"
        elif days == [1, 2, 3, 4, 5]:
            words = f"Weekdays at {rule['time']}"
        else:
            words = f"{', '.join(_DAYS[d - 1] for d in days)} at {rule['time']}"
    elif rule["kind"] == "interval":
        hours, minutes = divmod(rule["every_minutes"], 60)
        words = f"Every {hours} h" if not minutes else f"Every {rule['every_minutes']} min"
    elif rule["day"] == -1:
        words = f"Monthly on the last day at {rule['time']}"
    else:
        words = f"Monthly on day {rule['day']} at {rule['time']}"
    if tz != OWNER_TZ:
        words += f" ({tz.rsplit('/', 1)[-1].replace('_', ' ')})"
    return words


def _normal(rule: dict) -> dict:
    """core stores a daily rule's `days` sorted, `[]` for every day."""
    if rule.get("kind") == "daily":
        return {**rule, "days": sorted(rule.get("days") or [])}
    return dict(rule)


class Schedules:
    """core's `/api/schedules` routes over `rows` (views by id) and `runs` (by schedule id,
    newest due first). `machines` maps a machine id to `{name, online}`, `sessions` a session
    id to `{machine_id, cwd, title, start_prompt, model, effort, permission_mode}`. `posts` is
    every write a test may assert on: `(method, path, body)`."""

    def __init__(self, machines=None, sessions=None):
        self.machines = machines or {1: {"name": "Mac Studio", "online": True}}
        self.sessions = sessions or {}
        self.rows = {}
        self.runs = {}
        self._next_id = 1
        self._next_run = 1
        self._next_session = 900

    def add(self, name="Daily report", machine_id=1, recurrence=None, enabled=True,
            next_run_at="default", runs=(), **extra) -> dict:
        """A schedule row as core's view serves it; `runs` are `run()` rows, newest first."""
        rule = _normal(recurrence or {"kind": "daily", "time": "09:00"})
        sid = extra.pop("id", None) or self._next_id
        self._next_id = max(self._next_id, sid) + 1
        tz = extra.pop("tz", OWNER_TZ)
        if next_run_at == "default":
            next_run_at = in_seconds(14 * 3600) if enabled else None
        view = {
            "id": sid, "name": name, "machine_id": machine_id, "cwd": "/Users/me/dev/proj",
            "prompt": "Summarise yesterday's failures", "title": None, "model": "opus",
            "effort": "high", "permission_mode": "auto", "switch_to": None, "worktree": False,
            "recurrence": rule, "tz": tz, "anchor_at": in_seconds(-86400), "overlap": "skip",
            "catch_up_minutes": 720, "enabled": enabled, "next_run_at": next_run_at,
            "created_by": "panel", "created_at": in_seconds(-86400),
            "updated_at": in_seconds(-3600), "machine_name": self.machines[machine_id]["name"],
            "describe": describe(rule, tz), "last_run": None,
        }
        view.update(extra)
        self.rows[sid] = view
        self.runs[sid] = list(runs)
        self._last(sid)
        return view

    def run(self, schedule_id, due_at, status="started", session_id=None, reason=None,
            manual=False, display_state=None) -> dict:
        """A run row as `GET /api/schedules/<id>` lists it."""
        run_id = self._next_run
        self._next_run += 1
        return {"id": run_id, "schedule_id": schedule_id, "due_at": due_at, "manual": manual,
                "status": status, "reason": reason, "session_id": session_id,
                "created_at": due_at, "updated_at": due_at, "display_state": display_state}

    def _last(self, sid):
        runs = self.runs[sid]
        newest = max(runs, key=lambda r: r["due_at"]) if runs else None
        self.rows[sid]["last_run"] = None if newest is None else {
            k: newest[k] for k in ("status", "due_at", "session_id", "reason")}

    def _upcoming(self, view):
        if not view["enabled"] or view["next_run_at"] is None:
            return []
        first = datetime.fromisoformat(view["next_run_at"])
        return [_iso(first + timedelta(days=n)) for n in range(5)]

    def _create(self, body):
        unknown = sorted(set(body) - _FIELDS - {"from_session"})
        if unknown:
            return 400, {"detail": f"unknown field {unknown[0]!r}"}
        given = dict(body)
        if "from_session" in given:
            source = self.sessions.get(given.pop("from_session"))
            if source is None:
                return 404, {"detail": "not found"}
            prompt = source.get("start_prompt")
            if prompt is None and "prompt" not in given:
                return 400, {"detail": NO_PROMPT}
            named = prompt if prompt is not None else given["prompt"]
            given = {"machine_id": source["machine_id"], "cwd": source["cwd"],
                     "prompt": prompt, "name": (source.get("title")
                                                 or " ".join(named.split())[:40])[:80],
                     **{k: source[k] for k in ("model", "effort", "permission_mode")}, **given}
        rule = given.pop("recurrence", None)
        if not isinstance(rule, dict):
            return 400, {"detail": "recurrence is required" if rule is None
                         else "recurrence must be an object"}
        step = (rule.get("every_minutes") or 60) * 60 if rule["kind"] == "interval" else 10 * 3600
        step += 30  # a render a moment later still reads the whole hour
        view = self.add(recurrence=rule, next_run_at=in_seconds(step), created_by="telegram",
                        **given)
        return 201, {"schedule": view}

    def _update(self, view, body):
        unknown = sorted(set(body) - _FIELDS)
        if unknown:
            return 400, {"detail": f"unknown field {unknown[0]!r}"}
        if "enabled" in body:
            if not isinstance(body["enabled"], bool):
                return 400, {"detail": "enabled must be true or false"}
            if body["enabled"] and not view["enabled"]:
                rule = view["recurrence"]
                if rule["kind"] == "once":
                    return 400, {"detail": PASSED}
                view["next_run_at"] = in_seconds(10 * 3600)
            if not body["enabled"]:
                view["next_run_at"] = None
                for run in self.runs[view["id"]]:
                    if run["status"] == "waiting":
                        run.update(status="cancelled", reason="schedule paused")
                self._last(view["id"])
        if "recurrence" in body:
            body = {**body, "recurrence": _normal(body["recurrence"])}
            view["describe"] = describe(body["recurrence"], view["tz"])
        view.update(body)
        view["updated_at"] = in_seconds(0)
        return 200, {"schedule": view}

    def _run_now(self, view):
        machine = self.machines[view["machine_id"]]
        if not machine.get("online"):
            return 409, {"detail": f"{machine['name']} is offline"}
        session_id = self._next_session
        self._next_session += 1
        run = self.run(view["id"], in_seconds(0), session_id=session_id, manual=True,
                       display_state="starting")
        self.runs[view["id"]].insert(0, run)
        self._last(view["id"])
        return 201, {"run_id": run["id"], "session_id": session_id}

    def route(self, method, path, body):
        """A FakeCore router for `/api/schedules...`; None for any other path."""
        if path == "/api/schedules":
            if method == "GET":
                rows = sorted(self.rows.values(), key=lambda v: (v["name"], v["id"]))
                return 200, {"schedules": rows}
            if method == "POST":
                return self._create(body or {})
            return None
        match = re.fullmatch(r"/api/schedules/(\d+)(/run)?", path)
        if match is None:
            return None
        view = self.rows.get(int(match[1]))
        if view is None:
            return 404, {"detail": "not found"}
        if match[2]:
            return self._run_now(view) if method == "POST" else None
        if method == "GET":
            return 200, {"schedule": view, "runs": self.runs[view["id"]][:50],
                         "upcoming": self._upcoming(view)}
        if method == "PATCH":
            return self._update(view, body or {})
        if method == "DELETE":
            del self.rows[view["id"]]
            return 204, {}
        return None


# --- the bot and its chats ---------------------------------------------------------------------

CODE = "BRW6-K5HH"


class BotConfig:
    """core's routes the telegram service follows the panel through: the config, the token, the
    env import, the status report and the link codes. A test changes the fields between turns.
    `imports`, `statuses` and `codes` record every write, refused ones too. `ever_configured`
    None follows `configured` (the row exists while a bot does); `removed` marks a row whose
    bot was removed in the panel, not one whose token core can no longer read."""

    def __init__(self, token=None, version=None, chats=(), ever_configured=None):
        self.token = token
        self.version = version if version is not None else (1 if token else 0)
        self.chats = [{"chat_id": c, "muted": False} for c in chats]
        self.ever_configured = ever_configured
        self.removed = False
        self.source = "panel"       # who saved the token: "panel" or "env_import"
        self.import_answer = None   # (status, obj) that replaces the import's own answer
        self.status_answer = None   # (status, obj) that replaces the status report's answer
        self.code_answer = None     # (status, obj) that replaces a minted code
        self.imports, self.statuses, self.codes = [], [], []

    def save(self, token, chats=None):
        """The panel saved `token`: the version goes up; another bot drops every chat."""
        if self.bot_id is not None and token.split(":", 1)[0] != str(self.bot_id):
            self.chats = []
        self.token, self.version, self.source = token, self.version + 1, "panel"
        if chats is not None:
            self.chats = [{"chat_id": c, "muted": False} for c in chats]

    @property
    def bot_id(self):
        return int(self.token.split(":", 1)[0]) if self.token else None

    def config(self):
        ever = self.ever_configured if self.ever_configured is not None else bool(self.token)
        return {"version": self.version, "configured": self.token is not None,
                "ever_configured": ever, "bot_id": self.bot_id, "chats": list(self.chats)}

    def route(self, method, path, body):
        if (method, path) == ("GET", "/api/telegram/config"):
            return 200, self.config()
        if (method, path) == ("GET", "/api/telegram/bot/token"):
            if self.token is None:
                return 404, {"detail": "No readable bot token"}
            return 200, {"version": self.version, "token": self.token}
        if (method, path) == ("POST", "/api/telegram/import"):
            self.imports.append(body)
            if self.import_answer is not None:
                return self.import_answer
            if self.config()["ever_configured"]:
                same = (self.token == body["token"] and self.source == "env_import"
                        and any(c["chat_id"] == body["chat_id"] for c in self.chats))
                if same:  # a repeat of the import that made the row
                    return 200, {"bot_id": self.bot_id, "chat_id": body["chat_id"]}
                return 409, {"detail": "A bot is already configured"}
            self.token, self.version, self.source = body["token"], 1, "env_import"
            self.chats = [{"chat_id": body["chat_id"], "muted": False}]
            return 201, {"bot_id": self.bot_id, "chat_id": body["chat_id"]}
        if (method, path) == ("POST", "/api/telegram/status"):
            self.statuses.append(body)
            if self.status_answer is not None:
                return self.status_answer
            if not self.config()["ever_configured"]:  # no row: the env pair's status
                return 200, {"status": body}
            if self.removed:
                return 404, {"detail": "No bot is configured"}
            version = body.get("version")
            if version is not None and version != self.version:
                return 409, {"detail": "The bot changed since this check"}
            return 200, {"status": body}
        if (method, path) == ("POST", "/api/telegram/link-codes"):
            self.codes.append(body)
            if self.code_answer is not None:
                return self.code_answer
            return 201, {"code": CODE, "expires_at": in_seconds(600)}
        return None


# --- topics ------------------------------------------------------------------------------------

ARCHIVED_TOPIC = "Archived sessions have no topic"


class Topics:
    """Core's topic routes (R1-R5) over in-memory rows."""

    def __init__(self):
        self.bound = {}        # (chat_id, session_id) -> topic id
        self.names = {}        # session_id -> name (default f"Session {sid}")
        self.targets = {}      # session_id -> R4 body without other_prompt
        self.archived = set()  # session ids: R1/R2 answer 409, R5 lists their bindings
        self.bind_answer = None  # (status, obj) replacing R2's answer once set
        self.binds, self.drops = [], []

    def _target(self, session_id):
        base = {"session_id": session_id, "origin": "platform", "state": "running",
                "needs_input_kind": None, "open_markers": 0}
        return {**base, **self.targets.get(session_id, {}), "other_prompt": None}

    def _bind(self, chat_id, session_id, body):
        self.binds.append((chat_id, session_id, (body or {}).get("message_thread_id")))
        if self.bind_answer is not None:
            return self.bind_answer
        if session_id in self.archived:
            return 409, {"detail": ARCHIVED_TOPIC}
        topic_id = body["message_thread_id"]
        stored = self.bound.get((chat_id, session_id))
        if stored is not None:
            return 200, {"session_id": session_id, "message_thread_id": stored,
                         "created": False}
        owner = [s for (c, s), t in self.bound.items() if c == chat_id and t == topic_id]
        if owner:
            return 409, {"detail": "That topic belongs to another session"}
        self.bound[(chat_id, session_id)] = topic_id
        return 200, {"session_id": session_id, "message_thread_id": topic_id, "created": True}

    def _drop(self, chat_id, session_id, body):
        topic_id = body["message_thread_id"]
        self.drops.append((chat_id, session_id, topic_id))
        dropped = self.bound.get((chat_id, session_id)) == topic_id
        if dropped:
            del self.bound[(chat_id, session_id)]
        return 200, {"dropped": dropped}

    def route(self, method, path, body):
        """A FakeCore router for `/api/telegram/topics...`; None for any other path."""
        route, _, query = path.partition("?")
        if (method, route) == ("GET", "/api/telegram/topics/archived"):
            limit = int(query.removeprefix("limit=") or 10)
            rows = sorted(((s, c, t) for (c, s), t in self.bound.items() if s in self.archived))
            return 200, {"topics": [{"chat_id": c, "session_id": s, "message_thread_id": t}
                                    for s, c, t in rows[:limit]]}
        match = re.fullmatch(r"/api/telegram/topics/(-?\d+)/sessions/(\d+)(/drop)?", route)
        if match:
            chat_id, session_id = int(match[1]), int(match[2])
            if match[3]:
                return self._drop(chat_id, session_id, body) if method == "POST" else None
            if method == "GET":
                if session_id in self.archived:
                    return 409, {"detail": ARCHIVED_TOPIC}
                return 200, {"session_id": session_id,
                             "message_thread_id": self.bound.get((chat_id, session_id)),
                             "name": self.names.get(session_id, f"Session {session_id}")}
            return self._bind(chat_id, session_id, body) if method == "PUT" else None
        match = re.fullmatch(r"/api/telegram/topics/(-?\d+)/by-id/(\d+)", route)
        if match and method == "GET":
            chat_id, topic_id = int(match[1]), int(match[2])
            for (chat, session_id), bound in self.bound.items():
                if chat == chat_id and bound == topic_id:
                    return 200, self._target(session_id)
            return 404, {"detail": "not found"}
        return None
