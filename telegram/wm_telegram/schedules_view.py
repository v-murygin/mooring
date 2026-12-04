"""schedules_view.py - the Schedules list and the Schedule card (`/schedules`).

Every press re-reads core. Pause and Resume send only `{"enabled": ...}` (idempotent, no
double-tap guard); Run now and Delete ask first and post once per card message. Edit time (a
rule with a time of day) sends a force-reply prompt; `prompts` patches the rule's `time`. Telegram creates
a schedule only from a session card's presets (`sessions_view`). Times are `<tg-time>` tags the
client shows in the reader's zone; an old client shows the schedule's own wall clock.
"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from . import nav, prompts, ui
from .core import CoreDown, CoreRefused
from .tgapi import esc

PATH = "/api/schedules"
PAGE_ROWS = 8
RUNS_SHOWN = 5
PROMPT_CHARS = 200
NAME_TEXT = 60
NAME_BUTTON = 32
EMPTY = "No schedules yet. Add one from a session card ([Schedule]) or in the panel."
OVERLAP_WORDS = {"skip": "skip a run while the last one is still going",
                 "wait": "wait for the last run to finish its turn",
                 "parallel": "run alongside the last run"}
# A waiting run's reason is a code; every other reason is core's own words.
WAITING_WORDS = {"offline": "{machine} offline", "overlap": "the last run is still going"}
ALREADY_SENT = "Already sent"


# --- times -------------------------------------------------------------------------------------


def _at(iso) -> datetime | None:
    if not iso:
        return None
    try:
        then = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    return then if then.tzinfo is not None else then.replace(tzinfo=UTC)


def wall(iso, tz: str, date: bool = True) -> str:
    """`Mon Nov 23 09:00` (or `Mon 09:00`) on the zone's wall clock; "-" when unknown."""
    then = _at(iso)
    if then is None:
        return "-"
    local = then.astimezone(ZoneInfo(tz))
    return (f"{local:%a %b} {local.day} {local:%H:%M}" if date
            else f"{local:%a} {local:%H:%M}")


def until(iso, now: float | None = None) -> str:
    """How long until `iso`: "in 45s", "in 4m", "in 3h", "in 2d"; "now" when it is due."""
    then = _at(iso)
    if then is None:
        return "-"
    seconds = int(then.timestamp() - (datetime.now(UTC).timestamp() if now is None else now))
    if seconds < 5:
        return "now"
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return f"in {seconds // size}{unit}"
    return f"in {seconds}s"


def _stamp(iso, fmt: str, text: str) -> str:
    """`text` as a `<tg-time>` of `iso` in `fmt`; "-" when unknown."""
    then = _at(iso)
    return "-" if then is None else ui.tg_time(then.timestamp(), fmt, text)


def _waiting(view: dict) -> bool:
    return ((view.get("last_run") or {}).get("status")) == "waiting"


def _done_once(view: dict) -> bool:
    """A disabled `once` whose time has passed: core disables it once it reached its due (its
    run may still wait for the Mac), and Resume would only answer "That time has passed"."""
    rule = view.get("recurrence") or {}
    if view.get("enabled") or rule.get("kind") != "once":
        return False
    try:
        due = datetime.fromisoformat(f"{rule['date']}T{rule['time']}").replace(
            tzinfo=ZoneInfo(view["tz"]))
    except (KeyError, TypeError, ValueError):
        return False
    return due <= datetime.now(UTC)


def next_words(view: dict) -> str:
    """`Mon Nov 23 09:00 (in 14h)` for the next run as two `<tg-time>` tags, date and time and
    relative, or "-" when core has none."""
    at = view.get("next_run_at")
    if not at:
        return "-"
    return f"{_stamp(at, 'dt', wall(at, view['tz']))} ({_stamp(at, 'r', until(at))})"


def _state(view: dict) -> str:
    """The list line's tail: "next in 14h", "paused" or "finished"."""
    if view.get("enabled"):
        at = view.get("next_run_at")
        return f"next {_stamp(at, 'r', until(at))}"
    if _done_once(view):
        return "waiting" if _waiting(view) else "finished"
    return "paused"


# --- the list ----------------------------------------------------------------------------------


def _failed(err, retry: str) -> tuple[str, dict]:
    if isinstance(err, CoreDown):
        return ui.core_down(retry)
    return ui.refused(err.detail, retry)


def _line(view: dict) -> str:
    return " - ".join((f"<b>{esc(ui.short(view.get('name'), NAME_TEXT))}</b>",
                       esc(view.get("describe") or ""), _state(view)))


def render_list(ctx, p: int) -> tuple[str, dict]:
    """A Schedules page, or the core-down / refused screen (Retry = the same page)."""
    try:
        rows = ctx.core.call("GET", PATH).get("schedules") or []
    except (CoreDown, CoreRefused) as err:
        return _failed(err, nav.schedules(p))
    pages = max(1, -(-len(rows) // PAGE_ROWS))
    p = min(p, pages - 1)
    shown = rows[p * PAGE_ROWS:(p + 1) * PAGE_ROWS]
    head = "<b>Schedules</b>"
    if shown:
        head += f" · {p * PAGE_ROWS + 1}-{p * PAGE_ROWS + len(shown)} of {len(rows)}"
    lines = [head, ""] + ([_line(view) for view in shown] or [EMPTY])
    keyboard = [[ui.button(ui.short(view.get("name"), NAME_BUTTON), nav.schedule(view["id"], p))]
                for view in shown]
    if pages > 1:
        keyboard.append(ui.pager(nav.schedules, p, pages))
    keyboard.append([ui.button("Home", nav.home())])
    return "\n".join(lines), ui.keyboard(keyboard)


# --- the card ----------------------------------------------------------------------------------


def _catch_up(minutes) -> str:
    if not minutes:
        return "a missed run is skipped"
    hours, rest = divmod(int(minutes), 60)
    span = f"{hours} h" if not rest else f"{minutes} min"
    return f"runs when the Mac is back within {span}"


def _run_line(run: dict, view: dict) -> str:
    """`Mon 09:00 - started cs-42 (running)`, `Sun 09:00 - missed, Mac Studio stayed offline`."""
    parts = [run.get("status") or "-"]
    if run.get("manual"):
        parts[0] = f"run now, {parts[0]}"
    if run.get("session_id"):
        parts[0] += f" cs-{run['session_id']}"
    reason = run.get("reason")
    if reason:
        if run.get("status") == "waiting":
            reason = _reason_words(reason, view)
        parts.append(reason)
    line = ", ".join(parts)
    if run.get("display_state"):
        line += f" ({run['display_state']})"
    due = run.get("due_at")
    return f"{_stamp(due, 'dt', wall(due, view['tz'], date=False))} - {esc(line)}"


def _reason_words(reason, view: dict) -> str:
    """A waiting run's reason code in words; any other reason is core's own text."""
    if reason in WAITING_WORDS:
        return WAITING_WORDS[reason].format(machine=view.get("machine_name"))
    return reason


def _when(view: dict) -> str:
    if view.get("enabled"):
        return f"Next: {next_words(view)}"
    if _done_once(view):
        if _waiting(view):
            return f"Waiting - {esc(_reason_words(view['last_run'].get('reason'), view))}"
        return "Finished"
    return "Paused"


def _card_text(view: dict, runs: list[dict]) -> str:
    where = [ui.short(view.get("machine_name"), NAME_TEXT)]
    where += [view[key] for key in ("model", "effort", "permission_mode") if view.get(key)]
    if view.get("worktree"):
        where.append("new worktree")
    overlap = OVERLAP_WORDS.get(view.get("overlap"), view.get("overlap") or "-")
    lines = [
        f"<b>{esc(ui.short(view.get('name'), NAME_TEXT))}</b>",
        esc(view.get("describe") or ""),
        " · ".join(esc(part) for part in where),
        f"<code>{esc(ui.short(view.get('cwd'), 1000))}</code>",
        f"Prompt: {esc(ui.short(view.get('prompt'), PROMPT_CHARS + 3))}",
        f"If it cannot run: {esc(overlap)}; {_catch_up(view.get('catch_up_minutes'))}",
        _when(view),
        "",
        "<b>Last runs</b>",
    ]
    lines += [_run_line(run, view) for run in runs[:RUNS_SHOWN]] or ["No runs yet"]
    return "\n".join(lines)


def schedule_url(ctx, t: int) -> str:
    return f"{ctx.panel_url.rstrip('/')}/schedules/{t}"


def _card_markup(ctx, view: dict, p: int) -> dict:
    t = view["id"]
    first = []
    if _done_once(view):
        if _waiting(view):  # core cancels the waiting run on `enabled: false`
            first.append(ui.button("Pause", nav.schedule_enable(t, p, False)))
    else:
        first.append(ui.button("Pause", nav.schedule_enable(t, p, False)) if view.get("enabled")
                     else ui.button("Resume", nav.schedule_enable(t, p, True)))
    first += [ui.button("Run now", nav.schedule_run(t, p)),
              ui.button("Delete", nav.schedule_delete(t, p))]
    second = [ui.url_button("Open in panel", schedule_url(ctx, t)),
              ui.button("Refresh", nav.schedule(t, p))]
    if "time" in (view.get("recurrence") or {}):
        second.insert(0, ui.button("Edit time", nav.schedule_time(t, p)))
    return ui.keyboard([
        first,
        second,
        [ui.button("Back", nav.schedules(p)), ui.button("Home", nav.home())],
    ])


def _missing(p: int) -> tuple[str, dict]:
    return "Schedule not found", ui.keyboard([[ui.button("Schedules", nav.schedules(p)),
                                                ui.button("Home", nav.home())]])


def _detail(ctx, t: int) -> dict | None:
    """`GET /api/schedules/<t>`; None on a 404. Raises CoreDown / CoreRefused otherwise."""
    try:
        return ctx.core.call("GET", f"{PATH}/{t}")
    except CoreRefused as err:
        if err.status == 404:
            return None
        raise


def render_card(ctx, t: int, p: int) -> tuple[str, dict]:
    """A Schedule card, "not found", or the core-down / refused screen (Retry = Refresh)."""
    try:
        body = _detail(ctx, t)
    except (CoreDown, CoreRefused) as err:
        return _failed(err, nav.schedule(t, p))
    if body is None:
        return _missing(p)
    view = body["schedule"]
    return _card_text(view, body.get("runs") or []), _card_markup(ctx, view, p)


# --- actions -----------------------------------------------------------------------------------


def _guard(ctx, callback: dict, action: str, t: int) -> bool:
    return ui.once(f"{action}.{t}", ctx.chat_id, callback["message"]["message_id"])


def _release(ctx, callback: dict, action: str, t: int) -> None:
    ui.release(f"{action}.{t}", ctx.chat_id, callback["message"]["message_id"])


def _call(ctx, method: str, path: str, body: dict | None, not_done: str):
    """`(answer, None, False)`, or `(None, toast, down)`: the toast is core's detail, or that
    nothing was done; `down` is True only when core did not answer."""
    try:
        return ctx.core.call(method, path, body), None, False
    except CoreRefused as err:
        return None, ui.short(err.detail, ui.TOAST_CHARS), False
    except CoreDown:
        return None, f"{ui.CORE_DOWN} - {not_done}", True


def _enable(ctx, callback: dict, t: int, p: int, enabled: bool) -> None:
    """`te`: PATCH only `enabled`. No guard: the button names the state it asks for, and the
    same PATCH twice changes nothing, so a guard could only go stale when the state changes
    elsewhere (the panel) and block a later press."""
    answer, toast, _ = _call(ctx, "PATCH", f"{PATH}/{t}", {"enabled": enabled},
                             "not resumed" if enabled else "not paused")
    if answer is not None:
        toast = "Resumed" if enabled else "Paused"
    ui.show(ctx, callback, *render_card(ctx, t, p), toast=toast)


def _ask(ctx, callback: dict, t: int, p: int, action: str) -> None:
    """`tr` / `td`: the confirm screen. A fresh ask releases its confirm's guard."""
    _release(ctx, callback, action, t)
    retry = nav.schedule_run(t, p) if action == "run" else nav.schedule_delete(t, p)
    try:
        body = _detail(ctx, t)
    except (CoreDown, CoreRefused) as err:
        ui.show(ctx, callback, *_failed(err, retry))
        return
    if body is None:
        ui.show(ctx, callback, *_missing(p))
        return
    view = body["schedule"]
    name = f"<b>{esc(ui.short(view.get('name'), NAME_TEXT))}</b>"
    cancel = ui.button("Cancel", nav.schedule(t, p))
    if action == "run":
        machine = esc(ui.short(view.get("machine_name"), NAME_TEXT))
        text = f"Start {name} now on {machine}?"
        confirm = ui.button("Start now", nav.schedule_run(t, p, confirm=True), style="primary")
    else:
        text = f"Delete {name}? Its past runs stay in the sessions list."
        confirm = ui.button("Delete", nav.schedule_delete(t, p, confirm=True), style="danger")
    ui.show(ctx, callback, text, ui.keyboard([[confirm, cancel]]))


def _ask_time(ctx, callback: dict, t: int, p: int) -> None:
    """`tm`: a force-reply prompt for the new time of day; `prompts` handles the reply."""
    try:
        body = _detail(ctx, t)
    except (CoreDown, CoreRefused) as err:
        ui.show(ctx, callback, *_failed(err, nav.schedule_time(t, p)))
        return
    if body is None:
        ctx.tg.answer_callback(callback["id"], "Schedule not found")
        return
    view = body["schedule"]
    zone = view["tz"].rsplit("/", 1)[-1].replace("_", " ")
    ctx.tg.answer_callback(callback["id"])
    prompts.send(ctx, "time", t, reply_to=callback["message"]["message_id"],
                 detail=(f"Now: <b>{esc(ui.short(view.get('name'), NAME_TEXT))}</b> - "
                         f"{esc(view.get('describe') or '')}\n"
                         f"Send the new time as HH:MM, {esc(zone)} time."))


def _run(ctx, callback: dict, t: int, p: int) -> None:
    """`trc`: POST run once per card message, then the card with the result as a toast."""
    if not _guard(ctx, callback, "run", t):
        ctx.tg.answer_callback(callback["id"], ALREADY_SENT)
        return
    answer, toast, down = _call(ctx, "POST", f"{PATH}/{t}/run", {}, "not started")
    if answer is None:
        _release(ctx, callback, "run", t)
        if down:
            ctx.tg.answer_callback(callback["id"], toast)  # keep the confirm: nothing was sent
            return
    else:
        toast = f"Started cs-{answer.get('session_id')}"
    ui.show(ctx, callback, *render_card(ctx, t, p), toast=toast)


def _delete(ctx, callback: dict, t: int, p: int) -> None:
    """`tdc`: DELETE once per card message, then the list page the card came from."""
    if not _guard(ctx, callback, "delete", t):
        ctx.tg.answer_callback(callback["id"], ALREADY_SENT)
        return
    answer, toast, down = _call(ctx, "DELETE", f"{PATH}/{t}", None, "not deleted")
    if answer is None:
        _release(ctx, callback, "delete", t)
        if down:
            ctx.tg.answer_callback(callback["id"], toast)  # keep the confirm: nothing was sent
            return
        ui.show(ctx, callback, *render_card(ctx, t, p), toast=toast)
        return
    ui.show(ctx, callback, *render_list(ctx, p), toast="Schedule deleted")


# --- entry points ------------------------------------------------------------------------------


def open(ctx) -> None:
    """`/schedules`: a fresh Schedules list."""
    ui.open_screen(ctx, *render_list(ctx, 0))


def handle(ctx, callback: dict, route) -> None:
    args = route.args
    if route.prefix == "tl":
        ui.show(ctx, callback, *render_list(ctx, args["p"]))
    elif route.prefix == "t":
        ui.show(ctx, callback, *render_card(ctx, args["t"], args["p"]))
    elif route.prefix == "te":
        _enable(ctx, callback, args["t"], args["p"], args["enabled"])
    elif route.prefix in ("tr", "td"):
        _ask(ctx, callback, args["t"], args["p"], "run" if route.prefix == "tr" else "delete")
    elif route.prefix == "trc":
        _run(ctx, callback, args["t"], args["p"])
    elif route.prefix == "tdc":
        _delete(ctx, callback, args["t"], args["p"])
    elif route.prefix == "tm":
        _ask_time(ctx, callback, args["t"], args["p"])
    else:
        ctx.tg.answer_callback(callback["id"], "Unknown button")
