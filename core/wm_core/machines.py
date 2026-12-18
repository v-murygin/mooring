"""Machines: pairing, the machine token, heartbeats and the machine routes."""

import hashlib
import logging
import re
import secrets
from datetime import UTC, datetime, timedelta

from psycopg.types.json import Jsonb

from . import auth, http, prs, remote, sessions, states

log = logging.getLogger("wm-core")

PAIR_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
PAIR_CODE_LEN = 8
PAIR_TTL_SECONDS = 600
ONLINE_SECONDS = 60
# The first agent with fork, worktree and worktree_remove.
AGENT_FEATURES_VERSION = "0.4.0"
# The first agent that cuts a fork at a chosen prompt (`fork_at`).
FORK_AT_VERSION = "0.8.0"

NAME_MAX = 100
ID_MAX = 2**31 - 1
LABEL_MAX = 200
# The usage windows an account keeps, each `{pct, resetsAt}`.
_USAGE_KEYS = ("fiveHour", "sevenDay")
# The capability flags an `agents` entry may carry; each is a boolean, and a flag an entry leaves
# out reads as false.
CAPABILITY_FLAGS = (
    "live_mode", "live_model", "live_effort", "questions", "plan_mode", "resume", "fork",
    "fork_at", "chosen_session_id", "gates_commands", "usage_windows", "slash_commands",
    "continue_on_mac",
)
_SERIALIZED = (
    "id", "name", "state", "hostname", "has_watchdog", "agent_version", "cswap_version",
    "boot_time", "roots", "recent_folders", "accounts", "created_at", "pair_expires_at",
    "last_seen_at", "power", "agents",
)
# The only power keys a heartbeat may store, and the values each takes.
POWER_KEYS = {"lid": ("open", "closed", None), "sleep_disabled": (True, False, None),
              "dark_wake": (True, False, None)}
_PAIR_REFUSED = "Pair code not valid"
_VIEWER = re.compile(r"[0-9a-f]{32}")


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def machine_for_token(conn, token: str) -> int | None:
    digest = hashlib.sha256(token.encode()).hexdigest()
    row = conn.execute(
        "SELECT id FROM machines WHERE token_sha256 = %s AND state = 'active'", (digest,)
    ).fetchone()
    return row["id"] if row else None


def mint_pair_code() -> str:
    return "".join(secrets.choice(PAIR_ALPHABET) for _ in range(PAIR_CODE_LEN))


def normalize_code(raw: str) -> str:
    return re.sub(r"[\s-]", "", raw.upper())


def arm(conn, name: str, now: datetime, *, pair_code_sha256: str | None,
        pair_expires_at: datetime | None) -> dict:
    """A `pairing` row of this name with the given code hash and expiry. A `pairing` or
    `removed` row of the same name is re-armed (same id, so its sessions stay attached) with
    everything its last agent reported cleared, so it reads as never heard from until its
    first heartbeat; an `active` one is 409."""
    # INSERT first: two racing creates of a new name must not both pass a SELECT.
    created = conn.execute(
        "INSERT INTO machines (name, state, pair_code_sha256, pair_expires_at) "
        "VALUES (%s, 'pairing', %s, %s) ON CONFLICT (name) DO NOTHING RETURNING id",
        (name, pair_code_sha256, pair_expires_at),
    ).fetchone()
    if created is None:
        # Join requests are locked before the machine row, in the order a poll takes them.
        known = conn.execute("SELECT id FROM machines WHERE name = %s", (name,)).fetchone()
        end_join_claims(conn, known["id"], now)
        existing = conn.execute(
            "SELECT id, state FROM machines WHERE name = %s FOR UPDATE", (name,)
        ).fetchone()
        if existing["state"] == "active":
            raise http.HttpError(409, "A paired machine already has this name")
        created = conn.execute(
            "UPDATE machines SET state = 'pairing', pair_code_sha256 = %s, pair_expires_at = %s, "
            "token_sha256 = NULL, has_watchdog = false, last_seen_at = NULL, boot_time = NULL, "
            "hostname = NULL, agent_version = NULL, cswap_version = NULL, roots = DEFAULT, "
            "accounts = DEFAULT, agents = NULL, recent_folders = DEFAULT WHERE id = %s "
            "RETURNING id",
            (pair_code_sha256, pair_expires_at, existing["id"]),
        ).fetchone()
    return {"machine_id": created["id"]}


def end_join_claims(conn, machine_id: int, now: datetime) -> None:
    """A connect request approved for this id can no longer claim it: the id is re-armed or
    removed, so a token minted from the old request would go to whoever asked back then."""
    conn.execute(
        "UPDATE join_requests SET claim_until = LEAST(claim_until, %s) "
        "WHERE machine_id = %s AND state IN ('approved', 'claimed')",
        (now, machine_id),
    )


def create_machine(conn, name: str, now: datetime) -> dict:
    """A `pairing` row with a fresh code, armed as `arm` does."""
    code = mint_pair_code()
    expires_at = now + timedelta(seconds=PAIR_TTL_SECONDS)
    armed = arm(conn, name, now, pair_code_sha256=_sha256(code), pair_expires_at=expires_at)
    return {"machine_id": armed["machine_id"], "code": code, "expires_at": expires_at}


def pair(conn, code: str, hostname: str, agent_version: str, now: datetime) -> dict | None:
    """`{machine_id, token}` once per code, else None. One UPDATE, so two racing calls
    with the same code cannot both win."""
    code = normalize_code(code)
    if len(code) != PAIR_CODE_LEN or not set(code) <= set(PAIR_ALPHABET):
        return None
    token = secrets.token_urlsafe(32)
    row = conn.execute(
        "UPDATE machines SET state = 'active', token_sha256 = %(tok)s, pair_code_sha256 = NULL, "
        "pair_expires_at = NULL, hostname = %(host)s, agent_version = %(ver)s "
        "WHERE pair_code_sha256 = %(code)s AND state = 'pairing' AND pair_expires_at > %(now)s "
        "RETURNING id",
        {"tok": _sha256(token), "host": hostname, "ver": agent_version,
         "code": _sha256(code), "now": now},
    ).fetchone()
    return {"machine_id": row["id"], "token": token} if row else None


def rename(conn, machine_id: int, name: str) -> bool:
    """False for an unknown or removed machine; 409 when another row has the name."""
    taken = conn.execute(
        "SELECT 1 FROM machines WHERE name = %s AND id <> %s", (name, machine_id)
    ).fetchone()
    if taken:
        raise http.HttpError(409, "Another machine already has this name")
    row = conn.execute(
        "UPDATE machines SET name = %s WHERE id = %s AND state <> 'removed' RETURNING id",
        (name, machine_id),
    ).fetchone()
    return row is not None


def remove(conn, machine_id: int, now: datetime) -> bool:
    """Revoke the token and any connect-request claim at once; the sessions stay as
    history."""
    # Join requests are locked before the machine row, in the order a poll takes them.
    end_join_claims(conn, machine_id, now)
    row = conn.execute(
        "UPDATE machines SET state = 'removed', token_sha256 = NULL, pair_code_sha256 = NULL "
        "WHERE id = %s AND state <> 'removed' RETURNING id",
        (machine_id,),
    ).fetchone()
    return row is not None


def _require(body: dict, key: str, kind, what: str, *, nullable: bool = False):
    if key not in body:
        raise http.HttpError(400, f"{key} is required")
    value = body[key]
    if value is None and nullable:
        return None
    if isinstance(value, bool) and kind is not bool or not isinstance(value, kind):
        raise http.HttpError(400, f"{key} must be {what}")
    return value


def _string_list(value, key: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise http.HttpError(400, f"{key} must be a list of strings")
    return value


def _accounts(value) -> list[dict]:
    """The heartbeat's `accounts` as stored and served: one list for every agent, each entry
    `{agent, id, label, active, signed_in, usage}` and nothing else. An `id` is an integer from
    1 and names one account of its agent; at most one account of an agent is `active`."""
    if not isinstance(value, list) or not all(isinstance(a, dict) for a in value):
        raise http.HttpError(400, "accounts must be a list of objects")
    out, seen, active = [], set(), set()
    for entry in value:
        found = _account(entry)
        key = (found["agent"], found["id"])
        if key in seen:
            raise http.HttpError(400, f"accounts lists {key[0]} account {key[1]} twice")
        seen.add(key)
        if found["active"]:
            if found["agent"] in active:
                raise http.HttpError(400, f"accounts has two active {found['agent']} accounts")
            active.add(found["agent"])
        out.append(found)
    return out


def _account(entry: dict) -> dict:
    name = entry.get("agent")
    if not isinstance(name, str) or not states.AGENT_RX.fullmatch(name):
        raise http.HttpError(400, "accounts[].agent must be an agent name")
    number = entry.get("id")
    if not sessions.is_int(number) or not 1 <= number <= ID_MAX:
        raise http.HttpError(400, "accounts[].id must be an integer >= 1")
    label = entry.get("label")
    if not isinstance(label, str) or len(label) > LABEL_MAX:
        raise http.HttpError(400, f"accounts[].label must be a string of at most {LABEL_MAX}")
    for key in ("active", "signed_in"):
        if not isinstance(entry.get(key), bool):
            raise http.HttpError(400, f"accounts[].{key} must be a boolean")
    return {"agent": name, "id": number, "label": label, "active": entry["active"],
            "signed_in": entry["signed_in"], "usage": _usage(entry.get("usage"))}


def _usage(value) -> dict | None:
    """An account's usage: null, or `fiveHour` and `sevenDay`, each null or `{pct, resetsAt}`
    (`pct` a number or null, `resetsAt` a string or null); any other key is refused."""
    if value is None:
        return None
    if not isinstance(value, dict) or not set(value) <= set(_USAGE_KEYS):
        raise http.HttpError(400, "accounts[].usage must be null or hold fiveHour and sevenDay")
    for window in value.values():
        if window is None:
            continue
        pct = window.get("pct") if isinstance(window, dict) else None
        if (not isinstance(window, dict) or set(window) != {"pct", "resetsAt"}
                or isinstance(pct, bool) or not (pct is None or isinstance(pct, int | float))
                or not (window["resetsAt"] is None or isinstance(window["resetsAt"], str))):
            raise http.HttpError(400, "accounts[].usage windows must be null or {pct, resetsAt}")
    return value


def _agents(value) -> list[dict]:
    """The heartbeat's `agents` as stored and served: each entry keeps `agent`, `version`,
    `signed_in`, `models` (`value`, `label`, `efforts`), `default_model`, `modes` (Mooring mode
    names), `capabilities` (known flags to booleans), `min_version` (the first version Mooring
    runs, or null) and `below_min` (whether the installed version is older), and nothing else."""
    if not isinstance(value, list) or not all(isinstance(a, dict) for a in value):
        raise http.HttpError(400, "agents must be a list of objects")
    out = [_agent(a) for a in value]
    names = [a["agent"] for a in out]
    if len(set(names)) != len(names):
        raise http.HttpError(400, "agents lists an agent twice")
    return out


def _agent(entry: dict) -> dict:
    name = entry.get("agent")
    if not isinstance(name, str) or not states.AGENT_RX.fullmatch(name):
        raise http.HttpError(400, "agents[].agent must be an agent name")
    for key, kind in (("version", str), ("signed_in", bool), ("default_model", str),
                      ("min_version", str), ("below_min", bool)):
        if entry.get(key) is not None and not isinstance(entry[key], kind):
            raise http.HttpError(400, f"agents[].{key} must be a {kind.__name__} or null")
    models = entry.get("models")
    if not isinstance(models, list) or not all(isinstance(m, dict) for m in models):
        raise http.HttpError(400, "agents[].models must be a list of objects")
    out = {
        "agent": name, "version": entry.get("version"), "signed_in": entry.get("signed_in"),
        "models": [_model(m) for m in models], "default_model": entry.get("default_model"),
        "modes": _modes(entry.get("modes")),
        "capabilities": _capabilities(entry.get("capabilities")),
        "min_version": entry.get("min_version"),
        "below_min": entry.get("below_min") is True and entry.get("min_version") is not None,
    }
    if "auto_switch" in entry:
        out["auto_switch"] = _auto_switch(entry["auto_switch"])
    # off on the Mac (`disabled_agents`): no new session of it starts there
    out["enabled"] = entry.get("enabled") is not False
    if entry.get("custom") is True:
        label = entry.get("label")
        if not isinstance(label, str) or not label.strip() or len(label) > 40:
            raise http.HttpError(400, "agents[].label must be text of at most 40 characters")
        out["custom"] = True
        out["label"] = label
    return out


def _auto_switch(value) -> dict:
    """Claude's automatic account switch on the Mac (cswap's auto mode): `{running}`, whether the
    engine is on and alive. An agent without such a switch leaves the key out."""
    if not isinstance(value, dict) or set(value) != {"running"} \
            or not isinstance(value["running"], bool):
        raise http.HttpError(400, "agents[].auto_switch must be {running: boolean}")
    return {"running": value["running"]}


def _modes(value) -> list[str]:
    if (not isinstance(value, list) or not all(m in states.PERMISSION_MODES for m in value)
            or len(set(value)) != len(value)):
        raise http.HttpError(
            400, f"agents[].modes must list each of {', '.join(states.PERMISSION_MODES)} once")
    return value


def _capabilities(value) -> dict:
    if not isinstance(value, dict):
        raise http.HttpError(400, "agents[].capabilities must be an object")
    for flag, on in value.items():
        if flag not in CAPABILITY_FLAGS or not isinstance(on, bool):
            raise http.HttpError(
                400, f"agents[].capabilities holds booleans for {', '.join(CAPABILITY_FLAGS)}")
    return dict(value)


def _model(model: dict) -> dict:
    value, label = model.get("value"), model.get("label")
    if not isinstance(value, str) or not value:
        raise http.HttpError(400, "agents[].models[].value must be a non-empty string")
    if not isinstance(label, str):
        raise http.HttpError(400, "agents[].models[].label must be a string")
    efforts = model.get("efforts")
    if not isinstance(efforts, list) or not all(isinstance(e, str) for e in efforts):
        raise http.HttpError(400, "agents[].models[].efforts must be a list of strings")
    return {"value": value, "label": label, "efforts": efforts}


def agent_entry(agents: list | None, agent: str) -> dict | None:
    """The entry the Mac reported for `agent`, or None."""
    return next((a for a in agents or [] if a["agent"] == agent), None)


def can(entry: dict, flag: str) -> bool:
    """Whether the reported agent has the capability `flag`; a flag it leaves out is false."""
    return (entry.get("capabilities") or {}).get(flag) is True


def check_catalog(agents: list | None, machine_name: str, agent: str, model: str,
                  effort: str, mode: str, *, new: bool = True) -> dict:
    """Refuse a start the Mac's own report does not allow, and return the agent's entry: 409
    `agent_not_reported` when it lists no entry for `agent`, 409 `agent_off` when the owner turned
    it off on that Mac and the start opens a new session (`new`; a resume of an existing row is
    allowed), 400 `unknown_model` for a model
    outside that entry, 400 `bad_effort` for an effort outside the model's (Mooring's levels when
    the model names none), 400 `bad_mode` for a mode outside the entry's `modes`."""
    entry = agent_entry(agents, agent)
    if entry is None:
        raise http.HttpError(409, f"agent_not_reported: {machine_name} has not reported {agent}")
    if new and entry.get("enabled") is False:
        raise http.HttpError(409, f"agent_off: {entry.get('label') or agent} is off on "
                                  f"{machine_name}")
    found = next((m for m in entry["models"] if m["value"] == model), None)
    if found is None:
        raise http.HttpError(400, f"unknown_model: {machine_name} does not offer {model} "
                                  f"for {agent}")
    if effort not in (found["efforts"] or states.EFFORTS):
        raise http.HttpError(400, f"bad_effort: {model} on {machine_name} does not take {effort}")
    if mode not in entry.get("modes", ()):
        raise http.HttpError(400, f"bad_mode: {agent} on {machine_name} does not offer {mode}")
    return entry


def account_list(stored) -> list:
    """The stored `accounts` as a list: anything else (null, an object) is empty."""
    return stored if isinstance(stored, list) else []


def check_account(accounts: list | None, machine_name: str, agent: str, account) -> None:
    """400 `unknown_account` unless `account` is null or an account of `agent` that the Mac
    reported."""
    if account is None:
        return
    if not any(a["agent"] == agent and a["id"] == account for a in account_list(accounts)):
        raise http.HttpError(
            400, f"unknown_account: {machine_name} has no {agent} account {account}")


def _power(value) -> dict | None:
    """The heartbeat's `power` object, keys and values checked; None when the agent could not
    read it."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise http.HttpError(400, "power must be an object or null")
    out = {}
    for key, allowed in POWER_KEYS.items():
        item = value.get(key)
        if not any(item is a if isinstance(a, bool) or a is None else item == a for a in allowed):
            raise http.HttpError(400, f"power.{key} is not valid")
        out[key] = item
    return out


def record_heartbeat(conn, machine_id: int, body: dict, now: datetime) -> str:
    """Store one heartbeat; the machine's current name."""
    http.refuse_nul(body)
    agent_version = _require(body, "agent_version", str, "a string")
    cswap_version = _require(body, "cswap_version", str, "a string or null", nullable=True)
    _require(body, "pid", int, "an integer")
    raw_boot = _require(body, "boot_time", str, "an ISO time")
    try:
        boot_time = datetime.fromisoformat(raw_boot)
    except ValueError:
        raise http.HttpError(400, "boot_time must be an ISO time") from None
    if boot_time.tzinfo is None:
        raise http.HttpError(400, "boot_time must carry a time zone")
    roots = _string_list(_require(body, "roots", list, "a list"), "roots")
    snapshot = _require(body, "sessions", list, "a list or null", nullable=True)
    if snapshot is not None and not all(isinstance(s, dict) for s in snapshot):
        raise http.HttpError(400, "sessions must be a list of objects")
    sets = [
        "agent_version = %(agent)s", "cswap_version = %(cswap)s", "boot_time = %(boot)s",
        "roots = %(roots)s", "last_seen_at = %(now)s",
    ]
    params = {"agent": agent_version, "cswap": cswap_version, "boot": boot_time,
              "roots": Jsonb(roots), "now": now, "id": machine_id}
    if "accounts" in body:
        sets.append("accounts = %(accounts)s")
        params["accounts"] = Jsonb(_accounts(body["accounts"]))
    if "agents" in body:
        sets.append("agents = %(agents)s")
        params["agents"] = Jsonb(_agents(body["agents"]))
    if "power" in body:
        sets.append("power = %(power)s")
        power = _power(body["power"])
        params["power"] = None if power is None else Jsonb(power)
    if "recent_folders" in body:
        folders = _string_list(body["recent_folders"], "recent_folders")
        sets.append("recent_folders = %(folders)s")
        params["folders"] = Jsonb(folders)
    row = conn.execute(
        f"UPDATE machines SET {', '.join(sets)} WHERE id = %(id)s RETURNING name", params
    ).fetchone()
    sessions.reconcile(conn, machine_id, snapshot, boot_time, now)
    if "prs" in body:
        prs.apply(conn, machine_id, body["prs"], now)
    return row["name"]


_USAGE_WINDOWS = {"five_hour": "fiveHour", "seven_day": "sevenDay"}


def apply_usage(conn, machine_id: int, agent: str, account: int | None,
                windows: list[dict]) -> bool:
    """Write an `agent.usage` reading into account `account` of `agent` in the machine's
    accounts, or into that agent's active account when `account` is None (a session not pinned
    to an account), in the shape a heartbeat stores: `usage.fiveHour` and `usage.sevenDay` as
    `{pct, resetsAt}` (UTC ISO time) from the windows of that kind; the account's other keys and
    the other window stay, and no other agent's account is touched. False when the machine has no
    such account or no active one for the agent, or when a heartbeat holds the machine row: a
    heartbeat takes that row before the sessions' rows and an event batch holds those first, so
    waiting here could deadlock; the next reading or heartbeat replaces what is dropped. The lock
    is `FOR NO KEY UPDATE`: it conflicts with the heartbeat's UPDATE, but not with the `FOR KEY
    SHARE` an insert that references the machine (a session, a command) takes."""
    row = conn.execute(
        "SELECT accounts FROM machines WHERE id = %s FOR NO KEY UPDATE SKIP LOCKED", (machine_id,)
    ).fetchone()
    stored = account_list(row["accounts"]) if row else []
    entry = next((a for a in stored
                  if a["agent"] == agent and (a["active"] if account is None
                                              else a["id"] == account)), None)
    if entry is None:
        return False
    usage = dict(entry.get("usage") or {})
    for window in windows:
        resets = window["resets_at"]
        usage[_USAGE_WINDOWS[window["kind"]]] = {
            "pct": window["used_percent"],
            "resetsAt": None if resets is None else
            datetime.fromtimestamp(resets, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
    entry["usage"] = usage
    conn.execute("UPDATE machines SET accounts = %s WHERE id = %s", (Jsonb(stored), machine_id))
    return True


def is_online(last_seen_at: datetime | None, now: datetime) -> bool:
    return last_seen_at is not None and (now - last_seen_at).total_seconds() <= ONLINE_SECONDS


def is_asleep(power: dict | None, online: bool) -> bool:
    """A Mac that sleeps, not one that is gone: its last beat came from a dark wake (Power Nap or
    a maintenance wake, which ends in sleep again), or it went silent after a beat with the lid
    closed and sleep allowed. Nothing runs on it until someone wakes it."""
    if not power:
        return False
    if power.get("dark_wake") is True:
        return True
    return not online and power.get("lid") == "closed" and power.get("sleep_disabled") is False


def _version(value) -> tuple[int, int, int] | None:
    found = re.match(r"(\d+)\.(\d+)\.(\d+)", value) if isinstance(value, str) else None
    return tuple(int(part) for part in found.groups()) if found else None


def supports_features(agent_version: str | None, minimum: str = AGENT_FEATURES_VERSION) -> bool:
    """An agent at `minimum` or later, by default one that knows the 0.4.0 start args and
    commands; unknown reads as no."""
    found = _version(agent_version)
    return found is not None and found >= _version(minimum)


def serialize_machine(row: dict, now: datetime) -> dict:
    """The public view of a row; never a hash column."""
    out = {k: row[k] for k in _SERIALIZED}
    seen = row["last_seen_at"]
    out["online"] = is_online(seen, now)
    out["asleep"] = is_asleep(row["power"], out["online"])
    out["last_seen_age_seconds"] = (
        None if seen is None else round((now - seen).total_seconds(), 1)
    )
    return out


def set_watchdog(conn, machine_id: int, installed: bool) -> None:
    conn.execute("UPDATE machines SET has_watchdog = %s WHERE id = %s", (installed, machine_id))


def _name(body: dict) -> str:
    http.refuse_nul(body)
    name = body.get("name")
    if not isinstance(name, str) or not name.strip():
        raise http.HttpError(400, "name must be a non-empty string")
    name = name.strip()
    if len(name) > NAME_MAX:
        raise http.HttpError(400, f"name must be at most {NAME_MAX} characters")
    return name


def _create_route(ctx):
    return 201, create_machine(ctx.conn, _name(ctx.body), ctx.now)


def _list_route(ctx):
    rows = ctx.conn.execute(
        "SELECT m.*, count(s.id) FILTER (WHERE s.state <> 'ended') AS non_ended_sessions "
        "FROM machines m LEFT JOIN sessions s ON s.machine_id = m.id "
        "WHERE m.state <> 'removed' GROUP BY m.id ORDER BY m.name"
    ).fetchall()
    return 200, {"machines": [
        {**serialize_machine(r, ctx.now), "non_ended_sessions": r["non_ended_sessions"]}
        for r in rows
    ]}


def _rename_route(ctx):
    machine_id = http.path_id(ctx.params["id"])
    if not rename(ctx.conn, machine_id, _name(ctx.body)):
        raise http.HttpError(404, "not found")
    row = ctx.conn.execute("SELECT * FROM machines WHERE id = %s", (machine_id,)).fetchone()
    return 200, {"machine": serialize_machine(row, ctx.now)}


def _shell_route(ctx):
    auth.require_panel(ctx.principal)
    viewer = ctx.body.get("viewer")
    if not isinstance(viewer, str) or not _VIEWER.fullmatch(viewer):
        raise http.HttpError(400, "viewer must be 32 lowercase hex characters")
    machine_id = http.path_id(ctx.params["id"])
    row = ctx.conn.execute("SELECT name FROM machines WHERE id = %s AND state = 'active'",
                           (machine_id,)).fetchone()
    if row is None:
        raise http.HttpError(404, "not found")
    remote.shell_opened(ctx.conn, row["name"], viewer)
    return 200, {"machine_id": machine_id, "name": row["name"]}


def _remove_route(ctx):
    if not remove(ctx.conn, http.path_id(ctx.params["id"]), ctx.now):
        raise http.HttpError(404, "not found")
    return 200, {"ok": True}


def _pair_route(ctx):
    http.refuse_nul(ctx.body)
    fields = [ctx.body.get(k) for k in ("code", "hostname", "agent_version")]
    if not all(isinstance(v, str) for v in fields):
        raise http.HttpError(400, "code, hostname and agent_version must be strings")
    paired = pair(ctx.conn, *fields, ctx.now)
    if paired is None:
        raise http.HttpError(403, _PAIR_REFUSED)
    return 200, paired


def _heartbeat_route(ctx):
    name = record_heartbeat(ctx.conn, ctx.principal.machine_id, ctx.body, ctx.now)
    return 200, {"ok": True, "name": name}


def _own_name_route(ctx):
    machine_id = ctx.principal.machine_id
    name = _name(ctx.body)
    if not rename(ctx.conn, machine_id, name):
        raise http.HttpError(404, "not found")
    # No name in the log line: names can be personal.
    log.info("machine %s renamed by %s", machine_id, ctx.principal.actor)
    return 200, {"machine_id": machine_id, "name": name}


def _whoami_route(ctx):
    machine_id = ctx.principal.machine_id
    row = ctx.conn.execute("SELECT name FROM machines WHERE id = %s", (machine_id,)).fetchone()
    return 200, {"machine_id": machine_id, "name": row["name"]}


def _watchdog_installed_route(ctx):
    installed = ctx.body.get("installed")
    if not isinstance(installed, bool):
        raise http.HttpError(400, "installed must be a boolean")
    set_watchdog(ctx.conn, ctx.principal.machine_id, installed)
    return 200, {"has_watchdog": installed}


ROUTES = [
    http.Route("POST", re.compile(r"/api/machines/pair"), "public", _pair_route),
    http.Route("POST", re.compile(r"/api/machines"), "owner", _create_route),
    http.Route("GET", re.compile(r"/api/machines"), "read", _list_route),
    http.Route("PATCH", re.compile(r"/api/machines/(?P<id>\d+)"), "owner", _rename_route),
    http.Route("DELETE", re.compile(r"/api/machines/(?P<id>\d+)"), "owner", _remove_route),
    http.Route("POST", re.compile(r"/api/machines/(?P<id>\d+)/shell"), "owner", _shell_route),
    http.Route("POST", re.compile(r"/api/machine/heartbeat"), "machine", _heartbeat_route),
    http.Route("GET", re.compile(r"/api/machine/whoami"), "machine", _whoami_route),
    http.Route("PATCH", re.compile(r"/api/machine/name"), "machine", _own_name_route),
    http.Route(
        "POST", re.compile(r"/api/machine/watchdog-installed"), "machine",
        _watchdog_installed_route,
    ),
]
