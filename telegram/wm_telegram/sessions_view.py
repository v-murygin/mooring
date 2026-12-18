"""sessions_view.py - the Sessions list and the Session card.

Every press re-reads core; a card carries its back token. A Stop confirm posts once per ask on a
card message (`ui.once`): asking again may post again, since core's stop is a command the Mac may
never take. Resume posts only for an ended session, so a double tap reads the next generation and
re-renders the card. Resume of a session with no model of its own uses the Mac's default model.
Continue in panel (a hand-started session, idle: asks first) and Continue on the Mac (a live
platform session; in a turn: after the turn, or interrupt through the panel first) post once per
card message. [Schedule] offers the presets, Telegram's only way to create a schedule; a preset
posts `{from_session, recurrence}` once per message.
"""

import posixpath

from . import actions, nav, prompts, rich, schedules_view, topics, ui
from .core import CoreDown, CoreRefused
from .tgapi import esc, topic_gone, unwrap

PAGE_ROWS = 8
OPTION_CHARS = 40
OFFLINE_STATE = "unknown - machine offline"
ASLEEP_STATE = "unknown - machine asleep"
DIALOG_KINDS = frozenset({"permission", "question", "elicitation", "notify"})
TERMINAL_KINDS = frozenset({"startup"})
# The needs-input kind as a list line reads it, and as a card's state line does.
KIND_WORDS = {"permission": "permission", "question": "question", "elicitation": "MCP input",
              "notify": "waiting", "ask": "ask", "startup": "startup", "quota": "usage limit"}
CARD_KIND_WORDS = {**KIND_WORDS, "permission": "permission request",
                   "startup": "waiting at startup"}
NOT_STARTED_NOTE = "The agent did not start - stop this session and start it again."
# a hand-started session reads "read-only" only while no Continue in panel is offered
EXTERNAL_NOTE = "Started outside the platform"
READ_ONLY_NOTE = f"{EXTERNAL_NOTE} - read-only"
ALREADY_SENT = "Already sent"
ALREADY_RESUMED = "Already resumed"
IN_A_TURN = "It is in a turn - continue once it ends"
# `runs_in` of a hand-started session -> where Continue in panel stops it; none reads "your
# terminal".
RUNS_IN_WORDS = {"terminal": "your terminal", "desktop": "Claude Code Desktop",
                 "ide": "your IDE"}
REPORT_CHARS = 300
CWD_CHARS = 1000  # a whole card stays far below Telegram's 4096

# filter -> (screen title, filter button, empty text)
FILTERS = {
    "n": ("Needs input", "Input", "No sessions need input."),
    "r": ("Running", "Running", "No running sessions."),
    "i": ("Idle", "Idle", "No idle sessions."),
    "a": ("Active", "Active", "No active sessions."),
    "e": ("Ended", "Ended", "No ended sessions."),
    "x": ("Archived", "Archived", "No archived sessions."),
}
# `x` is reached from the Ended list's footer, not from the filter row.
_ROW_FILTERS = "nriae"
# The core query of a filter; running and the display-state filters are narrowed here.
_QUERY = {"n": "view=active&state=needs_input", "r": "view=active",
          "i": "view=active&state=idle", "a": "view=active", "e": "view=ended",
          "x": "view=archived"}
# The display states a filter keeps (None = every row core answered).
_KEEP = {"n": {"needs_input"}, "r": {"running", "starting"}, "i": {"idle"}, "a": None, "e": None,
         "x": None}
# The order of `a`: needs input, running/starting, idle, then offline-unknown.
_GROUP = {"needs_input": 0, "running": 1, "starting": 1, "idle": 2}
_MACHINES_PER_ROW = 4
# nav.PRESETS code -> (button, recurrence); the times are the schedule's default zone.
PRESETS = {
    "d": ("Every day 09:00", {"kind": "daily", "time": "09:00"}),
    "w": ("Weekdays 09:00", {"kind": "daily", "time": "09:00", "days": [1, 2, 3, 4, 5]}),
    "m": ("Mondays 09:00", {"kind": "daily", "time": "09:00", "days": [1]}),
    "h": ("Every hour", {"kind": "interval", "every_minutes": 60}),
}
TOPIC_FAILED = "Telegram did not make the topic - try again"
TOPICS_OFF = "Topics are off - turn on topic mode for this bot in BotFather"
SCHEDULE_NOTE = "The same machine, folder, model and first prompt. Times are in the server's time zone."


def _selected(label: str, on: bool) -> str:
    return f"• {label}" if on else label


def _label(row: dict) -> str:
    """`meta.label`, else the owner's title, else the agent's, else the folder's name."""
    meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
    cwd = row.get("cwd") or ""
    return str(meta.get("label") or row.get("title") or row.get("agent_title")
               or posixpath.basename(cwd.rstrip("/"))
               or cwd)


def _name(row: dict) -> str:
    return f"cs-{row['id']} {_label(row)}"


def _kind(row: dict) -> str | None:
    """The open needs-input kind: core's column, else the single open marker's."""
    if row.get("needs_input_kind"):
        return row["needs_input_kind"]
    markers = row.get("markers") or []
    return markers[0].get("kind") if len(markers) == 1 else None


def _read(ctx, path: str) -> dict:
    return ctx.core.call("GET", path)


# --- the list ----------------------------------------------------------------------------------


def _rows_for(ctx, f: str, m: int) -> list[dict]:
    query = _QUERY[f] + (f"&machine_id={m}" if m else "")
    rows = _read(ctx, f"/api/sessions?{query}").get("sessions") or []
    keep = _KEEP[f]
    if keep is not None:
        rows = [r for r in rows if r.get("display_state") in keep]
    if f == "a":  # sorted() is stable: core's order (newest activity first) inside a group
        rows = sorted(rows, key=lambda r: _GROUP.get(r.get("display_state"), 3))
    return rows


def _row_line(row: dict) -> str:
    state = row.get("display_state")
    if state == "ended":
        what, stamp = row.get("end_reason") or "ended", row.get("ended_at")
    elif state == "needs_input":
        what, stamp = KIND_WORDS.get(_kind(row), "needs input"), row.get("last_activity_at")
    elif state in (OFFLINE_STATE, ASLEEP_STATE):
        what, stamp = "state unknown", row.get("last_activity_at")
    else:
        what, stamp = state, row.get("last_activity_at")
    return " · ".join((esc(what), esc(ui.short(row.get("machine_name"), 60)), ui.ago(stamp)))


def _machine_rows(f: str, m: int, machines: list[dict]) -> list[list]:
    """`[• All] [Mac Studio] ...`, only with two or more machines."""
    if len(machines) < 2:
        return []
    cells = [ui.button(_selected("All", m == 0), nav.sessions(f, 0, 0))]
    cells += [ui.button(_selected(ui.short(mach.get("name"), 12), m == mach["id"]),
                        nav.sessions(f, mach["id"], 0)) for mach in machines]
    return [cells[i:i + _MACHINES_PER_ROW] for i in range(0, len(cells), _MACHINES_PER_ROW)]


def render_list(ctx, f: str, m: int, p: int) -> tuple[str, dict]:
    """A Sessions list page, or the core-down / refused screen (Retry = the same page)."""
    retry = nav.sessions(f, m, p)
    try:
        machines = [mach for mach in _read(ctx, "/api/machines").get("machines") or []
                    if mach.get("state", "active") == "active"]
        rows = _rows_for(ctx, f, m)
    except CoreDown:
        return ui.core_down(retry)
    except CoreRefused as err:
        return ui.refused(err.detail, retry)
    title, _, empty = FILTERS[f]
    where = "all machines"
    if m:
        where = next((mach.get("name") for mach in machines if mach["id"] == m), f"machine {m}")
    pages = max(1, -(-len(rows) // PAGE_ROWS))
    p = min(p, pages - 1)
    shown = rows[p * PAGE_ROWS:(p + 1) * PAGE_ROWS]
    head = f"<b>{title}</b> · {esc(ui.short(where, 60))}"
    if shown:
        head += f" · {p * PAGE_ROWS + 1}-{p * PAGE_ROWS + len(shown)} of {len(rows)}"
    lines = [head, ""]
    if not shown:
        lines.append(empty)
    for row in shown:
        lines += [esc(ui.short(_name(row), 60)), _row_line(row)]
    back = nav.back_list(f, m, p)
    keyboard = [[ui.button(_selected(FILTERS[code][1], code == f), nav.sessions(code, m, 0))
                 for code in _ROW_FILTERS]]
    keyboard += _machine_rows(f, m, machines)
    keyboard += [[ui.button(ui.short(_name(row), 32), nav.card(row["id"], back))]
                 for row in shown]
    if pages > 1:
        keyboard.append(ui.pager(lambda page: nav.sessions(f, m, page), p, pages))
    if f == "e":
        keyboard.append([ui.button("Archived", nav.sessions("x", m, 0))])
    keyboard.append([ui.button("Home", nav.home())])
    text = rich.screen("\n".join(lines), rich.line(head), _list_rich(shown, empty))
    return text, ui.keyboard(keyboard)


def _list_rich(shown: list[dict], empty: str) -> str:
    """The rows of a list page as a table: the session, then its state line."""
    if not shown:
        return rich.line(empty)
    return rich.table([(esc(ui.short(_name(row), 60)), _row_line(row)) for row in shown],
                      head=("Session", "State"))


# --- the card ----------------------------------------------------------------------------------


def _state_line(row: dict) -> str:
    state = row.get("display_state")
    if state == OFFLINE_STATE:
        return f"{esc(ui.short(row.get('machine_name'), 60))} is offline - state unknown"
    if state == ASLEEP_STATE:
        return f"{esc(ui.short(row.get('machine_name'), 60))} is asleep - state unknown"
    if state == "ended":
        line = f"Ended - {esc(row.get('end_reason') or 'ended')}"
        if row.get("exit_status") not in (None, 0):
            line += f" (exit {esc(row['exit_status'])})"
        return f"{line} {ui.ago(row.get('ended_at'))}"
    if state == "needs_input":
        return f"Needs input - {esc(CARD_KIND_WORDS.get(_kind(row), 'waiting'))}"
    return {"running": "Running", "starting": "Starting",
            "idle": "Idle - at the prompt"}.get(state, esc(state))


def _worktree_line(row: dict) -> str | None:
    """A worktree the automatic cleanup kept says so, and whether it has changes."""
    tree = row.get("worktree")
    if not isinstance(tree, dict):
        return None
    if tree.get("removed_at"):
        return "Worktree removed"
    if tree.get("kept_at"):
        return "Worktree kept - has changes" if tree.get("has_changes") else "Worktree kept"
    return f"Worktree - {esc(ui.short(tree.get('branch'), 60))}"


def _card_text(row: dict, answer: dict) -> str:
    where = [ui.short(row.get("machine_name"), 60)]
    if row.get("agent") not in (None, actions.CLAUDE):
        where.append(actions.agent_label(row["agent"]))
    if row.get("account") is not None:
        where.append(f"account #{row['account']}")
    where += [row[key] for key in ("model", "effort", "permission_mode") if row.get(key)]
    lines = [
        f"<b>{esc(ui.short(_name(row), 60))}</b>",
        _state_line(row),
        *(["Archived"] if row.get("archived_at") else []),
        " · ".join(esc(part) for part in where),
        f"<code>{esc(ui.short(row.get('cwd'), CWD_CHARS))}</code>",
        (f"Active {ui.ago(row.get('last_activity_at'))} · started "
         f"{ui.ago(row.get('created_at'))} · generation {esc(row.get('generation'))}"),
    ]
    if line := _worktree_line(row):
        lines.append(line)
    if row.get("last_error"):
        lines.append(f"Last error: {esc(str(row['last_error']).replace('_', ' '))}")
    lines += _notes(row, answer)
    if row.get("report"):
        status = f" - {esc(row['report_status'])}" if row.get("report_status") else ""
        lines += ["", f"<b>Last report{status}</b>", esc(ui.short(row["report"], REPORT_CHARS + 3))]
    return "\n".join(lines)


def _notes(row: dict, answer: dict) -> list[str]:
    """The card's notes: an agent that runs shell commands without asking, read-only, a handoff
    waiting or done, the agent did not start, or why no answer buttons."""
    notes = []
    mac = esc(ui.short(row.get("machine_name"), 60))
    label = actions.agent_label(row.get("agent") or actions.CLAUDE)
    if warning := ui.gates_warning(label, row.get("capabilities")):
        notes.append(esc(warning))
    if row.get("origin") == "external":
        offered = row.get("state") == "ended" or _can_continue_in_panel(row)
        notes.append(EXTERNAL_NOTE if offered else READ_ONLY_NOTE)
    if row.get("handoff_pending") and row.get("state") != "ended":
        notes.append(f"Continues on {mac} once this turn ends")
    if row.get("state") == "ended" and row.get("end_reason") == "handed_off":
        notes.append(f"Continued on {mac}: <code>mooring continue {esc(row['id'])}</code>")
    if row.get("state") == "needs_input" and row.get("origin") != "external":
        kind = _kind(row)
        if kind in TERMINAL_KINDS:
            notes.append(NOT_STARTED_NOTE)
        elif kind in DIALOG_KINDS and not ((answer.get("buttons") or answer.get("questions"))
                                           and _open_marker(row)):
            notes.append(esc(answer.get("reason") or "Answer in the panel"))
    return notes


def _card_rich(row: dict, answer: dict) -> str:
    """The card in rich HTML: the name, a table of fields, the report and the rest in
    details."""
    state = _state_line(row) + (" · archived" if row.get("archived_at") else "")
    fields = [("State", state), ("Machine", esc(ui.short(row.get("machine_name"), 60)))]
    if row.get("agent") not in (None, actions.CLAUDE):
        fields.append(("Agent", esc(actions.agent_label(row["agent"]))))
    if row.get("account") is not None:
        fields.append(("Account", f"#{esc(row['account'])}"))
    setup = [row[key] for key in ("model", "effort", "permission_mode") if row.get(key)]
    if setup:
        fields.append(("Model", " · ".join(esc(part) for part in setup)))
    fields += [("Folder", f"<code>{esc(ui.short(row.get('cwd'), CWD_CHARS))}</code>"),
               ("Active", ui.ago(row.get('last_activity_at')))]
    if line := _worktree_line(row):
        fields.append(("Worktree", line))
    if row.get("last_error"):
        fields.append(("Last error", esc(str(row["last_error"]).replace("_", " "))))
    blocks = [rich.title(esc(ui.short(_name(row), 60))), rich.table(fields)]
    blocks += [rich.line(note) for note in _notes(row, answer)]
    if row.get("report"):
        status = f" - {esc(row['report_status'])}" if row.get("report_status") else ""
        blocks.append(rich.details(f"<b>Last report{status}</b>",
                                   rich.lines(esc(ui.short(row["report"], REPORT_CHARS + 3))),
                                   open=True))
    blocks.append(rich.details("More", rich.table([
        ("Started", ui.ago(row.get('created_at'))),
        ("Generation", esc(row.get("generation")))])))
    return "".join(blocks)


def _open_marker(row: dict) -> int | None:
    """The id of the single open marker; None unless exactly one is open."""
    markers = row.get("markers") or []
    return markers[0].get("id") if len(markers) == 1 else None


def _can_continue_in_panel(row: dict) -> bool:
    """A hand-started session is taken over only between turns, with no dialog open."""
    return (row.get("origin") == "external" and row.get("state") == "idle"
            and not row.get("markers"))


def _can_continue_on_mac(row: dict) -> bool:
    """A live platform session whose agent reopens a conversation on the Mac, with no handoff
    waiting yet and no stop sent."""
    return (row.get("origin") == "platform"
            and row.get("state") in ("running", "idle", "needs_input")
            and (row.get("capabilities") or {}).get("continue_on_mac") is True
            and not row.get("handoff_pending") and not row.get("stopping"))


def _row_one(row: dict, answer: dict, b: str) -> list[list]:
    s = row["id"]
    stop = ui.button("Stop", nav.stop(s, b))
    if row.get("state") == "ended":
        keep = (ui.button("Unarchive", nav.unarchive(s, b)) if row.get("archived_at")
                else ui.button("Archive", nav.archive(s, b)))
        if row.get("origin") == "external":
            return [[ui.button("Continue in panel", nav.resume_now(s, b)),
                     ui.button("with message", nav.resume_prompt(s)), keep]]
        return [[ui.button("Resume", nav.resume_now(s, b)),
                 ui.button("Resume with message", nav.resume_prompt(s)), keep]]
    if row.get("origin") == "external":
        if _can_continue_in_panel(row):
            return [[ui.button("Continue in panel", nav.continue_in_panel(s, b))]]
        return []
    if row.get("state") == "needs_input":
        kind = _kind(row)
        if kind in ("ask", "quota"):
            return [[ui.button("Reply", nav.type_prompt(s)), stop]]
        if kind in TERMINAL_KINDS:
            return [[stop]]
        marker = _open_marker(row)
        if marker is None:
            return []
        questions = answer.get("questions") or []
        if len(questions) == 1 and not questions[0]["multi"]:
            # one single-select question: each option answers in one tap
            return [*[[ui.button(ui.short(option, OPTION_CHARS), f"ans:{s}:{marker}:{i}")]
                      for i, option in enumerate(questions[0]["options"])],
                    [ui.button("Other...", f"aq:{s}:{marker}:go")]]
        if questions:
            return [[ui.button("Answer", f"aq:{s}:{marker}:go", style="primary")]]
        offered = answer.get("buttons") or []
        tool = row["markers"][0].get("tool_name")
        rows = [[ui.button(ui.decision_label(button["decision"], tool, row.get("agent")),
                           f"ans:{s}:{marker}:{button['decision']}")]
                for button in offered]
        if any(button["decision"] == "deny" for button in offered):  # deny, then say why
            rows.append([ui.button("Other...", f"ans:{s}:{marker}:other")])
        return rows
    return [[ui.button("Type", nav.type_prompt(s)), stop]]


def _card_markup(ctx, row: dict, answer: dict, b: str) -> dict:
    s = row["id"]
    two = [ui.url_button("Open in panel", ui.session_url(ctx, s)),
           ui.button("Refresh", nav.card(s, b))]
    if row.get("origin") == "platform":
        two.append(ui.button("Schedule", nav.schedule_presets(s, b)))
    if ctx.topics and not row.get("archived_at"):
        two.append(ui.button("Topic", nav.topic(s)))
    move = ([[ui.button("Continue on the Mac", nav.continue_on_mac(s, b))]]
            if _can_continue_on_mac(row) else [])
    return ui.keyboard(_row_one(row, answer, b) + move + [
        two,
        [ui.button("Back", nav.back_target(b)), ui.button("Machine", nav.machine(row["machine_id"])),
         ui.button("Home", nav.home())],
    ])


def _missing(s: int, b: str) -> tuple[str, dict]:
    return f"cs-{s} not found", ui.keyboard([[ui.button("Back", nav.back_target(b)),
                                              ui.button("Home", nav.home())]])


def _detail(ctx, s: int) -> dict | None:
    """`GET /api/sessions/<s>`; None on a 404. Raises CoreDown / CoreRefused otherwise."""
    try:
        return _read(ctx, f"/api/sessions/{s}")
    except CoreRefused as err:
        if err.status == 404:
            return None
        raise


def card_screen(body: dict) -> str:
    """The card's text, plain and rich, of a `GET /api/sessions/<s>` body."""
    answer = body.get("answer") or {}
    return rich.screen(_card_text(body["session"], answer), _card_rich(body["session"], answer))


def _card_of(ctx, body: dict, b: str) -> tuple[str, dict]:
    answer = body.get("answer") or {}
    return card_screen(body), _card_markup(ctx, body["session"], answer, b)


def render_card(ctx, s: int, b: str) -> tuple[str, dict]:
    """A Session card, "not found", or the core-down / refused screen (Retry = Refresh)."""
    retry = nav.card(s, b)
    try:
        body = _detail(ctx, s)
    except CoreDown:
        return ui.core_down(retry)
    except CoreRefused as err:
        return ui.refused(err.detail, retry)
    return _missing(s, b) if body is None else _card_of(ctx, body, b)


# --- entry points ------------------------------------------------------------------------------


def open(ctx, f: str) -> None:
    """`/inbox` (`f` = "n") and `/sessions` (`f` = "a"): a fresh Sessions list."""
    ui.open_screen(ctx, *render_list(ctx, f, 0, 0))


def open_card(ctx, s: int) -> None:
    """`/start s<id>`: a fresh card of that session, Back = Home."""
    ui.open_screen(ctx, *render_card(ctx, s, nav.back_home()))


def _send_card(ctx, callback: dict, s: int) -> None:
    """`sc:<s>`: the card as a reply under the pressed notice; the notice is left as it is,
    so a failure is a toast, never an edit of the notice."""
    try:
        body = _detail(ctx, s)
    except CoreDown:
        ctx.tg.answer_callback(callback["id"], ui.CORE_DOWN)
        return
    except CoreRefused as err:
        ctx.tg.answer_callback(callback["id"], ui.short(err.detail, ui.TOAST_CHARS))
        return
    if body is None:
        ctx.tg.answer_callback(callback["id"], f"cs-{s} not found")
        return
    try:
        ui.reply_card(ctx, callback["message"]["message_id"], *_card_of(ctx, body, nav.back_home()))
    finally:
        ctx.tg.answer_callback(callback["id"])


def _guarded(ctx, callback: dict, action: str, row: dict) -> bool:
    """The double-tap guard of one action on one generation of a session, on this message."""
    return ui.once(f"{action}.{row['id']}.{row.get('generation')}", ctx.chat_id,
                   callback["message"]["message_id"])


def _release(ctx, callback: dict, action: str, row: dict) -> None:
    """Undo the guard after a post core refused or never received, so the owner can press
    again once the session allows it."""
    ui.release(f"{action}.{row['id']}.{row.get('generation')}", ctx.chat_id,
               callback["message"]["message_id"])


def _act(ctx, callback: dict, route, action: str) -> None:
    """`sx`, `sxc` and `rn`: read the session, then ask (the stop confirm), post once, or
    re-render."""
    s, b = route.args["s"], route.args["b"]
    try:
        body = _detail(ctx, s)
    except CoreDown:
        if action == "stop" and route.args.get("confirm"):
            # keep the confirm on the screen: nothing was sent
            ctx.tg.answer_callback(callback["id"], f"{ui.CORE_DOWN} - not stopped")
            return
        ui.show(ctx, callback, *ui.core_down(nav.card(s, b)))
        return
    except CoreRefused as err:
        ui.show(ctx, callback, *ui.refused(err.detail, nav.card(s, b)))
        return
    if body is None:
        ui.show(ctx, callback, *_missing(s, b))
        return
    row = body["session"]
    if action == "stop" and not route.args["confirm"]:
        if row.get("state") == "ended" or row.get("origin") == "external":
            ui.show(ctx, callback, *_card_of(ctx, body, b))  # nothing to stop any more
            return
        # A fresh ask: its Stop is a first press even when an earlier one was sent from this
        # card (a double tap of ONE Stop never passes through here).
        _release(ctx, callback, action, row)
        text = (f"<b>Stop {esc(ui.short(_name(row), 60))}?</b>\n"
                f"The Claude process on {esc(ui.short(row.get('machine_name'), 60))} ends. "
                "Resume brings the conversation back.")
        ui.show(ctx, callback, text, ui.keyboard([[
            ui.button("Stop", nav.stop(s, b, confirm=True), style="danger"),
            ui.button("Cancel", nav.card(s, b))]]))
        return
    if action == "resume" and row.get("state") != "ended":
        # a double tap (core started the next generation) or a stale card: nothing to resume
        ui.show(ctx, callback, *_card_of(ctx, body, b), toast=ALREADY_RESUMED)
        return
    if not _guarded(ctx, callback, action, row):
        ctx.tg.answer_callback(callback["id"], ALREADY_SENT)
        return
    ok, toast = (actions.stop(ctx, s) if action == "stop"
                 else actions.resume_session(ctx, row))
    if not ok:
        # core did nothing (refused, or never reached): a later press may try again
        _release(ctx, callback, action, row)
        if action == "stop" and toast.startswith(ui.CORE_DOWN):
            ctx.tg.answer_callback(callback["id"], toast)  # keep the confirm
            return
    text, markup = render_card(ctx, s, b)
    ui.show(ctx, callback, text, markup, toast=toast)


def _read_press(ctx, callback: dict, s: int, b: str, keep: str | None = None) -> dict | None:
    """The session's detail for a press of a handoff button; None once the press is answered:
    the core-down or refused screen, "not found", or, with `keep`, a toast that leaves the
    screen as it is (nothing was sent)."""
    try:
        body = _detail(ctx, s)
    except CoreDown:
        if keep is not None:
            ctx.tg.answer_callback(callback["id"], f"{ui.CORE_DOWN} - {keep}")
        else:
            ui.show(ctx, callback, *ui.core_down(nav.card(s, b)))
        return None
    except CoreRefused as err:
        ui.show(ctx, callback, *ui.refused(err.detail, nav.card(s, b)))
        return None
    if body is None:
        ui.show(ctx, callback, *_missing(s, b))
        return None
    return body


def _continue_in_panel(ctx, callback: dict, route) -> None:
    """`cp` asks, `cpc` resumes a hand-started session that is idle: the agent stops its
    process first. A stale card (the session is in a turn, ended, or already ours) posts
    nothing and re-renders."""
    s, b = route.args["s"], route.args["b"]
    confirm = route.prefix == "cpc"
    body = _read_press(ctx, callback, s, b, keep="not continued" if confirm else None)
    if body is None:
        return
    row = body["session"]
    if row.get("origin") != "external":
        ui.show(ctx, callback, *_card_of(ctx, body, b), toast=ALREADY_RESUMED)
        return
    if not _can_continue_in_panel(row):
        toast = None
        if row.get("markers") and row.get("state") in ("idle", "needs_input"):
            toast = ui.short(f"A dialog is open in the terminal on "
                             f"{ui.short(row.get('machine_name'), 60)} - answer it first",
                             ui.TOAST_CHARS)
        elif row.get("state") != "ended":
            toast = IN_A_TURN
        ui.show(ctx, callback, *_card_of(ctx, body, b), toast=toast)
        return
    if not confirm:
        where = RUNS_IN_WORDS.get(row.get("runs_in"), "your terminal")
        mac = esc(ui.short(row.get("machine_name"), 60))
        text = (f"<b>Continue {esc(ui.short(_name(row), 60))} in the panel?</b>\n"
                f"Stops it in {where} on {mac}, then the conversation goes on here.")
        ui.show(ctx, callback, text, ui.keyboard([[
            ui.button("Continue in panel", nav.continue_in_panel(s, b, confirm=True),
                      style="primary"),
            ui.button("Cancel", nav.card(s, b))]]))
        return
    if not _guarded(ctx, callback, "resume", row):
        ctx.tg.answer_callback(callback["id"], ALREADY_SENT)
        return
    ok, toast = actions.resume_session(ctx, row)
    if not ok:
        _release(ctx, callback, "resume", row)
    ui.show(ctx, callback, *render_card(ctx, s, b), toast=toast)


def _interrupt_failed(result: str, row: dict) -> str:
    if result == "offline":
        return f"{ui.short(row.get('machine_name'), 60)} is offline - not interrupted"
    if result == "core_unreachable":
        return f"{ui.CORE_DOWN} - not interrupted"
    return f"cs-{row['id']} could not be interrupted - not continued"


def _continue_on_mac(ctx, callback: dict, route) -> None:
    """`mc`, `mca` and `mci`: Continue on the Mac. In a turn `mc` asks which way; `mca` hands
    off at once (core waits for the turn to end) and `mci` interrupts the turn first, through
    the panel, then hands off. Core refuses what no longer fits (ended, hand-started, still
    starting, already waiting), and its words are the toast."""
    s, b = route.args["s"], route.args["b"]
    acting = route.prefix != "mc"
    body = _read_press(ctx, callback, s, b, keep="not continued" if acting else None)
    if body is None:
        return
    row = body["session"]
    in_turn = row.get("state") in ("running", "needs_input")
    if route.prefix == "mc" and in_turn and not row.get("handoff_pending"):
        _release(ctx, callback, "handoff", row)  # a fresh ask: its press is a first one
        text = (f"<b>Continue {esc(ui.short(_name(row), 60))} on the Mac?</b>\n"
                f"A turn is running on {esc(ui.short(row.get('machine_name'), 60))}. It can end "
                "first, or be interrupted now.")
        ui.show(ctx, callback, text, ui.keyboard([
            [ui.button("After this turn", nav.continue_on_mac_after(s, b)),
             ui.button("Interrupt now", nav.continue_on_mac_now(s, b), style="danger")],
            [ui.button("Cancel", nav.card(s, b))]]))
        return
    if not _guarded(ctx, callback, "handoff", row):
        ctx.tg.answer_callback(callback["id"], ALREADY_SENT)
        return
    if route.prefix == "mci" and in_turn:
        result = ctx.panel.interrupt(s) if ctx.panel is not None else "unreachable"
        if result != "sent":  # nothing happened: the choice stays, and may be pressed again
            _release(ctx, callback, "handoff", row)
            ctx.tg.answer_callback(callback["id"],
                                   ui.short(_interrupt_failed(result, row), ui.TOAST_CHARS))
            return
    ok, toast = actions.handoff(ctx, row)
    if not ok:
        _release(ctx, callback, "handoff", row)
    ui.show(ctx, callback, *render_card(ctx, s, b), toast=toast)


def _archive(ctx, callback: dict, route) -> None:
    """`sa` / `su`: archive an ended session, or bring it back; post once per card message,
    then re-render from core. The opposite action's guard is released, so the card can be
    archived again after an Unarchive."""
    s, b = route.args["s"], route.args["b"]
    undo = route.prefix == "su"
    action, opposite = ("unarchive", "archive") if undo else ("archive", "unarchive")
    try:
        body = _detail(ctx, s)
    except CoreDown:
        ui.show(ctx, callback, *ui.core_down(nav.card(s, b)))
        return
    except CoreRefused as err:
        ui.show(ctx, callback, *ui.refused(err.detail, nav.card(s, b)))
        return
    if body is None:
        ui.show(ctx, callback, *_missing(s, b))
        return
    row = body["session"]
    if not _guarded(ctx, callback, action, row):
        ctx.tg.answer_callback(callback["id"], ALREADY_SENT)
        return
    ok, toast = actions.archive(ctx, s, undo=undo)
    if ok:
        _release(ctx, callback, opposite, row)
    else:
        _release(ctx, callback, action, row)
    ui.show(ctx, callback, *render_card(ctx, s, b), toast=toast)


def _prompt(ctx, callback: dict, purpose: str, s: int) -> None:
    """`tp` / `rp`: a force-reply prompt as a reply to the card."""
    try:
        prompts.send(ctx, purpose, s, reply_to=callback["message"]["message_id"])
    finally:
        ctx.tg.answer_callback(callback["id"])


def _presets(ctx, callback: dict, s: int, b: str) -> None:
    """`ts`: the card becomes the preset screen; nothing is read or posted yet. A fresh ask
    releases the preset guard, so a refused preset can be tried again."""
    ui.release(f"tsp.{s}", ctx.chat_id, callback["message"]["message_id"])
    cells = [ui.button(label, nav.schedule_preset(s, code)) for code, (label, _) in PRESETS.items()]
    custom = f"{ctx.panel_url.rstrip('/')}/schedules/new?from={s}"
    ui.show(ctx, callback, f"<b>Repeat cs-{s} on a schedule</b>\n{SCHEDULE_NOTE}", ui.keyboard([
        cells[:2], cells[2:], [ui.url_button("Custom in the panel", custom)],
        [ui.button("Cancel", nav.card(s, b))]]))


def _preset(ctx, callback: dict, s: int, k: str) -> None:
    """`tsp`: POST `{from_session, recurrence}` once per message. Created: the screen says so
    and opens the schedule; refused or unreachable: a toast (core's detail as is) and the
    presets stay, so another one or the panel can be tried."""
    key = f"tsp.{s}"
    message_id = callback["message"]["message_id"]
    if not ui.once(key, ctx.chat_id, message_id):
        ctx.tg.answer_callback(callback["id"], ALREADY_SENT)
        return
    try:
        answer = ctx.core.call("POST", schedules_view.PATH,
                               {"from_session": s, "recurrence": PRESETS[k][1]})
    except (CoreDown, CoreRefused) as err:
        ui.release(key, ctx.chat_id, message_id)
        ctx.tg.answer_callback(callback["id"], f"{ui.CORE_DOWN} - not scheduled"
                               if isinstance(err, CoreDown)
                               else ui.short(err.detail, ui.TOAST_CHARS))
        return
    view = answer["schedule"]
    text = (f"Scheduled <b>{esc(ui.short(view.get('name'), 60))}</b> - next "
            f"{schedules_view.next_words(view)}")
    ui.show(ctx, callback, text, ui.keyboard([
        [ui.button("Open schedule", nav.schedule(view["id"], 0))]]))


def _open_topic(ctx, s: int) -> int:
    """The session's topic, made when it has none, and proven alive by a probe message; a topic
    the owner deleted by hand is made again. Raises what core and Telegram raise."""
    raw = unwrap(ctx.tg)  # the press may come from another topic
    known = ctx.core.topic(ctx.chat_id, s)
    topic_id = topics.ensure(ctx.core, raw, ctx.chat_id, s, known)
    probe = f"cs-{s} - opened from its card"
    try:
        raw.send_message(ctx.chat_id, probe, message_thread_id=topic_id)
    except ui._TG_ERRORS as err:
        if not topic_gone(err):
            raise
        topic_id = topics.recreate(ctx.core, raw, ctx.chat_id, s, topic_id, known["name"])
        raw.send_message(ctx.chat_id, probe, message_thread_id=topic_id)
    return topic_id


def _topic(ctx, callback: dict, s: int) -> None:
    """`tt`: open the session's topic and reply under the card with a link to it. A press from
    an older card after topic mode went off makes no topic call."""
    if not ctx.topics:
        ctx.tg.answer_callback(callback["id"], TOPICS_OFF)
        return
    try:
        topic_id = _open_topic(ctx, s)
    except CoreDown:
        ctx.tg.answer_callback(callback["id"], ui.CORE_DOWN)
        return
    except CoreRefused as err:
        ctx.tg.answer_callback(callback["id"], ui.short(err.detail, ui.TOAST_CHARS))
        return
    except ui._TG_ERRORS as err:
        ui._failed("createForumTopic", err)
        ctx.tg.answer_callback(callback["id"], TOPIC_FAILED)
        return
    ctx.tg.answer_callback(callback["id"])
    link = topics.url(ctx.bot_username, topic_id)
    if link is None:
        text, markup = f"cs-{s} topic is open in the topic list", None
    else:
        text, markup = f"cs-{s} topic", ui.keyboard([[ui.url_button("Open topic", link)]])
    try:
        ui.reply_card(ctx, callback["message"]["message_id"], text, markup)
    except ui._TG_ERRORS as err:
        ui._failed("sendMessage", err)


def handle(ctx, callback: dict, route) -> None:
    args = route.args
    if route.prefix == "sl":
        ui.show(ctx, callback, *render_list(ctx, args["f"], args["m"], args["p"]))
    elif route.prefix == "s":
        ui.show(ctx, callback, *render_card(ctx, args["s"], args["b"]))
    elif route.prefix == "sc":
        _send_card(ctx, callback, args["s"])
    elif route.prefix in ("sx", "sxc"):
        _act(ctx, callback, route, "stop")
    elif route.prefix == "rn":
        _act(ctx, callback, route, "resume")
    elif route.prefix in ("cp", "cpc"):
        _continue_in_panel(ctx, callback, route)
    elif route.prefix in ("mc", "mca", "mci"):
        _continue_on_mac(ctx, callback, route)
    elif route.prefix in ("sa", "su"):
        _archive(ctx, callback, route)
    elif route.prefix == "tp":
        _prompt(ctx, callback, "type", args["s"])
    elif route.prefix == "rp":
        _prompt(ctx, callback, "resume", args["s"])
    elif route.prefix == "ts":
        _presets(ctx, callback, args["s"], args["b"])
    elif route.prefix == "tsp":
        _preset(ctx, callback, args["s"], args["k"])
    elif route.prefix == "tt":
        _topic(ctx, callback, args["s"])
    else:
        ctx.tg.answer_callback(callback["id"], "Unknown button")
