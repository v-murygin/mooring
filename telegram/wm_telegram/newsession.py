"""newsession.py - the new-session short form: a draft message and its buttons.

A plain message becomes one card walking machine -> agent -> folder -> model -> confirm. The
agent step is there only when the machine reports more than one signed-in agent; a mode step
follows the model only for an agent that does not keep `auto`. The models, modes and accounts
are the chosen agent's on the chosen machine (`agents`, `accounts`); a button carries an agent's
or a model's index in its list and a short hash of its name or value, never the name, so a
changed list asks again. The session runs on the agent's active account (Claude's
follows the Mac when it switches); the confirm card's "Pin to account" is the one way to name
an account. The confirm card warns of an agent that runs shell commands without asking. Each
button carries the whole state in its callback_data, so the bot keeps no
per-card memory beyond the double-tap guard `_started`. "Continue a past dialog" picks a
conversation from the machine's history, whose folder and agent replace the chosen ones.

With topic mode on, a started session gets its topic at once: the topic its draft was typed in,
or else a new one with a first line in it.
"""

import hashlib
import logging
import re
import urllib.parse
from dataclasses import dataclass, replace

from . import actions, history, nav, topics, ui
from .core import CoreDown, CoreRefused
from .tgapi import esc, unwrap

log = logging.getLogger("wm-telegram")

_ID_MAX = 2**31 - 1
_MODEL_CHARS = 40  # a model's label on its button
_ACCOUNT_CHARS = 20  # an account's label on its button
MODE_LABELS = {"ask": "Ask", "auto_edit": "Auto edit", "plan": "Plan", "auto": "Auto",
               "allowed_only": "Allowed only", "full": "Full access"}
_FOLDERS_SHOWN = 6
_DRAFT_URL_CHARS = 1000
_URL_MAX = 2000  # Telegram refuses a button URL above 2048 characters

# (chat_id, card message_id) of every card whose Start was accepted. The bot has a
# single poller thread, so a plain set needs no lock.
_started: set[tuple[int, int]] = set()


@dataclass(frozen=True)
class NsState:
    machine: int | None
    account: int | None  # None: the Mac's active account, followed live
    folder: int | None
    model: int | None  # the index in the agent's models
    folder_hash: str | None = None
    history: str | None = None  # the past dialog's `nav.history_hash`
    page: int | None = None  # the page of the past-dialog list being shown
    model_hash: str | None = None  # `model_hash` of the chosen model's value
    agent: int | None = None  # the index in the machine's signed-in agents
    agent_hash: str | None = None  # `agent_hash` of the chosen agent's name
    mode: int | None = None  # the mode's place in `actions.MODES`


def folder_hash(path: str) -> str:
    return hashlib.sha256(path.encode("utf-8")).hexdigest()[:6]


def model_hash(value) -> str:
    """The 4-hex token that ties a model button to the model's value, not only its place."""
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()[:4]


def agent_hash(name) -> str:
    """The 4-hex token that ties an agent button to the agent's name, not only its place."""
    return hashlib.sha256(str(name).encode("utf-8")).hexdigest()[:4]


def encode_ns(state: NsState, step: str) -> str:
    parts = ["ns"]
    if state.machine is not None:
        parts.append(f"m{state.machine}")
    if state.agent is not None:
        assert state.agent_hash is not None, "a chosen agent carries its hash"
        parts.append(f"g{state.agent}.{state.agent_hash}")
    if state.account is not None:
        parts.append(f"a{state.account}")
    if state.folder is not None:
        parts.append(f"p{state.folder}.{state.folder_hash}")
    if state.history is not None:
        parts.append(f"h{state.history}")
    if state.page is not None:
        parts.append(f"l{state.page}")
    if state.model is not None:
        assert state.model_hash is not None, "a chosen model carries its hash"
        parts.append(f"d{state.model}.{state.model_hash}")
    if state.mode is not None:
        parts.append(f"o{state.mode}")
    parts.append(step)
    data = ":".join(parts)
    assert len(data.encode()) < 64, f"callback_data too long: {data}"
    return data


_FOLDER_TOKEN = re.compile(r"p(\d{1,3})\.([0-9a-f]{6})")
_HISTORY_TOKEN = re.compile(r"h([0-9a-f]{10})")
_PAGE_TOKEN = re.compile(r"l(\d{1,2})", re.ASCII)
_MODEL_TOKEN = re.compile(r"d(\d{1,2})\.([0-9a-f]{4})", re.ASCII)
_AGENT_TOKEN = re.compile(r"g(\d{1,2})\.([0-9a-f]{4})", re.ASCII)
_MODE_TOKEN = re.compile(r"o([0-5])", re.ASCII)


def decode_ns(data: str) -> tuple[NsState, str]:
    """The state and step in `data`; ValueError on anything malformed."""
    tokens = data.split(":")
    if len(tokens) < 2 or tokens[0] != "ns" or tokens[-1] not in ("", "go", "x", "pin"):
        raise ValueError("not a new-session button")
    step = tokens[-1]
    machine = agent = ahash = account = folder = model = mhash = fhash = past = page = mode = None
    # The order is fixed: m, then g, then a, then either p or h, then d, then o. `h` takes no
    # agent (the conversation's own is used). `l` (the past-dialog list) stands alone after m.
    stage = 0
    for token in tokens[1:-1]:
        if token[:1] == "m" and stage < 1:
            machine, stage = _int(token[1:]), 1
        elif token[:1] == "g" and stage < 2:
            found = _AGENT_TOKEN.fullmatch(token)
            if not found:
                raise ValueError("bad agent token")
            agent, ahash, stage = int(found.group(1)), found.group(2), 2
        elif token[:1] == "a" and stage < 3:
            account, stage = _int(token[1:]), 3
        elif token[:1] == "p" and stage < 4:
            found = _FOLDER_TOKEN.fullmatch(token)
            if not found:
                raise ValueError("bad folder token")
            folder, fhash, stage = int(found.group(1)), found.group(2), 4
        elif token[:1] == "d" and stage < 5:
            found = _MODEL_TOKEN.fullmatch(token)
            if not found:
                raise ValueError("bad model token")
            model, mhash, stage = int(found.group(1)), found.group(2), 5
        elif token[:1] == "o" and stage == 5:
            found = _MODE_TOKEN.fullmatch(token)
            if not found:
                raise ValueError("bad mode token")
            mode, stage = int(found.group(1)), 6
        elif token[:1] == "h" and stage in (1, 3) and agent is None:
            found = _HISTORY_TOKEN.fullmatch(token)
            if not found:
                raise ValueError("bad history token")
            past, stage = found.group(1), 4
        elif token[:1] == "l" and stage == 1 and step == "":
            found = _PAGE_TOKEN.fullmatch(token)
            if not found:
                raise ValueError("bad page token")
            page, stage = int(found.group(1)), 7
        else:
            raise ValueError("bad or repeated token")
    if machine is None:
        raise ValueError("no machine")
    return NsState(machine, account, folder, model, fhash, past, page, mhash, agent, ahash,
                   mode), step


def _int(text: str) -> int:
    if not text.isdigit() or not 1 <= int(text) <= _ID_MAX:
        raise ValueError("bad number")
    return int(text)


# --- cards -----------------------------------------------------------------------------------


def _basename(path: str) -> str:
    return path.rstrip("/").rsplit("/", 1)[-1] or path


def _other_folder_url(ctx, draft: str, machine_id: int) -> str:
    text = draft[:_DRAFT_URL_CHARS]
    while True:
        url = (f"{ctx.panel_url.rstrip('/')}/new?prompt={urllib.parse.quote(text, safe='')}"
               f"&machine={machine_id}")
        if len(url) <= _URL_MAX or not text:
            return url
        text = text[: len(text) // 2]


def _account_ids(mach: dict, agent: str) -> list[int]:
    """The ids of the agent's signed-in accounts on the machine."""
    return [a["id"] for a in actions.accounts(mach, agent)
            if a.get("signed_in") and isinstance(a.get("id"), int)]


def _agent(mach: dict, state: NsState) -> str | None:
    """The agent the state names among the machine's signed-in agents now; None when it names
    none (not asked yet with two or more, or the list changed since the card was drawn: the
    place holds another agent). A machine with one signed-in agent needs no choice."""
    signed = actions.signed_in_agents(mach)
    if state.agent is None:
        return signed[0]["agent"] if len(signed) == 1 else None
    if state.agent >= len(signed):
        return None
    name = signed[state.agent]["agent"]
    return name if agent_hash(name) == state.agent_hash else None


def _card(ctx, machines: list[dict], state: NsState, draft: str) -> tuple[str, dict | None]:
    """The card for the first step `state` has not answered."""
    online = [m for m in machines if ui.reachable(m)]
    if state.machine is None:
        rows = [[{"text": m["name"], "callback_data": encode_ns(NsState(m["id"], None, None, None), "")}]
                for m in online]
        return "Start a session - pick a machine.", {"inline_keyboard": rows}
    mach = next((m for m in online if m["id"] == state.machine), None)
    if mach is None:
        picked = next((m for m in machines if m["id"] == state.machine), None)
        return f"{ui.unreachable_text(machines, picked)} - nothing started", None
    name = esc(mach["name"])
    agent = _agent(mach, state)
    if agent is None:
        return _agents(mach, state, changed=state.agent is not None)
    folders = (mach.get("recent_folders") or [])[:_FOLDERS_SHOWN]
    if state.folder is None:
        rows = [[{"text": _basename(path) or path,
                  "callback_data": encode_ns(
                      replace(state, folder=i, folder_hash=folder_hash(path)), "")}]
                for i, path in enumerate(folders)]
        rows.append([{"text": "Other folder", "url": _other_folder_url(ctx, draft, mach["id"])}])
        rows.append(_past_row(mach["id"]))
        listing = "\n".join(f"{i + 1}. {esc(p)}" for i, p in enumerate(folders))
        return f"{name}: which folder?" + (f"\n{listing}" if listing else ""), {"inline_keyboard": rows}
    model = _chosen(mach, agent, state)
    if model is None:
        return _models(mach, agent, state, changed=state.model is not None)
    mode = _mode(mach, agent, state)
    if mode is None:
        return _modes(mach, agent, state)
    path = folders[state.folder] if state.folder < len(folders) else "?"
    lines = [f"Machine: {name}", *_agent_lines(mach, agent), _account_line(mach, agent, state),
             f"Folder: {esc(path)}", f"Model: {esc(_label(model))}",
             f"effort {actions.effort_for(model.get('efforts'))}, mode {mode}"]
    entry = actions.agent_entry(mach, agent) or {}
    if warning := ui.gates_warning(actions.agent_label(agent, entry), entry.get("capabilities")):
        lines.append(esc(warning))
    return "\n".join(lines), _confirm_keyboard(mach, agent, state)


def _agent_lines(mach: dict, agent: str) -> list[str]:
    """The confirm card's agent line: named when the owner had a choice or it is not Claude."""
    if agent == actions.CLAUDE and len(actions.signed_in_agents(mach)) < 2:
        return []
    return [f"Agent: {esc(actions.agent_label(agent, actions.agent_entry(mach, agent)))}"]


def _agents(mach: dict, state: NsState, changed: bool = False) -> tuple[str, dict]:
    """The agent step: the machine's signed-in agents, and a line for each agent older than
    its minimum version that says to update it."""
    state = replace(state, agent=None, agent_hash=None, account=None, model=None,
                    model_hash=None, mode=None)
    name = esc(mach["name"])
    signed = actions.signed_in_agents(mach)
    reported = mach.get("agents") or []
    updates = "".join(
        f"\n{esc(line)}" for e in reported
        if (line := ui.update_text(actions.agent_label(e.get("agent")), mach["name"], e)))
    if not signed:
        if not reported:
            text = f"{name} has not reported its models yet - try again in a minute"
        elif all(e.get("below_min") is True for e in reported):
            text = updates.lstrip("\n")
        else:
            text = f"{name}: no agent is signed in - sign in on the Mac first{updates}"
        return text, {"inline_keyboard": [[
            {"text": "Retry", "callback_data": encode_ns(state, "")},
            {"text": "Cancel", "callback_data": encode_ns(state, "x")}]]}
    rows = [[{"text": actions.agent_label(entry["agent"], entry),
              "callback_data": encode_ns(
                  replace(state, agent=i, agent_hash=agent_hash(entry["agent"])), "")}]
            for i, entry in enumerate(signed)]
    lead = "The agents changed - pick the agent again\n" if changed else ""
    return f"{lead}{name}: which agent?{updates}", {"inline_keyboard": rows}


def _chosen(mach: dict, agent: str, state: NsState) -> dict | None:
    """The model the state names in the agent's list now; None when it names none (not asked
    yet, or the list changed since the card was drawn: the place holds another model's value)."""
    models = actions.models(mach, agent)
    if state.model is None or state.model >= len(models):
        return None
    model = models[state.model]
    return model if model_hash(model.get("value")) == state.model_hash else None


def _mode(mach: dict, agent: str, state: NsState) -> str | None:
    """The mode the session starts with: `auto` when the agent keeps it, else the one the owner
    picked; None until then."""
    kept = actions.modes(mach, agent)
    if (mode := actions.start_mode(kept)) is not None:
        return mode
    if state.mode is not None and actions.MODES[state.mode] in kept:
        return actions.MODES[state.mode]
    return None


def _label(model: dict) -> str:
    return str(model.get("label") or model.get("value"))


def _account_line(mach: dict, agent: str, state: NsState) -> str:
    follows = agent == actions.CLAUDE  # cswap moves Claude's active account, no other agent's
    if state.account is not None:
        return f"Account: #{state.account} - pinned" + (
            ", a Mac switch does not move it" if follows else "")
    active = actions.active_account(mach, agent)
    which = "the Mac's active one" if follows else "the agent's default one"
    if active is None:
        return f"Account: {which}" + (" - follows a Mac switch" if follows else "")
    return f"Account: #{active['id']} - {which}" + (", follows a Mac switch" if follows else "")


def _models(mach: dict, agent: str, state: NsState,
            changed: bool = False) -> tuple[str, dict]:
    """The model step: the agent's own models on the machine, its default marked."""
    state = replace(state, model=None, model_hash=None, mode=None)
    name = esc(mach["name"])
    models = actions.models(mach, agent)
    if not models:
        text = f"{name} has not reported its models yet - try again in a minute"
        return text, {"inline_keyboard": [[
            {"text": "Retry", "callback_data": encode_ns(state, "")},
            {"text": "Cancel", "callback_data": encode_ns(state, "x")}]]}
    default = actions.default_model(mach, agent)
    rows = [[{"text": ui.short(_label(model), _MODEL_CHARS)
                      + (" (default)" if default and model.get("value") == default[0] else ""),
              "callback_data": encode_ns(
                  replace(state, model=i, model_hash=model_hash(model.get("value"))), "")}]
            for i, model in enumerate(models)]
    lead = "The models changed - pick the model again\n" if changed else ""
    return f"{lead}{name}: which model?", {"inline_keyboard": rows}


def _modes(mach: dict, agent: str, state: NsState) -> tuple[str, dict]:
    """The mode step, for an agent that does not keep `auto`: the modes it keeps."""
    state = replace(state, mode=None)
    name = esc(mach["name"])
    kept = actions.modes(mach, agent)
    if not kept:
        text = f"{name} has not reported {esc(actions.agent_label(agent))}'s modes yet"
        return text, {"inline_keyboard": [[
            {"text": "Retry", "callback_data": encode_ns(state, "")},
            {"text": "Cancel", "callback_data": encode_ns(state, "x")}]]}
    rows = [[{"text": MODE_LABELS.get(mode, mode),
              "callback_data": encode_ns(replace(state, mode=actions.MODES.index(mode)), "")}]
            for mode in kept]
    return f"{name}: which mode?", {"inline_keyboard": rows}


def _pin_card(mach: dict, agent: str, state: NsState) -> tuple[str, dict]:
    """The optional account step: pin the session to one account of the agent."""
    active = actions.active_account(mach, agent)
    names = {a["id"]: a for a in actions.accounts(mach, agent)}
    rows = []
    for n in _account_ids(mach, agent):
        label = ui.short(actions.account_name(names[n]), _ACCOUNT_CHARS) if names[n].get(
            "label") else ""
        rows.append([{"text": f"#{n}" + (f" {label}" if label else "")
                              + (" (active)" if active and n == active["id"] else ""),
                      "callback_data": encode_ns(replace(state, account=n), "")}])
    rows.append([{"text": "Back", "callback_data": encode_ns(state, "")}])
    text = f"{esc(mach['name'])}: pin to which account?"
    if agent == actions.CLAUDE:
        text += " A pinned session does not follow a Mac switch."
    return text, {"inline_keyboard": rows}


def _past_row(machine_id: int) -> list[dict]:
    return [{"text": "Continue a past dialog",
             "callback_data": encode_ns(NsState(machine_id, None, None, None, page=0), "")}]


def _past_list(name: str, machine_id: int, items: list, page: int) -> tuple[str, dict]:
    """The past dialogs that can be continued (those with a folder), a page of them."""
    usable = [i for i in items if i.get("cwd")]
    shown, page, pages = history.pages_of(usable, page)
    if not usable:
        lines = [f"{name}: no past dialog with a folder to continue."]
    else:
        first = page * history.PAGE + 1
        last = first + len(shown) - 1
        lines = [f"{name}: continue which past dialog? {first}-{last} of {len(usable)}"]
    rows = []
    for n, item in enumerate(shown, page * history.PAGE + 1):
        meta = [*history.agent_tag(item), esc(ui.short(history.folder(item), 60)),
                ui.ago(item.get("last_at"))]
        lines.append(f"{n}. {esc(ui.short(history.title(item), 60))} · " + " · ".join(meta))
        rows.append([{"text": ui.short(history.title(item), 32), "callback_data": encode_ns(
            NsState(machine_id, None, None, None,
                    history=nav.history_hash(item["agent_session_id"])), "")}])
    if pages > 1:
        rows.append(ui.pager(
            lambda p: encode_ns(NsState(machine_id, None, None, None, page=p), ""), page, pages))
    rows.append([{"text": "Back", "callback_data": encode_ns(
        NsState(machine_id, None, None, None), "")}])
    return "\n".join(lines), {"inline_keyboard": rows}


def _past_confirm(mach: dict, agent: str, state: NsState, item: dict, model: dict,
                  mode: str) -> tuple[str, dict]:
    own = item.get("account")  # a conversation of its own account runs on it, never another
    lines = [f"Machine: {esc(mach['name'])}", *_agent_lines(mach, agent),
             f"Account: #{own} - the conversation's" if own is not None
             else _account_line(mach, agent, state),
             f"Continues: {esc(ui.short(history.title(item), 60))}",
             f"Folder: {esc(item['cwd'])}", f"Model: {esc(_label(model))}",
             f"effort {actions.effort_for(model.get('efforts'))}, mode {mode}",
             "The draft is sent as the first message."]
    return "\n".join(lines), _confirm_keyboard(mach, agent, state, pinnable=own is None)


def _confirm_keyboard(mach: dict, agent: str, state: NsState, pinnable: bool = True) -> dict:
    """Start and Cancel; under them the one way to name an account (not for a conversation
    that has its own)."""
    rows = [[{"text": "Start", "callback_data": encode_ns(state, "go")},
             {"text": "Cancel", "callback_data": encode_ns(state, "x")}]]
    if not pinnable:
        return {"inline_keyboard": rows}
    if state.account is not None:
        rows.append([{"text": "Follow the Mac's account" if agent == actions.CLAUDE
                      else "Use the default account",
                      "callback_data": encode_ns(replace(state, account=None), "")}])
    elif len(_account_ids(mach, agent)) >= 2:
        rows.append([{"text": "Pin to account", "callback_data": encode_ns(state, "pin")}])
    return {"inline_keyboard": rows}


def _past_card(ctx, message_id: int, mach: dict, state: NsState,
               step: str) -> tuple[str, dict | None]:
    """The past-dialog list, or the card of the picked one (its model and mode steps, its
    confirm, its account step): all read the Mac's history, so the card shows a loading line
    first."""
    name = esc(mach["name"])
    ctx.tg.edit_message(ctx.chat_id, message_id, history.LOADING.format(name))
    result, items = history.fetch(ctx, mach["id"])
    if result != "ok":
        return history.failure_text(result, mach["name"]), {"inline_keyboard": [[
            {"text": "Retry", "callback_data": encode_ns(state, "")},
            {"text": "Back", "callback_data": encode_ns(NsState(mach["id"], None, None, None),
                                                        "")}]]}
    if state.page is not None:
        return _past_list(name, mach["id"], items, state.page)
    item = history.find(items, state.history)
    if item is None or not item.get("cwd"):
        text, markup = _past_list(name, mach["id"], items, 0)
        return f"{history.VANISHED} - pick again\n{text}", markup
    agent = history.agent_of(item)
    if (out := history.signed_out_text(mach, agent)) is not None:
        return _past_blocked(mach, out)
    if step == "pin":
        return _pin_card(mach, agent, state)
    model = _chosen(mach, agent, state)
    if model is None:
        return _models(mach, agent, state, changed=state.model is not None)
    mode = _mode(mach, agent, state)
    if mode is None:
        return _modes(mach, agent, state)
    return _past_confirm(mach, agent, state, item, model, mode)


def _past_blocked(mach: dict, text: str) -> tuple[str, dict]:
    """A past dialog whose agent cannot start: `text` and a way back to the list."""
    return text, {"inline_keyboard": [[{"text": "Back", "callback_data": encode_ns(
        NsState(mach["id"], None, None, None, page=0), "")}]]}


def _machines(ctx) -> list[dict]:
    return ctx.core.call("GET", "/api/machines").get("machines") or []


# --- handlers --------------------------------------------------------------------------------


def handle_draft(ctx, message) -> None:
    """A plain owner message: open the card for it."""
    if ui.saves_default(message.get("text") or ""):
        ctx.tg.send_message(ctx.chat_id, ui.USE_MODEL_CHIP, reply_to=message["message_id"])
        return
    try:
        machines = _machines(ctx)
    except (CoreDown, CoreRefused):
        ctx.tg.send_message(ctx.chat_id, f"{ui.CORE_DOWN} - nothing started",
                            reply_to=message["message_id"])
        return
    online = [m for m in machines if ui.reachable(m)]
    if not online:
        ctx.tg.send_message(ctx.chat_id, f"{ui.unreachable_text(machines)} - nothing started",
                            reply_to=message["message_id"])
        return
    state = NsState(online[0]["id"] if len(online) == 1 else None, None, None, None)
    text, markup = _card(ctx, machines, state, message.get("text") or "")
    ctx.tg.send_message(ctx.chat_id, text, reply_markup=markup, reply_to=message["message_id"])


def handle_ns_callback(ctx, callback) -> None:
    tg = ctx.tg
    try:
        state, step = decode_ns(callback.get("data") or "")
    except ValueError:
        tg.answer_callback(callback["id"], "Expired - send the prompt again")
        return
    card = callback["message"]
    draft = (card.get("reply_to_message") or {}).get("text")
    if draft is None:
        tg.answer_callback(callback["id"], "This message is too old - send the prompt again")
        return
    key = (ctx.chat_id, card["message_id"])
    if step == "x":
        if key in _started:  # Start was tapped first: the card must not say nothing started
            tg.answer_callback(callback["id"], "Already started")
            return
        tg.answer_callback(callback["id"])
        tg.edit_message(ctx.chat_id, card["message_id"], "Cancelled - nothing started")
        return
    if step == "go":
        if key in _started:
            tg.answer_callback(callback["id"], "Already started")
            return
        _started.add(key)
        tg.answer_callback(callback["id"])
        tg.edit_message(ctx.chat_id, card["message_id"], "Starting...")
        _start(ctx, key, state, draft)
        return
    tg.answer_callback(callback["id"])
    try:
        machines = _machines(ctx)
    except (CoreDown, CoreRefused):
        tg.edit_message(ctx.chat_id, card["message_id"], f"{ui.CORE_DOWN} - nothing started")
        return
    mach = next((m for m in machines if m["id"] == state.machine and ui.reachable(m)), None)
    past = state.page is not None or state.history is not None
    if past and mach is not None:
        text, markup = _past_card(ctx, card["message_id"], mach, state, step)
    elif step == "pin" and mach is not None and (agent := _agent(mach, state)) is not None:
        text, markup = _pin_card(mach, agent, state)
    else:
        text, markup = _card(ctx, machines, state, draft)
    tg.edit_message(ctx.chat_id, card["message_id"], text, reply_markup=markup)


def _start(ctx, key, state: NsState, draft: str) -> None:
    tg, message_id = ctx.tg, key[1]
    past = state.history is not None
    if state.model is None or (not past and (state.folder is None or state.folder_hash is None)):
        tg.edit_message(ctx.chat_id, message_id, "Not started: the form is incomplete")
        return
    try:
        machines = _machines(ctx)
    except CoreRefused as err:
        tg.edit_message(ctx.chat_id, message_id, f"Not started: {esc(err.detail)}")
        return
    except CoreDown:
        tg.edit_message(ctx.chat_id, message_id, f"Not started: {ui.CORE_DOWN}")
        return
    mach = next((m for m in machines if m["id"] == state.machine and ui.reachable(m)), None)
    if mach is None:
        picked = next((m for m in machines if m["id"] == state.machine), None)
        tg.edit_message(ctx.chat_id, message_id,
                        f"Not started: {ui.unreachable_text(machines, picked)}")
        return
    if past:
        _start_past(ctx, key, mach, state, draft)
        return
    agent = _agent(mach, state)
    if agent is None:  # the machine's agents moved since the card was drawn
        _started.discard(key)
        text, markup = _agents(mach, state, changed=True)
        tg.edit_message(ctx.chat_id, message_id, text, reply_markup=markup)
        return
    found = _resolved(mach, agent, state)
    if found is None:
        _started.discard(key)
        _ask_again(ctx, message_id, mach, agent, state)
        return
    model, mode = found
    folders = (mach.get("recent_folders") or [])[:_FOLDERS_SHOWN]
    if state.folder >= len(folders) or folder_hash(folders[state.folder]) != state.folder_hash:
        _started.discard(key)  # the card's new Start must work
        moved = replace(state, folder=None, folder_hash=None)
        text, markup = _card(ctx, machines, moved, draft)
        tg.edit_message(ctx.chat_id, message_id,
                        "The recent folders changed - pick the folder again\n" + text,
                        reply_markup=markup)
        return
    body = _body(mach, agent, state, model, mode, folders[state.folder], draft)
    _post(ctx, message_id, mach, body)


def _resolved(mach: dict, agent: str, state: NsState) -> tuple[dict, str] | None:
    """The model and the mode the state names for `agent` now; None when either is unset or
    no longer on the machine's lists."""
    model = _chosen(mach, agent, state)
    mode = _mode(mach, agent, state)
    return None if model is None or mode is None else (model, mode)


def _ask_again(ctx, message_id: int, mach: dict, agent: str, state: NsState) -> None:
    """Show the step whose answer is gone from the machine's lists: the model, else the mode."""
    if _chosen(mach, agent, state) is None:  # the machine's models moved since the card was drawn
        text, markup = _models(mach, agent, state, changed=True)
    else:
        text, markup = _modes(mach, agent, state)
    ctx.tg.edit_message(ctx.chat_id, message_id, text, reply_markup=markup)


def _body(mach: dict, agent: str, state: NsState, model: dict, mode: str, cwd: str,
          draft: str) -> dict:
    """The POST /api/sessions body; `account` only when the owner pinned one."""
    body = {"machine_id": mach["id"], "agent": agent, "cwd": cwd, "model": model["value"],
            "effort": actions.effort_for(model.get("efforts")), "permission_mode": mode,
            "prompt": draft, "title": None}
    if state.account is not None:
        body["account"] = state.account
    return body


def _start_past(ctx, key, mach: dict, state: NsState, draft: str) -> None:
    """Start of a past dialog: read the history again and find the conversation by its hash
    (the list may have moved since the card was drawn), then POST with `resume_from`."""
    tg, message_id = ctx.tg, key[1]
    result, items = history.fetch(ctx, mach["id"])
    if result != "ok":
        _started.discard(key)  # nothing was posted: the card's Start must work again
        tg.edit_message(ctx.chat_id, message_id,
                        f"Not started: {history.failure_text(result, mach['name'])}",
                        reply_markup={"inline_keyboard": [[
                            {"text": "Start", "callback_data": encode_ns(state, "go")},
                            {"text": "Cancel", "callback_data": encode_ns(state, "x")}]]})
        return
    item = history.find(items, state.history)
    if item is None or not item.get("cwd"):
        _started.discard(key)
        text, markup = _past_list(esc(mach["name"]), mach["id"], items, 0)
        tg.edit_message(ctx.chat_id, message_id, f"{history.VANISHED} - pick again\n{text}",
                        reply_markup=markup)
        return
    agent = history.agent_of(item)
    if (out := history.signed_out_text(mach, agent)) is not None:
        _started.discard(key)
        text, markup = _past_blocked(mach, out)
        tg.edit_message(ctx.chat_id, message_id, f"Not started: {text}", reply_markup=markup)
        return
    found = _resolved(mach, agent, state)
    if found is None:
        _started.discard(key)
        _ask_again(ctx, message_id, mach, agent, state)
        return
    model, mode = found
    try:
        running = history.running_as(history.live_sessions(ctx, mach["id"]),
                                     item["agent_session_id"])
    except (CoreDown, CoreRefused):
        tg.edit_message(ctx.chat_id, message_id, f"Not started: {ui.CORE_DOWN}")
        return
    if running is not None:  # a second agent on one conversation would fork it
        tg.edit_message(ctx.chat_id, message_id,
                        f"Not started: that conversation is running as cs-{running['id']}",
                        reply_markup={"inline_keyboard": [[{
                            "text": "Details",
                            "callback_data": nav.card(running["id"], nav.back_home())}]]})
        return
    body = {**_body(mach, agent, state, model, mode, item["cwd"], draft),
            "resume_from": item["agent_session_id"]}
    if item.get("account") is not None:  # the conversation lives under its own account
        body["account"] = item["account"]
    _post(ctx, message_id, mach, body,
          f" - continuing {esc(ui.short(history.title(item), 60))}")


def _post(ctx, message_id: int, mach: dict, body: dict, suffix: str = "") -> None:
    tg = ctx.tg
    try:
        created = ctx.core.call("POST", "/api/sessions", body)
    except CoreRefused as err:
        tg.edit_message(ctx.chat_id, message_id, f"Not started: {esc(err.detail)}")
        return
    except CoreDown:  # the POST may have landed: the card must not say it did not
        tg.edit_message(ctx.chat_id, message_id, "May not have started - check /sessions")
        return
    session_id = created["session_id"]
    markup = history.started_markup(ctx, session_id)
    topic_id = _session_topic(ctx, session_id, mach["name"])
    link = topics.url(ctx.bot_username, topic_id) if topic_id is not None else None
    if link is not None and ctx.topic_id is None:  # the card sits outside the session's topic
        markup["inline_keyboard"].append([ui.url_button("Open topic", link)])
    tg.edit_message(ctx.chat_id, message_id,
                    f"Started cs-{session_id} on {esc(mach['name'])}{suffix}",
                    reply_markup=markup)


def _session_topic(ctx, session_id: int, machine_name: str) -> int | None:
    """The topic of a session just started, with topic mode on: the topic its card is in, bound
    to it; else one made for it, with a first line to type under. None with topic mode off, or
    when core or Telegram refuse - the session's first notice makes its topic then."""
    if not ctx.topics:
        return None
    try:
        if ctx.topic_id is not None:
            # the first binding wins: a topic already bound to another session stays its
            return ctx.core.bind_topic(ctx.chat_id, session_id,
                                       ctx.topic_id)["message_thread_id"]
        raw = unwrap(ctx.tg)
        topic_id = topics.ensure(ctx.core, raw, ctx.chat_id, session_id)
        raw.send_message(ctx.chat_id, f"cs-{session_id} started on {esc(machine_name)}",
                         message_thread_id=topic_id)
        return topic_id
    except (CoreDown, CoreRefused, *ui._TG_ERRORS) as err:
        log.warning("new session topic failed: %s", type(err).__name__)
        return None
