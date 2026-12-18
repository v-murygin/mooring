"""actions.py - the core calls a screen press or a prompt reply acts with.

Each returns `(ok, text)`: `text` is what the owner reads (a toast or a reply line), plain
and at most 200 characters - escape it before it goes into an HTML message. A refusal
carries core's own detail; an unreachable core says nothing was done. The double-tap guard
is the caller's (`ui.once`): these post every time they are called.

The helpers read a machine's `agents` and `accounts`, as its heartbeat reports them.
"""

from .core import CoreDown, CoreRefused
from .ui import CORE_DOWN, TOAST_CHARS, short

CLAUDE = "claude"
# What the owner reads for an agent; any other name is shown as the Mac reports it.
AGENT_LABELS = {"claude": "Claude", "codex": "Codex", "hermes": "Hermes", "agy": "Antigravity",
                "opencode": "OpenCode"}
# Mooring's modes in a fixed order: a callback carries a mode's place in it.
MODES = ("ask", "auto_edit", "plan", "auto", "allowed_only", "full")
# The mode the short form starts with; an agent that does not keep it lets the owner pick.
START_MODE = "auto"
# What a resume without a chosen mode uses, the first of these the agent keeps.
RESUME_MODES = (START_MODE, "auto_edit")
# The efforts in the order of their strength.
EFFORT_ORDER = ("low", "medium", "high", "xhigh", "max")
DEFAULT_EFFORT = "high"


def agent_label(agent: str, entry: dict | None = None) -> str:
    """An agent's name for the owner: the label its Mac reported for an agent the owner added
    there, else Mooring's own, else its id."""
    return (entry or {}).get("label") or AGENT_LABELS.get(agent, agent)


def is_off(entry: dict | None) -> bool:
    """Turned off on its Mac by the owner: no new session of it starts there."""
    return entry is not None and entry.get("enabled") is False


def agent_entry(machine: dict, agent: str) -> dict | None:
    """The machine's `agents` entry of `agent`; None when the Mac has not reported it."""
    return next((e for e in machine.get("agents") or [] if e.get("agent") == agent), None)


def signed_in_agents(machine: dict) -> list[dict]:
    """The machine's agents that are on, signed in and new enough, in the order the Mac reports
    them."""
    return [e for e in machine.get("agents") or []
            if e.get("signed_in") and not e.get("below_min") and not is_off(e)]


def models(machine: dict, agent: str) -> list[dict]:
    """The `[{value, label, efforts}]` the machine reports for `agent`; empty when it has not
    reported them."""
    return (agent_entry(machine, agent) or {}).get("models") or []


def modes(machine: dict, agent: str) -> list[str]:
    """The Mooring modes `agent` keeps on the machine, in the order of `MODES`."""
    kept = (agent_entry(machine, agent) or {}).get("modes") or []
    return [mode for mode in MODES if mode in kept]


def start_mode(kept: list[str]) -> str | None:
    """The mode a start uses without a choice: `auto`; None when the agent does not keep it
    and the owner picks."""
    return START_MODE if START_MODE in kept else None


def default_mode(kept: list[str]) -> str:
    """The mode a resume without a chosen one uses: `auto`, else `auto_edit`, else the first
    one kept."""
    return next((mode for mode in RESUME_MODES if mode in kept),
                kept[0] if kept else "ask")


def accounts(machine: dict, agent: str) -> list[dict]:
    """The `[{agent, id, label, active, signed_in, usage}]` of `agent` on the machine."""
    return [a for a in machine.get("accounts") or [] if a.get("agent") == agent]


def active_account(machine: dict, agent: str) -> dict | None:
    """The account a session of `agent` without an `account` runs on."""
    return next((a for a in accounts(machine, agent) if a.get("active")), None)


def account_name(account: dict) -> str:
    """An account as the owner calls it: its label (an email as its local part), else
    `account <id>`."""
    label = (account.get("label") or "").partition("@")[0].strip()
    return label or f"account {account.get('id')}"


def effort_for(efforts: list[str] | None) -> str:
    """The effort a start or resume uses for a model that offers `efforts`: `high`, or the
    strongest one below it when `high` is not offered, else the first one listed (every one
    is stronger). A model with no efforts gets `high`; the agent leaves it off."""
    if not efforts:
        return DEFAULT_EFFORT
    cap = EFFORT_ORDER.index(DEFAULT_EFFORT)
    allowed = [e for e in efforts if e in EFFORT_ORDER and EFFORT_ORDER.index(e) <= cap]
    return max(allowed, key=EFFORT_ORDER.index) if allowed else efforts[0]


def default_model(machine: dict, agent: str) -> tuple[str, str] | None:
    """The machine's default model of `agent` and its effort, or None when it reports none."""
    entry = agent_entry(machine, agent)
    if not entry or not entry.get("default_model"):
        return None
    found = next((m for m in entry.get("models") or []
                  if m.get("value") == entry["default_model"]), None)
    return entry["default_model"], effort_for(found.get("efforts") if found else None)


def _post(ctx, path: str, body: dict, sent: str, not_done: str) -> tuple[bool, str]:
    try:
        ctx.core.call("POST", path, body)
    except CoreRefused as err:
        return False, short(err.detail, TOAST_CHARS)
    except CoreDown:
        return False, f"{CORE_DOWN} - {not_done}"
    return True, sent


def stop(ctx, s: int) -> tuple[bool, str]:
    return _post(ctx, f"/api/sessions/{s}/stop", {}, "Stop sent", "not stopped")


def archive(ctx, s: int, undo: bool = False) -> tuple[bool, str]:
    """Hide an ended session from the lists, or bring it back (`undo`)."""
    if undo:
        return _post(ctx, f"/api/sessions/{s}/unarchive", {}, "Unarchived", "not unarchived")
    return _post(ctx, f"/api/sessions/{s}/archive", {}, "Archived", "not archived")


def resume(ctx, s: int, message: str | None = None, model: str | None = None,
           effort: str = DEFAULT_EFFORT, account: int | None = None,
           mode: str = "auto") -> tuple[bool, str]:
    """`model` for a session with none of its own (external, `wm run`): core refuses such a
    resume without a model, effort and permission mode; the mode is the short form's. `account`
    pins the resumed session to that account; without it core keeps the session's own pin."""
    body = {} if message is None else {"message": message}
    if model is not None:
        body.update(model=model, effort=effort, permission_mode=mode)
    if account is not None:
        body["account"] = account
    return _post(ctx, f"/api/sessions/{s}/resume", body, "Resume sent", "not resumed")


def handoff(ctx, row: dict) -> tuple[bool, str]:
    """Continue the session `row` on its Mac: now when it is idle, else once its turn ends
    (core answers `pending`). Core's refusal is the text as it is."""
    try:
        answer = ctx.core.call("POST", f"/api/sessions/{row['id']}/handoff", {})
    except CoreRefused as err:
        return False, short(err.detail, TOAST_CHARS)
    except CoreDown:
        return False, f"{CORE_DOWN} - not continued"
    mac = row.get("machine_name") or "the Mac"
    when = "after this turn" if (answer or {}).get("pending") else "now"
    return True, short(f"Continues on {mac} {when}", TOAST_CHARS)


def resume_session(ctx, row: dict, message: str | None = None,
                   account: int | None = None) -> tuple[bool, str]:
    """Resume the session `row` (a session as core serves it). A row with no model, effort or
    mode of its own, ended or hand-started and idle (Continue in panel), takes its machine's
    default model."""
    s = row["id"]
    own = all(row.get(key) for key in ("model", "effort", "permission_mode"))
    idle_external = row.get("origin") == "external" and row.get("state") == "idle"
    if own or (row.get("state") != "ended" and not idle_external):
        return resume(ctx, s, message, account=account)
    try:
        machines = ctx.core.call("GET", "/api/machines").get("machines") or []
    except CoreRefused as err:
        return False, short(err.detail, TOAST_CHARS)
    except CoreDown:
        return False, f"{CORE_DOWN} - not resumed"
    machine = next((m for m in machines if m.get("id") == row.get("machine_id")), {})
    agent = row["agent"]
    picked = default_model(machine, agent)
    if picked is None:
        name = machine.get("name") or row.get("machine_name") or "The machine"
        return False, short(f"{name} has not reported its models - not resumed", TOAST_CHARS)
    return resume(ctx, s, message, picked[0], picked[1], account,
                  default_mode(modes(machine, agent)))


def watchdog(ctx, mid: int, command: str, machine_name: str,
             tag: str | None = None) -> tuple[bool, str]:
    """`command` is the watchdog's word (`restart`, `start`, `stop`, `update` with `tag`)."""
    body = {"command": command} if tag is None else {"command": command, "tag": tag}
    sent = short(f"Sent - {machine_name}'s watchdog picks it up shortly", TOAST_CHARS)
    return _post(ctx, f"/api/machines/{mid}/watchdog/commands", body, sent, "not sent")
