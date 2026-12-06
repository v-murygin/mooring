"""machines_view.py - the Machines list, the Machine card and the agent watchdog controls.

Prefixes: `ml m wd wdc wu wo we`. Every press re-reads core: nothing here keeps state. A
watchdog command is asked first (`wd`) and posted once per card (`wdc`); Update asks for its tag
with a force-reply prompt, whose reply is routed by `prompts`. Details under a watchdog notice
(`wo` a command, `we` an event) replies with its raw output, read from core.

`render_list` / `render_card` return `(text, markup)` and are also what the account Switch
flow in `lists` ends on.
"""

import time
from datetime import UTC, datetime

from . import actions, nav, prompts, rich, ui
from .core import CoreDown, CoreRefused
from .tgapi import esc

NAME_TEXT = 60
NAME_BUTTON = 32
ACCOUNT_TEXT = 40
FRESH_BEAT_SECONDS = 90  # a watchdog beat younger than this means the watchdog is alive
OFFLINE_HELP = (
    "1. Asleep or lid closed? Wake it. Sessions keep their state and show again.",
    "2. Restarted? After a reboot the agent starts only after you log in at the Mac (FileVault).",
)
ASLEEP_HELP = (
    "Asleep: nothing starts or answers until it wakes. Sessions keep their state.",
    f"To reach it, {ui.ASLEEP_HINT}.",
)
WATCHDOG_ALIVE = "Watchdog alive - Restart below"
DETAILS_GONE = "These details are no longer kept"
DETAILS_CHARS = 3000


def _noun(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def _machines(ctx) -> list[dict]:
    return ctx.core.call("GET", "/api/machines").get("machines") or []


def _failed(err, retry: str) -> tuple[str, dict]:
    if isinstance(err, CoreDown):
        return ui.core_down(retry)
    return ui.refused(err.detail, retry)


def _name(machine: dict) -> str:
    return esc(ui.short(machine.get("name"), NAME_TEXT))


def _gone() -> tuple[str, dict]:
    return "Machine not found", ui.keyboard([[ui.button("Machines", nav.machines()),
                                              ui.button("Home", nav.home())]])


# --- the list ----------------------------------------------------------------------------------


def _list_line(machine: dict) -> str:
    return " · ".join(_list_parts(machine))


def _list_parts(machine: dict) -> list[str]:
    parts = [f"<b>{_name(machine)}</b>", ui.machine_state(machine)]
    active = actions.active_account(machine, actions.CLAUDE)
    if active is not None:
        parts.append(f"#{active['id']}")
    parts.append(_noun(machine.get("non_ended_sessions") or 0, "session"))
    return parts


def render_list(ctx) -> tuple[str, dict]:
    try:
        machines = _machines(ctx)
    except (CoreDown, CoreRefused) as err:
        return _failed(err, nav.machines())
    if not machines:
        return "<b>Machines</b>\nNo machines yet", ui.keyboard([[ui.button("Home", nav.home())]])
    rows = [[ui.button(ui.short(m.get("name"), NAME_BUTTON), nav.machine(m["id"]))]
            for m in machines]
    rows.append([ui.button("Home", nav.home())])
    text = "<b>Machines</b>\n" + "\n".join(_list_line(m) for m in machines)
    return rich.screen(text, rich.title("Machines"), _list_rich(machines)), ui.keyboard(rows)


def _list_rich(machines: list[dict]) -> str:
    """The machines as a table: the name, then the rest of its line."""
    return rich.table([(parts[0], " · ".join(parts[1:]))
                       for parts in map(_list_parts, machines)], head=("Machine", "State"))


# --- the card ----------------------------------------------------------------------------------


def _pct(usage, window: str) -> str:
    value = ((usage or {}).get(window) or {}).get("pct")
    if isinstance(value, bool) or not isinstance(value, int | float):
        return "-"
    return f"{round(value)}%"


def _account_line(account: dict) -> str:
    parts = [f"#{esc(account.get('id'))}",
             esc(ui.short(account.get("label") or "-", ACCOUNT_TEXT))]
    if account.get("active"):
        parts.append("active")
    if not account.get("signed_in"):
        parts.append("signed out")
    usage = account.get("usage")
    parts += [f"5h {_pct(usage, 'fiveHour')}", f"7d {_pct(usage, 'sevenDay')}"]
    return " · ".join(parts)


def _account_groups(machine: dict) -> list[tuple[str, list[dict]]]:
    """The accounts per agent, in the order the agents first appear; the name is empty when
    the accounts are one agent's."""
    groups: dict[str, list[dict]] = {}
    for account in machine.get("accounts") or []:
        groups.setdefault(account.get("agent"), []).append(account)
    if len(groups) == 1:
        return [("", next(iter(groups.values())))]
    return [(actions.agent_label(agent), found) for agent, found in groups.items()]


def _no_accounts(machine: dict) -> str | None:
    """The Accounts line of a machine with no account to list: no report yet (`None`), or a
    report that holds none."""
    accounts = machine.get("accounts")
    if accounts is None:
        return "<b>Accounts</b> no report yet"
    return None if accounts else "<b>Accounts</b> none"


def _accounts_block(machine: dict) -> str:
    if (empty := _no_accounts(machine)) is not None:
        return empty
    lines = ["<b>Accounts</b>"]
    for name, found in _account_groups(machine):
        lines += ([f"<b>{esc(name)}</b>"] if name else []) + [_account_line(a) for a in found]
    return "\n".join(lines)


def _agents_line(machine: dict) -> str | None:
    """The agents the Mac reports with their versions, when it reports more than one."""
    agents = machine.get("agents") or []
    if len(agents) < 2:
        return None
    return "Agents " + " · ".join(
        esc(actions.agent_label(a.get("agent"))) + (f" {esc(a['version'])}" if a.get("version")
                                                    else "")
        + ("" if a.get("signed_in") else " (signed out)") for a in agents)


def _sessions_block(machine: dict, sessions: list[dict]) -> str:
    if not sessions:
        return "<b>Sessions</b> none active"
    if not ui.reachable(machine):
        why = "asleep" if machine.get("asleep") else "offline"
        return f"<b>Sessions</b> {len(sessions)} active, state unknown ({why})"
    counts = {"needs input": 0, "running": 0, "idle": 0}
    for row in sessions:
        state = row.get("display_state")
        if state == "needs_input":
            counts["needs input"] += 1
        elif state in ("running", "starting"):
            counts["running"] += 1
        elif state == "idle":
            counts["idle"] += 1
    shown = [f"{n} {label}" for label, n in counts.items() if n]
    return "<b>Sessions</b> " + (" · ".join(shown) or f"{len(sessions)} active")


def _last_command(status: dict) -> str | None:
    commands = status.get("commands") or []
    if not commands:
        return None
    last = commands[0]
    text = esc(f"{last.get('command')} {last.get('status')}")
    since = ui.ago(last.get("finished_at"))
    return text if since == "-" else f"{text} {since}"


def _fresh(beat: dict | None) -> bool:
    """True when the watchdog's last beat is under FRESH_BEAT_SECONDS old."""
    if not beat or not beat.get("at"):
        return False
    try:
        then = datetime.fromisoformat(beat["at"])
    except (TypeError, ValueError):
        return False
    if then.tzinfo is None:
        then = then.replace(tzinfo=UTC)
    return 0 <= time.time() - then.timestamp() < FRESH_BEAT_SECONDS


def _watchdog_block(ctx, machine: dict) -> tuple[str, bool]:
    """The watchdog line, and whether its beat is fresh."""
    if not machine.get("has_watchdog"):
        return "No agent watchdog installed", False
    try:
        status = ctx.core.call("GET", f"/api/machines/{machine['id']}/watchdog")
    except CoreRefused:
        return "<b>Agent watchdog</b> status unavailable", False
    beat = status.get("heartbeat")
    parts = ["no heartbeat"] if not beat else [
        f"beat {ui.ago(beat.get('at'))}", esc(beat.get("version") or "-")]
    last = _last_command(status)
    if last:
        parts.append(f"last: {last}")
    return "<b>Agent watchdog</b> " + " · ".join(parts), _fresh(beat)


def _auto(machine: dict) -> str:
    claude = actions.agent_entry(machine, actions.CLAUDE) or {}
    auto = (claude.get("auto_switch") or {}).get("running")
    return "cswap auto -" if auto is None else f"cswap auto {'on' if auto else 'off'}"


def _help(machine: dict) -> tuple[str, ...]:
    return ASLEEP_HELP if machine.get("asleep") else OFFLINE_HELP


def _head(machine: dict) -> str:
    since = ui.ago(machine.get("last_seen_at"))
    seen = "never seen" if since == "-" else f"seen {since}"
    state = "asleep" if machine.get("asleep") else (
        "online" if machine.get("online") else "offline")
    return f"<b>{_name(machine)}</b> · {state} · {seen}"


def _buttons(machine: dict) -> dict | None:
    mid = machine["id"]
    rows = [[ui.button("Sessions here", nav.sessions("a", mid, 0)),
             ui.button("History", nav.history(mid, 0))]]
    others = [a for a in actions.accounts(machine, actions.CLAUDE)
              if not a.get("active") and isinstance(a.get("id"), int)]
    switch = [ui.button(f"Switch to {ui.short(actions.account_name(a), NAME_BUTTON)}",
                        f"sw:{mid}:{a['id']}") for a in others]
    rows += [switch[i:i + 2] for i in range(0, len(switch), 2)]
    if machine.get("has_watchdog"):
        online = bool(machine.get("online"))
        rows.append([ui.button("Restart agent", nav.watchdog(mid, "r")),
                     ui.button("Stop agent", nav.watchdog(mid, "t")) if online
                     else ui.button("Start agent", nav.watchdog(mid, "s"))])
        rows.append([ui.button("Update agent", nav.update_prompt(mid))])
    rows.append([ui.button("Machines", nav.machines()), ui.button("Refresh", nav.machine(mid)),
                 ui.button("Home", nav.home())])
    return ui.keyboard(rows)


def render_card(ctx, mid: int, note: str | None = None) -> tuple[str, dict]:
    """The Machine card of `mid`; `note` (already HTML) is a first line above it."""
    retry = nav.machine(mid)
    try:
        machine = next((m for m in _machines(ctx) if m.get("id") == mid), None)
        if machine is None:
            return _gone()
        sessions = ctx.core.call(
            "GET", f"/api/sessions?view=active&machine_id={mid}").get("sessions") or []
        watchdog, alive = _watchdog_block(ctx, machine)
    except (CoreDown, CoreRefused) as err:
        return _failed(err, retry)
    text = "\n".join([
        _head(machine),
        (f"Agent {esc(machine.get('agent_version') or '-')} · "
         f"cswap {esc(machine.get('cswap_version') or '-')} · {_auto(machine)}"),
        *([agents] if (agents := _agents_line(machine)) else []),
        _accounts_block(machine),
        _sessions_block(machine, sessions),
        watchdog,
    ])
    if not ui.reachable(machine):
        text += "\n" + "\n".join(_help(machine) + ((WATCHDOG_ALIVE,) if alive else ()))
    text = rich.screen((f"{note}\n" if note else "") + text,
                       _card_rich(machine, sessions, watchdog, alive, note))
    return text, _buttons(machine)


def _card_rich(machine: dict, sessions: list[dict], watchdog: str, alive: bool,
               note: str | None) -> str:
    """The card in rich HTML: the head line, a table of fields, the accounts, the versions in
    details."""
    blocks = [rich.line(note)] if note else []
    blocks += [rich.line(_head(machine)), rich.table([
        ("Sessions", _sessions_block(machine, sessions).removeprefix("<b>Sessions</b> ")),
        ("Watchdog", watchdog.removeprefix("<b>Agent watchdog</b> ")),
    ])]
    if agents := _agents_line(machine):
        blocks.append(rich.line(agents))
    if (empty := _no_accounts(machine)) is not None:
        blocks.append(rich.line(empty))
    else:
        blocks.append(rich.line("<b>Accounts</b>"))
        for name, found in _account_groups(machine):
            rows = [(f"#{esc(a.get('id'))}",
                     esc(ui.short(a.get("label") or "-", ACCOUNT_TEXT))
                     + (" · <b>active</b>" if a.get("active") else "")
                     + ("" if a.get("signed_in") else " · signed out"),
                     _pct(a.get("usage"), "fiveHour"), _pct(a.get("usage"), "sevenDay"))
                    for a in found]
            blocks += ([rich.line(f"<b>{esc(name)}</b>")] if name else []) + [
                rich.table(rows, head=("#", "Account", "5h", "7d"))]
    if not ui.reachable(machine):
        blocks += [rich.line(esc(step)) for step in _help(machine)]
        if alive:
            blocks.append(rich.line(WATCHDOG_ALIVE))
    blocks.append(rich.details("Versions", rich.table([
        ("Agent", esc(machine.get("agent_version") or "-")),
        ("cswap", esc(machine.get("cswap_version") or "-")),
        ("cswap auto", _auto(machine).removeprefix("cswap auto ")),
    ])))
    return "".join(blocks)


# --- entry points ------------------------------------------------------------------------------


def open(ctx) -> None:
    """`/machines`: a fresh Machines list."""
    text, markup = render_list(ctx)
    ui.open_screen(ctx, text, markup)


def open_card(ctx, mid: int) -> None:
    """`/start m<id>`: a fresh card of that machine."""
    text, markup = render_card(ctx, mid)
    ui.open_screen(ctx, text, markup)


_ASK = {
    "r": "Restart the agent on {}? Running sessions keep running in tmux.",
    "t": "Stop the agent on {}? Sessions keep running but nothing reports until it starts again.",
    "s": "Start the agent on {}?",
}
_VERB = {"r": "Restart", "t": "Stop", "s": "Start"}


def _ask(ctx, callback: dict, mid: int, c: str) -> None:
    # A press of Restart/Stop/Start is a fresh ask: its Confirm is a first press even when an
    # earlier confirm of the same command was acted on from this card (a double tap of ONE
    # Confirm never passes through here, so it still posts once).
    ui.release(f"wdc:{c}", ctx.chat_id, callback["message"]["message_id"])
    try:
        machine = next((m for m in _machines(ctx) if m.get("id") == mid), None)
    except (CoreDown, CoreRefused) as err:
        text, markup = _failed(err, nav.watchdog(mid, c))
        ui.show(ctx, callback, text, markup)
        return
    if machine is None:
        text, markup = _gone()
        ui.show(ctx, callback, text, markup)
        return
    ui.show(ctx, callback, _ASK[c].format(f"<b>{_name(machine)}</b>"), ui.keyboard([[
        ui.button(_VERB[c], nav.watchdog(mid, c, confirm=True)),
        ui.button("Cancel", nav.machine(mid))]]))


def _confirm(ctx, callback: dict, mid: int, c: str) -> None:
    message_id = callback["message"]["message_id"]
    if not ui.once(f"wdc:{c}", ctx.chat_id, message_id):
        ctx.tg.answer_callback(callback["id"], "Already sent")
        return
    try:  # the toast names the machine
        machine = next((m for m in _machines(ctx) if m.get("id") == mid), None)
    except (CoreDown, CoreRefused) as err:
        ui.release(f"wdc:{c}", ctx.chat_id, message_id)  # nothing was sent
        ui.show(ctx, callback, *_failed(err, nav.watchdog(mid, c)))
        return
    if machine is None:
        ui.release(f"wdc:{c}", ctx.chat_id, message_id)
        ui.show(ctx, callback, *_gone())
        return
    ok, toast = actions.watchdog(ctx, mid, nav.WATCHDOG[c], machine.get("name"))
    if not ok:  # nothing was sent: the next try is a first press, not a double tap
        ui.release(f"wdc:{c}", ctx.chat_id, message_id)
    text, markup = render_card(ctx, mid)
    ui.show(ctx, callback, text, markup, toast=toast)


def _update(ctx, callback: dict, mid: int) -> None:
    try:
        machine = next((m for m in _machines(ctx) if m.get("id") == mid), None)
    except (CoreDown, CoreRefused) as err:
        text, markup = _failed(err, nav.update_prompt(mid))
        ui.show(ctx, callback, text, markup)
        return
    if machine is None:
        ctx.tg.answer_callback(callback["id"], "Machine not found")
        return
    ctx.tg.answer_callback(callback["id"])
    prompts.send(ctx, "tag", mid, reply_to=callback["message"]["message_id"],
                 machine_name=machine.get("name"))


def _details(ctx, callback: dict, route) -> None:
    read = ctx.core.command_detail if route.prefix == "wo" else ctx.core.event_detail
    try:
        detail = read(route.args["id"])
    except CoreDown:
        ctx.tg.answer_callback(callback["id"], ui.CORE_DOWN)
        return
    except CoreRefused as err:
        ctx.tg.answer_callback(callback["id"], DETAILS_GONE if err.status == 404
                               else ui.short(f"Not done: {err.detail}", ui.TOAST_CHARS))
        return
    if not isinstance(detail, str) or not detail.strip():
        ctx.tg.answer_callback(callback["id"], DETAILS_GONE)
        return
    ctx.tg.answer_callback(callback["id"])
    ui.reply_card(ctx, callback["message"]["message_id"],
                  f"<b>Details</b>\n<pre>{esc(detail[-DETAILS_CHARS:])}</pre>")


def handle(ctx, callback: dict, route) -> None:
    args = route.args
    if route.prefix == "ml":
        text, markup = render_list(ctx)
        ui.show(ctx, callback, text, markup)
    elif route.prefix == "m":
        text, markup = render_card(ctx, args["mid"])
        ui.show(ctx, callback, text, markup)
    elif route.prefix in ("wd", "wdc"):
        (_confirm if args["confirm"] else _ask)(ctx, callback, args["mid"], args["c"])
    elif route.prefix == "wu":
        _update(ctx, callback, args["mid"])
    elif route.prefix in ("wo", "we"):
        _details(ctx, callback, route)
    else:
        ctx.tg.answer_callback(callback["id"], "Unknown button")
