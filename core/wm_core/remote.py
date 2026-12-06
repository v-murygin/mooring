"""A notice when a session is started or resumed, a Mac's account is switched, or a machine shell
is opened, from the panel or Telegram, so someone who got into either one leaves a trace.

Kind `remote_action`: silent out of the box; `normal` makes a sound and also sends it by web
push; `off` drops it. It goes to the main chat, never to a session's topic. A start or resume
is one notice per command; a shell is one notice per browser socket.
"""

from . import notify

KIND = "remote_action"
SHIELD = "\U0001f6e1️"
FRONTS = {"panel": "the panel", "telegram": "Telegram"}
_STATUS = {"start": "Started", "resume": "Resumed"}


def _session(conn, session_id: int) -> dict | None:
    return conn.execute(
        "SELECT s.id, COALESCE(s.title, s.agent_title) AS title, m.name AS machine FROM sessions s "
        "JOIN machines m ON m.id = s.machine_id WHERE s.id = %s", (session_id,)
    ).fetchone()


def _name(row: dict) -> str:
    return notify.first_line(row["title"], 100) or f"Session {row['id']}"


def _notice(title: str, text: str, dedupe_key: str) -> notify.Notice:
    # Not written silent: the kind's level decides, so `normal` also reaches web push.
    return notify.Notice(kind=KIND, title=title, text=text, dedupe_key=dedupe_key, silent=False,
                         facts=(), marker_id=None, source="platform")


def session_action(conn, actor: str, action: str, session_id: int, command_id: str) -> None:
    """A `start` or `resume` command the panel or Telegram asked for; nothing for any other
    actor (a schedule's run)."""
    if actor not in FRONTS:
        return
    row = _session(conn, session_id)
    title = notify.headline(SHIELD, f"{_STATUS[action]} from {FRONTS[actor]}", _name(row))
    notify.write(conn, _notice(title, f"cs-{row['id']} on {row['machine']}.",
                               f"remote:{command_id}"), session_id=session_id)


def account_switch(conn, actor: str, machine_id: int, account: int, command_id: str) -> None:
    if actor not in FRONTS:
        return
    row = conn.execute("SELECT name, accounts FROM machines WHERE id = %s",
                       (machine_id,)).fetchone()
    name = notify.account_name(row["accounts"], account)
    title = notify.headline(SHIELD, f"Account switched from {FRONTS[actor]}", row["name"])
    notify.write(conn, _notice(title, f"To {name}.", f"remote:{command_id}"), session_id=None)


def shell_opened(conn, name: str, viewer: str) -> None:
    """The owner opened the shell of the machine called `name` from the panel; `viewer` is the
    browser socket, so a reload is a new notice and a repeat of the same call is none."""
    title = notify.headline(SHIELD, "Shell opened from the panel", name)
    notify.write(conn, _notice(title, f"On {name}.", f"remote:shell:{viewer}"), session_id=None)
