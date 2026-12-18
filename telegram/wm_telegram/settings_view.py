"""settings_view.py - quiet hours, notification kinds and the watched-session quiet (`/settings`,
`cf`).

Reads and writes core's `GET/PUT /api/telegram/settings`; nothing is kept here. A press
re-reads (a kind, the watched-session quiet) or writes (a preset, a kind or the flipped
`watching`) and re-renders from core's answer, so the screen is always core's own state. The
"Quiet while I watch in the panel" row is shown only when core's settings carry `watching`:
an older core has none and would refuse the press. Core applies the settings at claim time.
"""

from . import nav, ui
from .core import CoreDown, CoreRefused
from .tgapi import esc

PATH = "/api/telegram/settings"
# nav preset number -> the window it sets; 0 is "off" (no window).
PRESETS = {1: ("22:00", "08:00"), 2: ("23:00", "07:00"), 3: ("00:00", "08:00")}
# nav kind code -> its button label; the order is the screen's.
LABELS = {"n": "Needs input", "f": "Failed", "r": "Reports", "p": "Paused at limit",
          "d": "Machine not responding", "b": "Machine back", "x": "Machine restarted",
          "c": "Command not done", "w": "Agent watchdog", "t": "Scheduled runs",
          "u": "Scheduled run missed", "a": "Remote actions", "l": "Live status",
          "g": "Pull requests"}
# Mirrors core's tgsettings.NEVER_OFF.
NEVER_OFF = frozenset({"needs_input", "failed", "machine_down"})
CORE_DOWN = f"{ui.CORE_DOWN} - settings unchanged"


def _cycle(kind: str, level: str) -> str:
    """The level a press on `kind` moves to: normal -> silent -> off -> normal, without off
    for a never-off kind."""
    order = ["normal", "silent"] if kind in NEVER_OFF else ["normal", "silent", "off"]
    return order[(order.index(level) + 1) % len(order)] if level in order else "normal"


def _preset_of(quiet) -> int:
    if not quiet:
        return 0
    for n, (start, end) in PRESETS.items():
        if quiet.get("start") == start and quiet.get("end") == end:
            return n
    return -1


def _place(tz) -> str:
    return str(tz or "").rsplit("/", 1)[-1].replace("_", " ")


def render(answer: dict, topics: bool = False) -> tuple[str, dict]:
    settings = answer.get("settings") or {}
    quiet = settings.get("quiet")
    kinds = settings.get("kinds") or {}
    if quiet:
        window = f"{esc(quiet['start'])}-{esc(quiet['end'])} {esc(_place(answer.get('tz')))}".rstrip()
        if answer.get("quiet_now"):
            window += " · quiet now"
        quiet_text = (f"<b>Quiet hours</b> {window}\n"
                      "In that window every message arrives without sound.")
    else:
        quiet_text = "<b>Quiet hours</b> off"
    topics_text = ("<b>Topics</b> on - each session's notices go to its own topic" if topics
                   else "<b>Topics</b> off - turn on topic mode for this bot in BotFather to "
                        "give each session its own topic")
    text = (f"<b>Settings</b>\n{quiet_text}\n{topics_text}\n\n<b>Notifications</b>\n"
            "normal = as Mooring sends it · silent = no sound · off = not sent")
    current = _preset_of(quiet)
    names = {0: "Off", 1: "22-08", 2: "23-07", 3: "00-08"}
    rows = [[ui.button(("• " if n == current else "") + name, nav.settings_quiet(n))
             for n, name in names.items()]]
    for code, kind in nav.KINDS.items():
        level = kinds.get(kind, "normal")
        rows.append([ui.button(f"{LABELS[code]}: {level}", nav.settings_kind(code))])
    if "watching" in settings:
        watching = "on" if settings["watching"] else "off"
        rows.append([ui.button(f"Quiet while I watch in the panel: {watching}",
                               nav.settings_watching())])
    rows.append([ui.button("Home", nav.home())])
    return text, ui.keyboard(rows)


def _failed(err) -> tuple[str, dict]:
    if isinstance(err, CoreDown):
        return CORE_DOWN, ui.keyboard([[ui.button("Retry", nav.settings()),
                                        ui.button("Home", nav.home())]])
    return ui.refused(err.detail, nav.settings())


def _screen(ctx) -> tuple[str, dict]:
    try:
        return render(ctx.core.call("GET", PATH), ctx.topics)
    except (CoreDown, CoreRefused) as err:
        return _failed(err)


def open(ctx) -> None:
    """`/settings`: a fresh Settings screen."""
    ui.open_screen(ctx, *_screen(ctx))


def _put(ctx, callback: dict, body: dict) -> None:
    try:
        answer = ctx.core.call("PUT", PATH, body)
    except CoreDown:
        ctx.tg.answer_callback(callback["id"], CORE_DOWN)
        return
    except CoreRefused as err:
        ctx.tg.answer_callback(callback["id"], ui.short(err.detail, ui.TOAST_CHARS))
        return
    ui.show(ctx, callback, *render(answer, ctx.topics))


def handle(ctx, callback: dict, route) -> None:
    args = route.args
    if "n" in args:
        n = args["n"]
        quiet = None if n == 0 else {"start": PRESETS[n][0], "end": PRESETS[n][1]}
        _put(ctx, callback, {"quiet": quiet})
    elif "k" in args or "w" in args:
        try:
            current = ctx.core.call("GET", PATH)
        except (CoreDown, CoreRefused) as err:
            ctx.tg.answer_callback(callback["id"], CORE_DOWN if isinstance(err, CoreDown)
                                   else ui.short(err.detail, ui.TOAST_CHARS))
            return
        settings = current.get("settings") or {}
        if "w" in args:
            _put(ctx, callback, {"watching": not settings.get("watching", True)})
            return
        kind = nav.KINDS[args["k"]]
        level = (settings.get("kinds") or {}).get(kind, "normal")
        _put(ctx, callback, {"kinds": {kind: _cycle(kind, level)}})
    else:
        text, markup = _screen(ctx)
        ui.show(ctx, callback, text, markup)
