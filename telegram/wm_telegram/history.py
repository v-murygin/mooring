"""history.py - a machine's past conversations, and Continue.

Prefixes `hm` (a machine's list, `mid` 0 = pick a machine), `hi` (one item), `hg` (Continue). The
list lives on the Mac and is asked again on every press; an item is named by `nav.history_hash`.
Continue starts a new platform session (`resume_from`) on the machine's default model, or offers
the running session's card or the ended session's Resume.
"""

import posixpath
import urllib.parse

from . import actions, nav, ui
from .core import CoreDown, CoreRefused
from .tgapi import esc

PAGE = 8
NO_MODELS = "{} has not reported its models yet - try again in a minute"
LOADING = "Loading history from {}..."
VANISHED = "That conversation is no longer in the list"

# (chat id, message id) of every item card whose Continue reached core's POST. A press that
# fails before the POST is forgotten again, so the card's next Continue still works. The bot
# has a single poller thread, so a plain set needs no lock.
_continued: set[tuple[int, int]] = set()


class _Failed(Exception):
    """A read failed or its item is gone; `screen` is the (text, markup) that says so."""

    def __init__(self, screen):
        self.screen = screen
        super().__init__()


# --- shared with newsession's "Continue a past dialog" -----------------------------------------


def fetch(ctx, mid: int) -> tuple[str, list | None]:
    """The panel's answer for the machine's history: `("ok", items)` or a failure word."""
    if ctx.panel is None:
        return "unreachable", None
    return ctx.panel.history(mid)


def failure_text(result: str, name: str) -> str:
    """What a failed history read says (HTML; `name` is escaped here)."""
    if result == "offline":
        return f"{esc(name)} is offline - no history"
    if result == "timeout":
        return f"{esc(name)} did not answer in 10 s"
    return "Mooring's panel is unreachable"


def find(items: list, h: str) -> dict | None:
    return next((i for i in items if nav.history_hash(i["agent_session_id"]) == h), None)


def title(item: dict) -> str:
    return item.get("title") or "Untitled"


def folder(item: dict) -> str:
    cwd = item.get("cwd")
    if not cwd:
        return "no folder"
    return posixpath.basename(cwd.rstrip("/")) or cwd


def live_sessions(ctx, mid: int, view: str = "active") -> list[dict]:
    """The machine's sessions in `view`; raises CoreDown / CoreRefused."""
    return ctx.core.call("GET", f"/api/sessions?view={view}&machine_id={mid}").get(
        "sessions") or []


def running_as(sessions: list[dict], csid: str) -> dict | None:
    return next((s for s in sessions if s.get("agent_session_id") == csid), None)


def started_markup(ctx, s: int) -> dict:
    """The keyboard of a "Started cs-<s>" card: Type, Details, Open."""
    return ui.keyboard([[ui.button("Type", nav.type_prompt(s)),
                         ui.button("Details", nav.card(s, nav.back_home())),
                         ui.url_button("Open", ui.session_url(ctx, s))]])


def pages_of(items: list, page: int) -> tuple[list, int, int]:
    """The items on `page` (clamped to the last page), that page, and the page count."""
    pages = max(1, -(-len(items) // PAGE))
    page = min(max(page, 0), pages - 1)
    return items[page * PAGE:(page + 1) * PAGE], page, pages


# --- reads -------------------------------------------------------------------------------------


def _machines(ctx, retry: str) -> list[dict]:
    try:
        return ctx.core.call("GET", "/api/machines").get("machines") or []
    except CoreDown:
        raise _Failed(ui.core_down(retry)) from None
    except CoreRefused as err:
        raise _Failed(ui.refused(err.detail, retry)) from None


def _sessions(ctx, mid: int, view: str, retry: str) -> list[dict]:
    try:
        return live_sessions(ctx, mid, view)
    except CoreDown:
        raise _Failed(ui.core_down(retry)) from None
    except CoreRefused as err:
        raise _Failed(ui.refused(err.detail, retry)) from None


def _items(ctx, mach: dict, retry: str) -> list:
    result, items = fetch(ctx, mach["id"])
    if result != "ok":
        raise _Failed((failure_text(result, mach["name"]),
                       ui.keyboard([[ui.button("Retry", retry), ui.button("Home", nav.home())]])))
    return items


def _machine(machines: list[dict], mid: int) -> dict:
    found = next((m for m in machines if m.get("id") == mid), None)
    if found is None:
        raise _Failed(("That machine is not paired",
                       ui.keyboard([[ui.button("Machines", nav.machines()),
                                     ui.button("Home", nav.home())]])))
    return found


# --- screens -----------------------------------------------------------------------------------


def _picker(machines: list[dict]) -> tuple[str, dict]:
    if not machines:
        return ("No machines paired - add one in the panel",
                ui.keyboard([[ui.button("Home", nav.home())]]))
    rows = [[ui.button(ui.short(m["name"], 32)
                       + ("" if ui.reachable(m) else f" · {'asleep' if m.get('asleep') else 'offline'}"),
                       nav.history(m["id"], 0))] for m in machines]
    rows.append([ui.button("Home", nav.home())])
    return "<b>History</b> · pick a machine", ui.keyboard(rows)


def _list(mach: dict, items: list, page: int, live: list[dict]) -> tuple[str, dict]:
    mid = mach["id"]
    shown, page, pages = pages_of(items, page)
    head = f"<b>History</b> · {esc(ui.short(mach['name'], 60))}"
    if not items:
        lines = [head, "", "No conversations yet"]
    else:
        first = page * PAGE + 1
        lines = [f"{head} · {first}-{first + len(shown) - 1} of {len(items)}", ""]
    rows = []
    for item in shown:
        meta = [*agent_tag(item), esc(ui.short(folder(item), 60)), ui.ago(item.get("last_at"))]
        session = running_as(live, item["agent_session_id"])
        if session is not None:
            meta.append(f"running as cs-{session['id']}")
        lines += [esc(ui.short(title(item), 60)), " · ".join(meta)]
        rows.append([ui.button(ui.short(title(item), 32),
                               nav.history_item(mid, nav.history_hash(item["agent_session_id"]),
                                                page))])
    if pages > 1:
        rows.append(ui.pager(lambda p: nav.history(mid, p), page, pages))
    rows.append([ui.button("Machines", nav.machines()),
                 ui.button("Refresh", nav.history(mid, page)), ui.button("Home", nav.home())])
    return "\n".join(lines), ui.keyboard(rows)


def _new_url(ctx, mid: int, item: dict) -> str:
    query = urllib.parse.urlencode({"machine": mid, "cwd": item["cwd"],
                                    "resume_from": item["agent_session_id"]},
                                   quote_via=urllib.parse.quote)
    return f"{ctx.panel_url.rstrip('/')}/new?{query}"


def agent_of(item: dict) -> str:
    """The agent of a conversation in the history list; a row without one is Claude's."""
    return item.get("agent") or actions.CLAUDE


def _default_choice(mach: dict, agent: str) -> tuple[dict, str] | None:
    """The machine's default model of `agent` (`{value, label, ...}`) and the effort Continue
    uses with it; None when the machine reports no models."""
    picked = actions.default_model(mach, agent)
    if picked is None:
        return None
    value, effort = picked
    model = next((m for m in actions.models(mach, agent) if m.get("value") == value),
                 {"value": value})
    return model, effort


def _account(mach: dict, agent: str, pinned: int | None) -> str:
    """The account Continue runs on: the conversation's own, else the agent's active one."""
    if pinned is not None:
        return f"account #{pinned}"
    active = actions.active_account(mach, agent)
    return f"account #{active['id']}" if active else "the current account"


def signed_out_text(mach: dict, agent: str) -> str | None:
    """HTML saying `agent` is off on the machine (the panel continues such a conversation in
    another agent; Telegram only says why not), signed out, or to update it when it is older
    than its minimum version; None when it is none of these."""
    entry = actions.agent_entry(mach, agent)
    if actions.is_off(entry):
        return (f"{esc(actions.agent_label(agent, entry))} is off on "
                f"{esc(ui.short(mach['name'], 60))} - turn it on in Mooring's Agents settings")
    if entry is None or entry.get("signed_in"):
        return None
    if update := ui.update_text(actions.agent_label(agent), ui.short(mach["name"], 60), entry):
        return esc(update)
    return (f"{esc(actions.agent_label(agent))} is not signed in on "
            f"{esc(ui.short(mach['name'], 60))}")


def not_ready_text(mach: dict, agent: str) -> str:
    """Why Continue cannot start `agent`'s conversation: signed out, else no models reported."""
    return signed_out_text(mach, agent) or NO_MODELS.format(esc(ui.short(mach["name"], 60)))


def agent_tag(item: dict) -> list[str]:
    """The agent's name (HTML) to list with a conversation; empty for Claude's."""
    agent = agent_of(item)
    return [] if agent == actions.CLAUDE else [esc(actions.agent_label(agent))]


def _plan(mach: dict, item: dict) -> tuple[dict, str, str, int | None] | None:
    """What Continue starts `item` with, shown on its card and posted: the model, its effort,
    the mode and the conversation's account (None: the agent's active one). None when the
    agent is signed out or the machine reports no model for it."""
    agent = agent_of(item)
    default = _default_choice(mach, agent)
    if default is None or signed_out_text(mach, agent) is not None:
        return None
    return (*default, actions.default_mode(actions.modes(mach, agent)), item.get("account"))


def _item(ctx, mach: dict, item: dict, page: int, live: list[dict],
          ended: list[dict]) -> tuple[str, dict]:
    mid, csid = mach["id"], item["agent_session_id"]
    cwd = item.get("cwd")
    lines = [f"<b>{esc(ui.short(title(item), 60))}</b>",
             f"{esc(ui.short(mach['name'], 60))} · "
             + (f"<code>{esc(cwd)}</code>" if cwd else "no folder"),
             f"Last active {ui.ago(item.get('last_at'))}"]
    rows = []
    running = running_as(live, csid)
    resumable = _resumable(ended, csid)
    if running is not None:
        lines.append(f"Running as cs-{running['id']}")
        rows.append([ui.button("Details", nav.card(running["id"], nav.back_home()))])
    elif resumable is not None:
        lines.append(f"Ended as cs-{resumable['id']} - Resume brings it back there.")
        rows.append([ui.button(f"Resume cs-{resumable['id']}",
                               nav.resume_now(resumable["id"], nav.back_home()), style="primary")])
    elif not cwd:
        lines.append("No folder recorded - cannot continue from here")
    elif (plan := _plan(mach, item)) is None:
        lines.append(not_ready_text(mach, agent_of(item)))
    else:
        model, effort, mode, account = plan
        lines.append("Continue starts it as a new platform session: "
                     f"{esc(str(model.get('label') or model['value']))} · {effort} · {mode}, "
                     f"{_account(mach, agent_of(item), account)}.")
        rows.append([ui.button("Continue", nav.history_go(mid, nav.history_hash(csid)),
                               style="primary")])
        if agent_of(item) == actions.CLAUDE:  # the panel's form takes no other agent yet
            rows.append([ui.url_button("More options in the panel", _new_url(ctx, mid, item))])
    rows.append([ui.button("Back", nav.history(mid, page)), ui.button("Home", nav.home())])
    return "\n".join(lines), ui.keyboard(rows)


def _resumable(ended: list[dict], csid: str) -> dict | None:
    """The ended platform session of this conversation: Resume brings it back."""
    return next((s for s in ended if s.get("agent_session_id") == csid
                 and s.get("origin") == "platform"), None)


def _vanished(mach: dict, items: list, page: int, live: list[dict]) -> tuple[str, dict]:
    text, markup = _list(mach, items, page, live)
    return f"{VANISHED}\n\n{text}", markup


# --- entry points ------------------------------------------------------------------------------


def _only_online(machines: list[dict]) -> dict | None:
    online = [m for m in machines if ui.reachable(m)]
    return online[0] if len(online) == 1 else None


def open(ctx) -> None:
    """`/history`: a fresh History screen - the list of the one online machine, else the
    machine picker."""
    retry = nav.history(0, 0)
    try:
        machines = _machines(ctx, retry)
    except _Failed as failed:
        ui.open_screen(ctx, *failed.screen)
        return
    mach = _only_online(machines)
    if mach is None:
        ui.open_screen(ctx, *_picker(machines))
        return
    message_id = ui.open_screen(ctx, LOADING.format(esc(mach["name"])))
    ui.put(ctx, message_id, *_list_screen(ctx, mach, 0))


def _list_screen(ctx, mach: dict, page: int) -> tuple[str, dict]:
    retry = nav.history(mach["id"], page)
    try:
        items = _items(ctx, mach, retry)
        live = _sessions(ctx, mach["id"], "active", retry)
    except _Failed as failed:
        return failed.screen
    return _list(mach, items, page, live)


def handle(ctx, callback: dict, route) -> None:
    args = route.args
    if route.prefix == "hg" and (ctx.chat_id, callback["message"]["message_id"]) in _continued:
        ctx.tg.answer_callback(callback["id"], "Already sent")  # before any read: one POST
        return
    retry = (nav.history_item(args["mid"], args["h"], 0) if route.prefix == "hg"
             else callback.get("data") or nav.history(0, 0))
    try:
        machines = _machines(ctx, retry)
        if route.prefix == "hm" and args["mid"] == 0:
            mach = _only_online(machines)
            if mach is None:
                ui.show(ctx, callback, *_picker(machines))
                return
        else:
            mach = _machine(machines, args["mid"])
    except _Failed as failed:
        ui.show(ctx, callback, *failed.screen)
        return
    if route.prefix == "hg":
        _continue(ctx, callback, mach, args["h"])
        return
    message_id = ui.loading(ctx, callback, LOADING.format(esc(mach["name"])))
    if route.prefix == "hm":
        ui.put(ctx, message_id, *_list_screen(ctx, mach, args["p"]))
        return
    ui.put(ctx, message_id, *_item_screen(ctx, mach, args["h"], args["p"], retry))


def _resolve(ctx, mach: dict, h: str, page: int, retry: str):
    """The fresh list's item named `h` with the machine's active and ended sessions; raises
    `_Failed` with the screen to show when a read fails or the item is gone."""
    items = _items(ctx, mach, retry)
    live = _sessions(ctx, mach["id"], "active", retry)
    item = find(items, h)
    if item is None:
        raise _Failed(_vanished(mach, items, page, live))
    return item, live, _sessions(ctx, mach["id"], "ended", retry)


def _item_screen(ctx, mach: dict, h: str, page: int, retry: str) -> tuple[str, dict]:
    try:
        item, live, ended = _resolve(ctx, mach, h, page, retry)
    except _Failed as failed:
        return failed.screen
    return _item(ctx, mach, item, page, live, ended)


def _continue(ctx, callback: dict, mach: dict, h: str) -> None:
    """`hg`: start the conversation as a new platform session, once per card (the caller
    has checked `_continued`)."""
    key = (ctx.chat_id, callback["message"]["message_id"])
    _continued.add(key)
    message_id = ui.loading(ctx, callback, "Starting...")
    posted, screen = _post_continue(ctx, mach, h)
    if not posted:
        _continued.discard(key)  # nothing reached core: this card's next Continue must work
    ui.put(ctx, message_id, *screen)


def _post_continue(ctx, mach: dict, h: str) -> tuple[bool, tuple[str, dict | None]]:
    """Re-read the list, re-check the item, then POST; whether the POST was sent, and the
    screen that says how it went."""
    mid = mach["id"]
    try:
        item, live, ended = _resolve(ctx, mach, h, 0, nav.history_item(mid, h, 0))
    except _Failed as failed:
        return False, failed.screen
    csid = item["agent_session_id"]
    if running_as(live, csid) is not None or _resumable(ended, csid) or not item["cwd"]:
        return False, _item(ctx, mach, item, 0, live, ended)  # it moved on: say what it is now
    agent = agent_of(item)
    plan = _plan(mach, item)
    if plan is None:
        return False, (not_ready_text(mach, agent),
                       ui.keyboard([[ui.button("Back", nav.history_item(mid, h, 0)),
                                     ui.button("Home", nav.home())]]))
    model, effort, mode, account = plan
    body = {"machine_id": mid, "agent": agent, "cwd": item["cwd"], "model": model["value"],
            "effort": effort, "permission_mode": mode,
            "prompt": None, "title": None, "resume_from": csid}
    if account is not None:
        body["account"] = account
    try:
        created = ctx.core.call("POST", "/api/sessions", body)
    except CoreRefused as err:
        return False, (f"Not started: {esc(ui.short(err.detail, ui.TOAST_CHARS))}",
                       ui.keyboard([[ui.button("Back", nav.history_item(mid, h, 0)),
                                     ui.button("Home", nav.home())]]))
    except CoreDown:  # the POST may have landed: the card must not say it did not
        return True, ("May not have started - check /sessions",
                      ui.keyboard([[ui.button("Home", nav.home())]]))
    s = created["session_id"]
    text = f"Started cs-{s} on {esc(mach['name'])} - continuing {esc(ui.short(title(item), 60))}"
    return True, (text, started_markup(ctx, s))
