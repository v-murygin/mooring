"""Fixture worlds for the screen tests: machines and sessions shaped like core's answers.

`serve()` installs a `FakeCore.router` that joins each session with its machine at answer time,
as core's `serialize_session` does, so a test can change a list between two presses.
"""

import re
import urllib.parse
from datetime import UTC, datetime, timedelta

OFFLINE_STATE = "unknown - machine offline"
_STATES = ("starting", "running", "needs_input", "idle", "ended")
_ORIGINS = ("platform", "external")


def iso_ago(seconds: float) -> str:
    """An ISO timestamp `seconds` before now, the way core writes one."""
    return (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat()


_TG_TIME = re.compile(r'<tg-time unix="\d+" format="(?:r|dt)">(.*?)</tg-time>')


def untag(text: str) -> str:
    """`text` with each `<tg-time>` as its fallback text, to compare the words of a screen."""
    return _TG_TIME.sub(r"\1", text)


def tg_time(iso: str, fmt: str, fallback: str) -> str:
    """The `<tg-time>` a screen shows for `iso`."""
    unix = int(datetime.fromisoformat(iso).timestamp())
    return f'<tg-time unix="{unix}" format="{fmt}">{fallback}</tg-time>'


def account(number: int, active: bool = False, email: str | None = None,
            alias: str | None = None, five_hour: int | None = None,
            seven_day: int | None = None, agent: str = "claude", signed_in: bool = True) -> dict:
    """An account as core serves it in a machine's `accounts`: its label is the alias, else
    the email."""
    usage = None
    if five_hour is not None or seven_day is not None:
        usage = {"fiveHour": {"pct": five_hour}, "sevenDay": {"pct": seven_day}}
    return {"agent": agent, "id": number, "label": alias or email or f"user{number}@example.com",
            "active": active, "signed_in": signed_in, "usage": usage}


CLAUDE_MODES = ["ask", "auto_edit", "plan", "auto", "allowed_only", "full"]
CODEX_MODES = ["ask", "auto_edit", "allowed_only", "full"]


def claude_agents(default: str = "opus", auto_switch: bool | None = False) -> list[dict]:
    """A machine's `agents` as its heartbeat reports them: Claude with four models;
    `auto_switch` is cswap's automatic switch (None: the entry has none)."""
    entry = {"agent": "claude", "version": "2.1.329", "signed_in": True, "default_model": default,
             "models": [
                 {"value": "opus", "label": "Opus", "efforts": ["low", "medium", "high", "max"]},
                 {"value": "fable", "label": "Fable", "efforts": ["low", "medium", "high"]},
                 {"value": "sonnet", "label": "Sonnet", "efforts": ["low", "medium", "high"]},
                 {"value": "haiku", "label": "Haiku", "efforts": []}],
             "modes": CLAUDE_MODES,
             "capabilities": {"continue_on_mac": True, "resume": True, "gates_commands": True}}
    if auto_switch is not None:
        entry["auto_switch"] = {"running": auto_switch}
    return [entry]


def codex_agent(signed_in: bool = True) -> dict:
    """Codex's `agents` entry: two models, no `auto` or `plan` mode."""
    return {"agent": "codex", "version": "0.151.0", "signed_in": signed_in,
            "default_model": "gpt-5.5-codex",
            "models": [{"value": "gpt-5.5-codex", "label": "GPT-5.5 Codex",
                        "efforts": ["low", "medium", "high"]},
                       {"value": "gpt-5.5-mini", "label": "GPT-5.5 Mini", "efforts": []}],
            "modes": CODEX_MODES,
            "capabilities": {"continue_on_mac": True, "resume": True, "gates_commands": True}}


def machine(id, name, online=True, active=2, accounts=(1, 2), has_watchdog=False,
            **extra) -> dict:
    """A machine row; `accounts` None is a machine that never reported its accounts. They are
    Claude's: one list for every agent, as core serves it."""
    seen = 12 if online else 7200
    accounts_list = None if accounts is None else [
        account(n, active=n == active) for n in accounts]
    row = {
        "id": id, "name": name, "state": "active", "hostname": f"host-{id}.local",
        "has_watchdog": has_watchdog, "agent_version": "0.2.1", "cswap_version": "0.29.0",
        "boot_time": iso_ago(86400), "roots": ["/Users/me/dev"],
        "recent_folders": [f"/Users/me/dev/proj{n}" for n in range(1, 4)],
        "accounts": accounts_list, "agents": claude_agents(),
        "created_at": iso_ago(30 * 86400), "pair_expires_at": None,
        "last_seen_at": iso_ago(seen),
        "online": online, "last_seen_age_seconds": float(seen),
    }
    return {**row, **extra}


def session(id, machine_id, state="running", kind=None, title=None, **extra) -> dict:
    """A session row; `kind` is the needs-input kind (one open marker of that kind)."""
    assert state in _STATES, state
    markers = []
    if state == "needs_input":
        markers = [{"id": 1, "kind": kind or "permission", "call_key": "call-1",
                    "agent_id": None, "tool_name": "Bash", "options": [], "multi": False,
                    "notified": True, "text": None}]
    ended = state == "ended"
    row = {
        "id": id, "machine_id": machine_id, "origin": "platform", "title": title,
        "cwd": f"/Users/me/dev/proj{id}", "model": "opus", "effort": "high",
        "permission_mode": "auto",
        "agent": "claude", "account": None,
        "agent_session_id": f"{id:08d}-0000-4000-8000-000000000000",
        "agent_pid": None if ended else 4000 + id,
        "agent_pid_start": None if ended else iso_ago(7200),
        "tmux_name": f"cs-{id}", "pane_pid": None if ended else 3000 + id, "generation": 1,
        "state": state, "needs_input_kind": (kind or "permission") if markers else None,
        "markers": markers, "marker_seq": len(markers),
        "end_reason": "exited" if ended else None, "exit_status": 0 if ended else None,
        "last_error": None, "report_status": None, "meta": {}, "created_by": "owner",
        "created_at": iso_ago(7200), "start_result_at": iso_ago(7190),
        "last_activity_at": iso_ago(270), "ended_at": iso_ago(600) if ended else None,
        "prompted": True, "worktree": None,
    }
    return {**row, **extra}


def worktree(**extra) -> dict:
    """A session's `worktree` as core stores it: path, branch, repo, base; `removed_at`,
    `kept_at` and `has_changes` are added by core and passed as `extra`."""
    return {"path": "/Users/me/dev/proj42/.worktrees/cs-42", "branch": "wm/cs-42",
            "repo": "/Users/me/dev/proj42", "base": "1c2d0cc", **extra}


def detail(row, buttons=(), reason=None, questions=None) -> dict:
    """The `GET /api/sessions/<id>` body: `buttons` are the decisions core offers; `questions`
    the `[{text, options, multi}]` of a dialog answered as a whole."""
    answer = {"buttons": [{"decision": decision} for decision in buttons],
              "reason": reason}
    if questions is not None:
        answer["questions"] = questions
    return {"session": {"report": None, "report_attachments": None, "handoff_pending": False,
                        "continue_command": None, "runs_in": None, **row}, "events": [],
            "answer": answer}


def _joined(row: dict, machines: list[dict]) -> dict:
    found = next(m for m in machines if m["id"] == row["machine_id"])
    online = bool(found.get("online"))
    return {**row, "online": online, "machine_name": found["name"],
            "display_state": row["state"] if row["state"] == "ended" or online
            else OFFLINE_STATE}


def _newest_first(rows: list[dict]) -> list[dict]:
    # core: ORDER BY last_activity_at DESC NULLS LAST, id DESC
    by_id = sorted(rows, key=lambda r: r["id"], reverse=True)
    dated = sorted((r for r in by_id if r.get("last_activity_at")),
                   key=lambda r: r["last_activity_at"], reverse=True)
    return dated + [r for r in by_id if not r.get("last_activity_at")]


def _list(query: dict, machines, sessions):
    view = query.get("view", "active")
    if view not in ("active", "ended", "all"):
        return 400, {"detail": "view must be active, ended or all"}
    rows = [r for r in sessions if view == "all" or (r["state"] == "ended") == (view == "ended")]
    if "machine_id" in query:
        rows = [r for r in rows if str(r["machine_id"]) == query["machine_id"]]
    for key, allowed in (("state", _STATES), ("origin", _ORIGINS)):
        if key in query:
            if query[key] not in allowed:
                return 400, {"detail": f"{key} must be one of {', '.join(allowed)}"}
            rows = [r for r in rows if r[key] == query[key]]
    return 200, {"sessions": [_joined(r, machines) for r in _newest_first(rows)]}


def core_moves(sessions, refuse=None, log=None):
    """The POSTs of the two moves as core answers them, over the rows of `sessions`, for
    `serve(extra=...)`. Continue in panel (a `resume` of an external row) takes an idle one and
    makes it a starting platform row; Continue on the Mac (`handoff`) answers `command_id` for an
    idle row and `pending` for one in a turn, with core's refusals. `refuse` maps a path to a
    409 detail; `log` collects `(path, body)` of every POST."""
    def extra(method, path, body):
        if method != "POST":
            return None
        if log is not None:
            log.append((path, body))
        if refuse is not None and path in refuse:
            return 409, {"detail": refuse[path]}
        head, _, verb = path.rpartition("/")
        row = next((r for r in sessions if f"/api/sessions/{r['id']}" == head), None)
        if row is None:
            return 201, {"command_id": 1}
        if verb == "resume":
            live_external = row["origin"] == "external" and row["state"] != "ended"
            if row["state"] != "ended" and not live_external:
                return 409, {"detail": "The session is still running"}
            if live_external and row["state"] != "idle":
                return 409, {"detail": "It is in a turn on Mac Studio - continue once it ends"}
            row.update(generation=row["generation"] + 1, state="starting", ended_at=None,
                       origin="platform")
            return 201, {"command_id": 1}
        if verb == "handoff":
            if row["state"] == "ended":
                return 409, {"detail": "The session has already ended"}
            if row["origin"] == "external":
                return 409, {"detail": "A session started outside the platform already runs "
                                       "on its Mac"}
            if row["state"] == "starting":
                return 409, {"detail": "The session is still starting"}
            if (row.get("capabilities") or {}).get("continue_on_mac") is not True:
                return 400, {"detail": f"cannot_continue_on_mac: {row['agent']} does not "
                                       "reopen a conversation on the Mac"}
            if row.get("handoff_pending"):
                return 409, {"detail": "It continues on Mac Studio once this turn ends"}
            if row["state"] == "idle":
                return 200, {"command_id": "c1"}
            row["handoff_pending"] = True
            return 200, {"pending": True}
        return 201, {"command_id": 1}
    return extra


def serve(fake_core, machines, sessions, details=None, extra=None):
    """Answer `/api/machines`, `/api/sessions?...` and `/api/sessions/<id>` from the lists.

    `details` maps a session id to a `detail()` body (default: `detail(row)` with no
    buttons); `extra` is a router consulted first, for whatever else a test needs.
    """
    details = {} if details is None else details

    def router(method, path, body):
        if extra is not None:
            answer = extra(method, path, body)
            if answer is not None:
                return answer
        if method != "GET":
            return None
        parsed = urllib.parse.urlsplit(path)
        query = dict(urllib.parse.parse_qsl(parsed.query))
        if parsed.path == "/api/machines":
            live = {m["id"]: sum(1 for s in sessions
                                 if s["machine_id"] == m["id"] and s["state"] != "ended")
                    for m in machines}
            return 200, {"machines": [{**m, "non_ended_sessions": live[m["id"]]}
                                      for m in machines]}
        if parsed.path == "/api/sessions":
            return _list(query, machines, sessions)
        head, _, tail = parsed.path.rpartition("/")
        if head == "/api/sessions" and tail.isdigit():
            row = next((r for r in sessions if r["id"] == int(tail)), None)
            body = details.get(int(tail)) or (detail(row) if row is not None else None)
            if body is None:
                return 404, {"detail": "not found"}
            return 200, {**body, "session": _joined(body["session"], machines)}
        return None

    fake_core.router = router
    return router
