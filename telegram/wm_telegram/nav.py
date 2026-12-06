"""nav.py - the callback_data grammar of the screens: encoders, back tokens and one parser.

Pure and ASCII, `:` between fields; every encoder asserts Telegram's 64-byte limit and `parse`
is one `re.fullmatch` per prefix (ValueError otherwise). `ans`, `ns`, `sw`, `swc` and `swx` are
decoded by their own modules. Back token `b`: `h` (Home), `l<f>.<m>.<p>` (a Sessions list) or
`m<id>` (a Machine card).
"""

import hashlib
import re
from collections import namedtuple

MAX_BYTES = 64
ID_MAX = 2**31 - 1
# List filters: active, needs input, running (+ starting), idle, ended, archived.
FILTERS = "anriex"
# Notification kind codes of the Settings screen.
KINDS = {"n": "needs_input", "f": "failed", "r": "report", "p": "paused", "d": "machine_down",
         "b": "machine_back", "x": "restarted", "c": "command_not_done", "w": "watchdog",
         "t": "schedule", "u": "schedule_missed", "a": "remote_action", "l": "live",
         "g": "pr"}
# Agent watchdog command codes.
WATCHDOG = {"r": "restart", "s": "start", "t": "stop"}
# Schedule preset codes of a session's [Schedule] screen.
PRESETS = "dwmh"
NOP = "nop"

Route = namedtuple("Route", "prefix args")

_ID = r"\d{1,10}"
_BACK = rf"h|l[{FILTERS}]\.{_ID}\.\d{{1,2}}|m{_ID}"
_HASH = r"[0-9a-f]{10}"
_PAGE = r"\d{1,2}"

# prefix -> the whole data string. re.ASCII: `\d` must not match a non-ASCII digit.
_GRAMMAR = {prefix: re.compile(pattern, re.ASCII) for prefix, pattern in {
    "h": r"h",
    "nw": r"nw",
    NOP: NOP,
    "sl": rf"sl:(?P<f>[{FILTERS}]):(?P<m>{_ID}):(?P<p>{_PAGE})",
    "s": rf"s:(?P<s>{_ID}):(?P<b>{_BACK})",
    "sc": rf"sc:(?P<s>{_ID})",
    "sx": rf"sx:(?P<s>{_ID}):(?P<b>{_BACK})",
    "sxc": rf"sxc:(?P<s>{_ID}):(?P<b>{_BACK})",
    "rn": rf"rn:(?P<s>{_ID}):(?P<b>{_BACK})",
    "sa": rf"sa:(?P<s>{_ID}):(?P<b>{_BACK})",
    "su": rf"su:(?P<s>{_ID}):(?P<b>{_BACK})",
    "cp": rf"cp:(?P<s>{_ID}):(?P<b>{_BACK})",
    "cpc": rf"cpc:(?P<s>{_ID}):(?P<b>{_BACK})",
    "mc": rf"mc:(?P<s>{_ID}):(?P<b>{_BACK})",
    "mca": rf"mca:(?P<s>{_ID}):(?P<b>{_BACK})",
    "mci": rf"mci:(?P<s>{_ID}):(?P<b>{_BACK})",
    "rp": rf"rp:(?P<s>{_ID})",
    "tp": rf"tp:(?P<s>{_ID})",
    "rr": rf"rr:(?P<s>{_ID})",
    "ml": r"ml",
    "m": rf"m:(?P<mid>{_ID})",
    "wd": rf"wd:(?P<mid>{_ID}):(?P<c>[{''.join(WATCHDOG)}])",
    "wdc": rf"wdc:(?P<mid>{_ID}):(?P<c>[{''.join(WATCHDOG)}])",
    "wu": rf"wu:(?P<mid>{_ID})",
    "wo": rf"wo:(?P<id>{_ID})",
    "we": rf"we:(?P<id>{_ID})",
    "hm": rf"hm:(?P<mid0>{_ID}):(?P<p>{_PAGE})",
    "hi": rf"hi:(?P<mid>{_ID}):(?P<h>{_HASH}):(?P<p>{_PAGE})",
    "hg": rf"hg:(?P<mid>{_ID}):(?P<h>{_HASH})",
    "cf": rf"cf(?::q:(?P<n>[0-3])|:k:(?P<k>[{''.join(KINDS)}])|:(?P<w>w))?",
    "tl": rf"tl:(?P<p>{_PAGE})",
    "t": rf"t:(?P<t>{_ID}):(?P<p>{_PAGE})",
    "te": rf"te:(?P<t>{_ID}):(?P<p>{_PAGE}):(?P<e>[01])",
    "tr": rf"tr:(?P<t>{_ID}):(?P<p>{_PAGE})",
    "trc": rf"trc:(?P<t>{_ID}):(?P<p>{_PAGE})",
    "td": rf"td:(?P<t>{_ID}):(?P<p>{_PAGE})",
    "tdc": rf"tdc:(?P<t>{_ID}):(?P<p>{_PAGE})",
    "tm": rf"tm:(?P<t>{_ID}):(?P<p>{_PAGE})",
    "lx": rf"lx:(?P<s>{_ID})",
    "lxc": rf"lxc:(?P<s>{_ID})",
    "lxn": rf"lxn:(?P<s>{_ID})",
    "ts": rf"ts:(?P<s>{_ID}):(?P<b>{_BACK})",
    "tsp": rf"tsp:(?P<s>{_ID}):(?P<k>[{PRESETS}])",
    "tt": rf"tt:(?P<s>{_ID})",
    "pa": rf"pa:(?P<s>{_ID}):(?P<a>[1-9]\d{{0,3}})",
    "pac": rf"pac:(?P<s>{_ID}):(?P<a>[1-9]\d{{0,3}})",
    "pax": rf"pax:(?P<s>{_ID})",
}.items()}
_BACK_RE = re.compile(rf"(?:h|l(?P<f>[{FILTERS}])\.(?P<m>{_ID})\.(?P<p>{_PAGE})"
                      rf"|m(?P<mid>{_ID}))", re.ASCII)
_CONFIRMED = frozenset({"sxc", "wdc", "trc", "tdc"})


def _out(data: str) -> str:
    assert len(data.encode()) < MAX_BYTES, f"callback_data too long: {data}"
    return data


def history_hash(agent_session_id: str) -> str:
    """The 10-hex token a History button carries for one conversation."""
    return hashlib.sha256(agent_session_id.encode("utf-8")).hexdigest()[:10]


# --- back tokens -------------------------------------------------------------------------------


def back_home() -> str:
    return "h"


def back_list(f: str, m: int, p: int) -> str:
    return f"l{f}.{m}.{p}"


def back_machine(mid: int) -> str:
    return f"m{mid}"


def back_target(b: str) -> str:
    """The callback data a Back button with token `b` sends; ValueError on a bad token."""
    match = _BACK_RE.fullmatch(b)
    if match is None:
        raise ValueError("bad back token")
    if match["f"]:
        return sessions(match["f"], _id(match["m"], zero=True), int(match["p"]))
    if match["mid"]:
        return machine(_id(match["mid"]))
    return home()


# --- encoders ----------------------------------------------------------------------------------


def home() -> str:
    return "h"


def new_prompt() -> str:
    return "nw"


def sessions(f: str, m: int, p: int) -> str:
    return _out(f"sl:{f}:{m}:{p}")


def card(s: int, b: str) -> str:
    return _out(f"s:{s}:{b}")


def send_card(s: int) -> str:
    return _out(f"sc:{s}")


def stop(s: int, b: str, confirm: bool = False) -> str:
    return _out(f"{'sxc' if confirm else 'sx'}:{s}:{b}")


def resume_now(s: int, b: str) -> str:
    return _out(f"rn:{s}:{b}")


def continue_in_panel(s: int, b: str, confirm: bool = False) -> str:
    """A live hand-started session's Continue in panel (`cp`), and its confirm (`cpc`)."""
    return _out(f"{'cpc' if confirm else 'cp'}:{s}:{b}")


def continue_on_mac(s: int, b: str) -> str:
    """A platform session's Continue on the Mac (`mc`)."""
    return _out(f"mc:{s}:{b}")


def continue_on_mac_after(s: int, b: str) -> str:
    """Its choice in a turn: after the turn (`mca`)."""
    return _out(f"mca:{s}:{b}")


def continue_on_mac_now(s: int, b: str) -> str:
    """Its choice in a turn: interrupt, then continue (`mci`)."""
    return _out(f"mci:{s}:{b}")


def archive(s: int, b: str) -> str:
    return _out(f"sa:{s}:{b}")


def unarchive(s: int, b: str) -> str:
    return _out(f"su:{s}:{b}")


def resume_prompt(s: int) -> str:
    return _out(f"rp:{s}")


def type_prompt(s: int) -> str:
    return _out(f"tp:{s}")


def resume_reply(s: int) -> str:
    return _out(f"rr:{s}")


def machines() -> str:
    return "ml"


def machine(mid: int) -> str:
    return _out(f"m:{mid}")


def watchdog(mid: int, c: str, confirm: bool = False) -> str:
    return _out(f"{'wdc' if confirm else 'wd'}:{mid}:{c}")


def update_prompt(mid: int) -> str:
    return _out(f"wu:{mid}")


def command_details(command_id: int) -> str:
    """The raw output of a watchdog command, behind its failure notice."""
    return _out(f"wo:{command_id}")


def event_details(event_id: int) -> str:
    """The raw output of a watchdog event, behind its notice."""
    return _out(f"we:{event_id}")


def switch_cancel(mid: int) -> str:
    """`swx:<mid>`: decoded by `lists`, not by `parse`."""
    return _out(f"swx:{mid}")


def history(mid: int, p: int) -> str:
    return _out(f"hm:{mid}:{p}")


def history_item(mid: int, h: str, p: int) -> str:
    return _out(f"hi:{mid}:{h}:{p}")


def history_go(mid: int, h: str) -> str:
    return _out(f"hg:{mid}:{h}")


def settings() -> str:
    return "cf"


def settings_quiet(n: int) -> str:
    return _out(f"cf:q:{n}")


def settings_kind(k: str) -> str:
    return _out(f"cf:k:{k}")


def settings_watching() -> str:
    return _out("cf:w")


def schedules(p: int) -> str:
    return _out(f"tl:{p}")


def schedule(t: int, p: int) -> str:
    return _out(f"t:{t}:{p}")


def schedule_enable(t: int, p: int, enabled: bool) -> str:
    """Pause (`enabled` False) or Resume (True): the button names the state it asks for, so a
    double tap never undoes the first tap."""
    return _out(f"te:{t}:{p}:{int(enabled)}")


def schedule_run(t: int, p: int, confirm: bool = False) -> str:
    return _out(f"{'trc' if confirm else 'tr'}:{t}:{p}")


def schedule_delete(t: int, p: int, confirm: bool = False) -> str:
    return _out(f"{'tdc' if confirm else 'td'}:{t}:{p}")


def schedule_time(t: int, p: int) -> str:
    """Edit time: a force-reply prompt for the schedule's new time of day."""
    return _out(f"tm:{t}:{p}")


def schedule_presets(s: int, b: str) -> str:
    return _out(f"ts:{s}:{b}")


def schedule_preset(s: int, k: str) -> str:
    """`k` is a code of PRESETS."""
    return _out(f"tsp:{s}:{k}")


def live_stop(s: int, confirm: bool = False) -> str:
    """A live status message's Stop (`lx`), and its confirm (`lxc`)."""
    return _out(f"{'lxc' if confirm else 'lx'}:{s}")


def live_cancel(s: int) -> str:
    return _out(f"lxn:{s}")


def continue_as(s: int, account: int) -> str:
    """The paused notice's `Continue as #<account>` (`pa`)."""
    return _out(f"pa:{s}:{account}")


def continue_as_confirm(s: int, account: int) -> str:
    """The Switch under the paused notice's Mac-switch warning (`pac`)."""
    return _out(f"pac:{s}:{account}")


def continue_as_cancel(s: int) -> str:
    """The Cancel under that warning (`pax`): the notice's own buttons come back."""
    return _out(f"pax:{s}")


def topic(s: int) -> str:
    """The card's Topic button: open (making it when needed) the session's Telegram topic."""
    return _out(f"tt:{s}")


# --- the parser --------------------------------------------------------------------------------


def _id(text: str, zero: bool = False) -> int:
    value = int(text)
    if not (0 if zero else 1) <= value <= ID_MAX:
        raise ValueError("id out of range")
    return value


def parse(data: str) -> Route:
    """The route `data` names. `prefix` is the literal first field ("sxc", not "sx"); `args`
    holds the typed fields: ints `s`, `m`, `p`, `mid`, `n`, `t` (a schedule id), `id` (a watchdog
    command or event), `a` (an account number); strs `b`, `f`, `h`, `c`, `k`, `w`; bool `enabled`
    for `te`; `confirm` for the stop, watchdog, run-now and delete pairs. ValueError on anything
    outside the grammar."""
    if not isinstance(data, str) or len(data.encode("utf-8")) >= MAX_BYTES:
        raise ValueError("not a screen button")
    prefix = data.split(":", 1)[0]
    pattern = _GRAMMAR.get(prefix)
    match = pattern.fullmatch(data) if pattern is not None else None
    if match is None:
        raise ValueError("not a screen button")
    args = {}
    for name, value in match.groupdict().items():
        if value is None:
            continue
        if name in ("s", "mid", "t", "id"):
            args[name] = _id(value)
        elif name == "e":
            args["enabled"] = value == "1"
        elif name in ("m", "mid0"):
            args["m" if name == "m" else "mid"] = _id(value, zero=True)
        elif name in ("p", "n", "a"):
            args[name] = int(value)
        elif name == "b":
            back_target(value)  # range-checks the ids inside the token
            args[name] = value
        else:
            args[name] = value
    if prefix in ("sx", "sxc", "wd", "wdc", "tr", "trc", "td", "tdc"):
        args["confirm"] = prefix in _CONFIRMED
    return Route(prefix, args)
