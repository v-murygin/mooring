"""home.py - the Home screen: counts and shortcuts (`/home`, `/start`, `h`).

Counts are by `display_state`: a session on an offline machine counts under its machine as
"state unknown" and only in "All sessions". The 4x2 grid never moves: a zero count still
shows "(0)", so the thumb learns positions, not labels. A fifth row under it opens the
Schedules list; its count is the enabled schedules. That read is optional: when it fails,
the row stays in place without a count and Home still shows.
"""

from . import nav, ui
from .core import CoreDown, CoreRefused
from .tgapi import esc

TITLE = "<b>workflow-murygin</b>"
NO_MACHINES = "No machines paired - add one in the panel"


def _counts(rows) -> tuple[int, int, int]:
    """(needs input, running + starting, idle) by display_state."""
    states = [row.get("display_state") for row in rows]
    return (states.count("needs_input"), states.count("running") + states.count("starting"),
            states.count("idle"))


def _need(n: int) -> str:
    return f"{n} {'needs' if n == 1 else 'need'} input"


def _count_line(rows) -> str:
    needs, running, idle = _counts(rows)
    return f"{_need(needs)} · {running} running · {idle} idle"


def _machine_lines(machine: dict, rows) -> list[str]:
    head = f"<b>{esc(ui.short(machine.get('name'), 60))}</b> · "
    head += "online" if machine.get("online") else f"offline {ui.age(machine.get('last_seen_at'))}"
    active = (machine.get("accounts") or {}).get("active")
    if active is not None:
        head += f" · #{active}"
    if not rows:
        return [head, "No sessions"]
    if not machine.get("online"):
        return [head, f"{len(rows)} session{'' if len(rows) == 1 else 's'}, state unknown"]
    return [head, _count_line(rows)]


def _screen(sessions: list[dict], machines: list[dict],
            schedules: list[dict] | None) -> tuple[str, dict]:
    paired = [m for m in machines if m.get("state", "active") == "active"]
    needs, running, _ = _counts(sessions)
    lines = [TITLE, _count_line(sessions), ""]
    if not paired:
        lines.append(NO_MACHINES)
    for machine in paired:
        lines += _machine_lines(machine, [s for s in sessions
                                          if s.get("machine_id") == machine["id"]])
    markup = ui.keyboard([
        [ui.button(f"Needs input ({needs})", nav.sessions("n", 0, 0)),
         ui.button(f"Running ({running})", nav.sessions("r", 0, 0))],
        [ui.button(f"All sessions ({len(sessions)})", nav.sessions("a", 0, 0)),
         ui.button("History", nav.history(0, 0))],
        [ui.button("New session", nav.new_prompt()), ui.button("Machines", nav.machines())],
        [ui.button("Settings", nav.settings()), ui.button("Refresh", nav.home())],
        [ui.button("Schedules" if schedules is None
                   else f"Schedules ({sum(1 for t in schedules if t.get('enabled'))})",
                   nav.schedules(0))],
    ])
    return "\n".join(lines), markup


def render(ctx) -> tuple[str, dict]:
    """Home from core's answers, or the core-down / refused screen."""
    try:
        sessions = ctx.core.call("GET", "/api/sessions?view=active").get("sessions") or []
        machines = ctx.core.call("GET", "/api/machines").get("machines") or []
    except CoreDown:
        return ui.core_down(nav.home())
    except CoreRefused as err:
        return ui.refused(err.detail, nav.home())
    try:
        schedules = ctx.core.call("GET", "/api/schedules").get("schedules") or []
    except (CoreDown, CoreRefused):
        schedules = None  # the count is decoration: Home itself must still show
    return _screen(sessions, machines, schedules)


def open(ctx) -> None:
    """`/home` and `/start`: a fresh Home screen."""
    ui.open_screen(ctx, *render(ctx))


def handle(ctx, callback: dict, route) -> None:
    """`h`: render or refresh Home in place."""
    ui.show(ctx, callback, *render(ctx))
