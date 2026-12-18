"""The models each agent offers, asked of the agent itself and sent with the heartbeat. Each
agent of the registry (`adapters.registry`) has its own probe and version check.

For Claude: a `claude -p` that gets no prompt answers one `initialize` and is ended, so no
conversation is written and no usage is spent. The answer gives the models the active account
may use, each with its effort levels. Only the fields the heartbeat carries are kept, and the
model id each value resolves to (`resolved`), which stays on this Mac: the Claude adapter maps
an id Claude reports back to its value with it. The account's email and organization never leave
this module.

For an ACP agent (`adapters.acp_profiles`): a one-shot `<program> acp` gets `initialize` and one
`session/new` in a folder of its own, and is ended; the new session's config options give the
models, the effort levels and the modes, and no prompt is sent.
"""
import json
import logging
import os
import queue
import re
import signal
import subprocess
import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from wm_agent import oneshot, statefile
from wm_agent.adapters import acp_profiles
from wm_agent.adapters.jsonrpc import JsonRpcError
from wm_agent.argv import HEADLESS
from wm_agent.bridge import SESSION_SCOPED
from wm_agent.hook import BRIDGED_ENV

if TYPE_CHECKING:
    from wm_agent.adapters.acp_profiles import Profile

log = logging.getLogger("wm.agents")

PROBE_TIMEOUT_SECONDS = 20
# The model of an ACP agent with no model option: the agent's own default; nothing is set.
DEFAULT_MODEL = "default"
DEFAULT_MODEL_LABEL = "Agent's default"
VERSION_CHECK_SECONDS = 3600
# How often a catalog with nothing to offer probes again.
RETRY_SECONDS = 60
# A signed-out entry's check: no probe spends a model call, but each starts the agent's CLI,
# so one left signed out is not started every minute.
SIGNED_OUT_SECONDS = 300
VERSION_TIMEOUT_SECONDS = 10
# After stdin closes: the time Claude gets to exit, then again after SIGTERM before SIGKILL.
TERM_GRACE_SECONDS = 2.0
# How often the catalog thread asks whether a probe is due, and reports its progress while
# it waits. A version check and a probe together go about 40 s without progress.
LOOP_SECONDS = 60.0
PROGRESS_SECONDS = 10.0
THREAD_BOUND_SECONDS = 120.0
REQUEST_ID = "mooring-models"
ANSWER_ERROR = "initialize answered with an error"
API_KEY_ENV = "ANTHROPIC_API_KEY"

_PROBE_ARGV = list(HEADLESS[:HEADLESS.index("--verbose") + 1])
_VERSION = re.compile(r"\d+\.\d+\.\d+")


def child_env(env: dict[str, str], *, api_key: bool = False) -> dict[str, str]:
    """`env` without one session's identity and, unless `api_key`, without the API key; with
    `WM_BRIDGED`, so the child's hooks write nothing."""
    out = {key: value for key, value in env.items() if key not in SESSION_SCOPED}
    if not api_key:
        out.pop(API_KEY_ENV, None)
    out[BRIDGED_ENV] = "1"
    return out


def _models(answer: dict) -> tuple[list[dict], str | None]:
    models, default = [], None
    for item in answer.get("models") or []:
        if not isinstance(item, dict) or not isinstance(item.get("value"), str) \
                or not item["value"]:
            continue
        levels = item.get("supportedEffortLevels") if item.get("supportsEffort") else None
        efforts = ([level for level in levels if isinstance(level, str)]
                   if isinstance(levels, list) else [])
        label = item.get("displayName")
        models.append({"value": item["value"],
                       "label": label if isinstance(label, str) else item["value"],
                       "efforts": efforts})
        if item.get("isDefault") is True and default is None:
            default = item["value"]
    if default is None and models:
        default = models[0]["value"]
    return models, default


def _resolved(answer: dict, models: list[dict]) -> dict[str, str]:
    """Each kept model's value to the model id Claude resolves it to, when it names one."""
    values = {model["value"] for model in models}
    return {item["value"]: item["resolvedModel"] for item in answer.get("models") or []
            if isinstance(item, dict) and item.get("value") in values
            and isinstance(item.get("resolvedModel"), str) and item["resolvedModel"]}


def _twin(default: str | None, resolved: dict[str, str], models: list[dict]) -> str | None:
    """`default` when it names a model of its own, else the first other listed model it resolves
    to: Claude's "Default" is an alias, and the fronts show the model it stands for instead."""
    target = resolved.get(default or "")
    if target is None:
        return default
    for model in models:
        if model["value"] != default and resolved.get(model["value"]) == target:
            return model["value"]
    return default


def _entry(answer: dict) -> dict | None:
    models, default = _models(answer)
    if not models:
        return None
    version = answer.get("claude_code_version")
    resolved = _resolved(answer, models)
    return {"agent": "claude", "version": version if isinstance(version, str) else None,
            "signed_in": bool(answer.get("account")), "models": models,
            "default_model": _twin(default, resolved, models), "resolved": resolved}


def _answer(line: bytes) -> dict | str | None:
    """The `initialize` answer when `line` is its control response, `ANSWER_ERROR` when that
    response is an error, else None."""
    try:
        message = json.loads(line)
    except ValueError:
        return None
    if not isinstance(message, dict) or message.get("type") != "control_response":
        return None
    response = message.get("response")
    if not isinstance(response, dict) or response.get("request_id") != REQUEST_ID:
        return None
    if response.get("subtype") != "success" or not isinstance(response.get("response"), dict):
        return ANSWER_ERROR
    return response["response"]


class FailureLog:
    """One warning per kind of probe failure, until the kind changes, and one line when the
    probe answers again: an empty catalog probes every minute, and a signed-out Mac must not
    fill the log."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last: str | None = None

    def note(self, failure: str | None) -> None:
        with self._lock:
            last, self._last = self._last, failure
        if failure is None:
            if last is not None:
                log.info("model probe: answered again")
        elif failure != last:
            log.warning("model probe: %s", failure)


FAILURES = FailureLog()


def _signal_group(child: subprocess.Popen, sig: int) -> None:
    try:
        os.killpg(child.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _end(child: subprocess.Popen) -> None:
    """Close stdin, then SIGTERM and SIGKILL to the child's process group while the child
    lives, as the bridge does; the group, so no grandchild outlives the probe. The group gets
    SIGKILL once more after the child exits, for a grandchild that ignored SIGTERM."""
    try:
        child.stdin.close()
    except OSError:
        pass
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            child.wait(TERM_GRACE_SECONDS)
            break
        except subprocess.TimeoutExpired:
            _signal_group(child, sig)
    else:
        child.wait()
    _signal_group(child, signal.SIGKILL)


def probe_claude(*, env: dict[str, str], cwd: Path, popen=subprocess.Popen,
                 timeout: float = PROBE_TIMEOUT_SECONDS, api_key: bool = False) -> dict | None:
    """`{agent, version, signed_in, models: [{value, label, efforts}], default_model}` from
    one `initialize`, or None when Claude does not start, does not answer within `timeout` or
    answers with no models."""
    try:
        child = popen(_PROBE_ARGV, cwd=cwd, env=child_env(env, api_key=api_key),
                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                      start_new_session=True)
    except OSError as error:
        FAILURES.note(f"claude did not start ({type(error).__name__})")
        return None
    lines: queue.Queue[bytes | None] = queue.Queue()

    def read() -> None:
        for line in child.stdout:
            lines.put(line)
        lines.put(None)

    reader = threading.Thread(target=read, name="wm-agents-probe", daemon=True)
    reader.start()
    answer = None
    failure = None
    try:
        request = {"type": "control_request", "request_id": REQUEST_ID,
                   "request": {"subtype": "initialize", "hooks": None}}
        child.stdin.write(json.dumps(request).encode() + b"\n")
        child.stdin.flush()
        deadline = threading.Event()
        timer = threading.Timer(timeout, deadline.set)
        timer.start()
        try:
            while answer is None and not deadline.is_set():
                try:
                    line = lines.get(timeout=0.1)
                except queue.Empty:
                    continue
                if line is None:
                    break
                answer = _answer(line)
        finally:
            timer.cancel()
    except OSError as error:
        failure = f"claude's input failed ({type(error).__name__})"
    finally:
        _end(child)
        reader.join(TERM_GRACE_SECONDS)
        # A reader still blocked on the pipe (a writer that left the group) holds the file's
        # lock, and a close would wait for it; the daemon thread and its pipe are left behind.
        if not reader.is_alive():
            child.stdout.close()
    entry = None
    if answer is None:
        failure = failure or "no answer to initialize"
    elif isinstance(answer, str):
        failure = answer
    else:
        entry = _entry(answer)
        if entry is None:
            failure = "no models in the answer"
    FAILURES.note(failure)
    return entry


def claude_version(env: dict[str, str], run=subprocess.run) -> str | None:
    """`claude --version` as `2.1.337`, or None."""
    try:
        done = run(["claude", "--version"], env=child_env(env), capture_output=True, text=True,
                   timeout=VERSION_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    match = _VERSION.search(done.stdout) if done.returncode == 0 else None
    return match.group(0) if match else None


def acp_child_env(profile: "Profile", env: Mapping[str, str]) -> dict[str, str]:
    """An ACP one-shot's whole environment: `env` without one session's identity and the
    profile's stripped names, with its own variables and `WM_BRIDGED`."""
    unset = acp_profiles.unset_env(profile)
    out = {key: value for key, value in env.items()
           if key not in SESSION_SCOPED and key not in unset}
    out.update(profile.set_env)
    out[BRIDGED_ENV] = "1"
    return out


def acp_version(profile: "Profile", env: Mapping[str, str], run=subprocess.run) -> str | None:
    """`<program> --version` as `0.23.4`, or None."""
    try:
        done = run([profile.program, *profile.version_args], env=acp_child_env(profile, env),
                   capture_output=True, text=True, timeout=VERSION_TIMEOUT_SECONDS,
                   stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    match = _VERSION.search(done.stdout or "") if done.returncode == 0 else None
    return match.group(0) if match else None


def _numbers(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def min_version(agent: str) -> str | None:
    """The first version of `agent` Mooring runs: an ACP profile's `min_version`, else None."""
    profile = acp_profiles.PROFILES.get(agent)
    return None if profile is None else profile.min_version


def version_below(version: str | None, minimum: str | None) -> bool:
    """Whether `version` is older than `minimum`; an unknown version or no minimum is not."""
    if minimum is None or version is None or not _VERSION.fullmatch(version):
        return False
    return _numbers(version) < _numbers(minimum)


def minimum(agent: str, version: str | None) -> dict:
    """`{min_version, below_min}` of `agent` at `version`, as the heartbeat and status.json
    carry them."""
    first = min_version(agent)
    return {"min_version": first, "below_min": version_below(version, first)}


def below_min_version(profile: "Profile", version: str | None) -> bool:
    """Whether `version` is older than the profile's `min_version`; an unknown version is not."""
    return version_below(version, profile.min_version)


def _choices(option: dict | None) -> list[dict]:
    """A select option's choices, its groups' flattened, each with a non-empty `value`."""
    out = []
    for choice in (option or {}).get("options") or []:
        if not isinstance(choice, dict):
            continue
        if isinstance(choice.get("options"), list):
            out += _choices(choice)
        elif isinstance(choice.get("value"), str) and choice["value"]:
            out.append(choice)
    return out


def _acp_models(seen: dict) -> tuple[list[dict], str | None]:
    option = acp_profiles.config_option(seen, "model")
    efforts = [choice["value"]
               for choice in _choices(acp_profiles.config_option(seen, "thought_level"))]
    models = []
    for choice in _choices(option):
        label = choice.get("name")
        models.append({"value": choice["value"],
                       "label": label if isinstance(label, str) and label else choice["value"],
                       "efforts": list(efforts)})
    if not models:
        # an agent that offers no model choice runs its own default: one model stands for it
        return [{"value": DEFAULT_MODEL, "label": DEFAULT_MODEL_LABEL,
                 "efforts": list(efforts)}], DEFAULT_MODEL
    values = [model["value"] for model in models]
    current = (option or {}).get("currentValue")
    return models, current if current in values else (values[0] if values else None)


def probe_acp(profile: "Profile", *, env: Mapping[str, str], state_dir: Path,
              run: Callable = oneshot.run, version_of: Callable | None = None,
              timeout: float = PROBE_TIMEOUT_SECONDS) -> dict | None:
    """`{agent, version, signed_in, models, default_model, modes, capabilities}` from one
    `<program> acp` in `<state_dir>/probe/<agent>/`: `initialize`, then `session/new` in that
    folder, whose config options name the models and their effort levels. It sends no prompt,
    so no tokens are spent; an agent that lists its sessions may list this empty one. A
    `session/new` answered `auth_required` is signed out, and an agent older than the
    profile's `min_version` is not started and is signed out; either offers no models. None
    when the agent does not answer."""
    version = (version_of or (lambda env: acp_version(profile, env)))(env)
    modes = list(acp_profiles.offered_modes(profile))
    signed_out = {"agent": profile.agent, "version": version, "signed_in": False, "models": [],
                  "default_model": None, "modes": modes}
    if below_min_version(profile, version):
        return {**signed_out, "capabilities": acp_profiles.capabilities(profile, None)}
    folder = state_dir / "probe" / profile.agent
    try:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        folder.chmod(0o700)
    except OSError as error:
        log.error("%s probe folder failed (%s)", profile.agent, type(error).__name__)
        return None
    initialized, opened = run([profile.program, *profile.args],
                              env=acp_child_env(profile, env), cwd=folder, handshake=[],
                              requests=[("initialize", acp_profiles.initialize_params()),
                                        ("session/new", {"cwd": str(folder), "mcpServers": []})],
                              timeout=timeout, with_version=True)
    if not isinstance(initialized, dict):
        return None
    if isinstance(opened, JsonRpcError) and opened.code == acp_profiles.AUTH_REQUIRED:
        return {**signed_out, "capabilities": acp_profiles.capabilities(profile, initialized)}
    if not isinstance(opened, dict):
        return None
    seen = {**initialized, **{key: opened[key] for key in ("configOptions", "modes")
                              if key in opened}}
    models, default = _acp_models(seen)
    return {"agent": profile.agent, "version": version, "signed_in": True, "models": models,
            "default_model": default, "modes": modes,
            "capabilities": acp_profiles.capabilities(profile, seen)}


def _read(path: Path) -> list[dict]:
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        return []
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


# An agent's probe, given the version its check just read, and its version check, as the
# catalog calls them.
Prober = tuple[Callable[[str | None], dict | None], Callable[[], str | None]]


class Catalog:
    """What the agents reported last, cached in `agents.json`, one entry per agent. Each agent's
    probe runs at the first `refresh_if_due` and, checked every `VERSION_CHECK_SECONDS` (every
    `RETRY_SECONDS` while an agent has no entry, every `SIGNED_OUT_SECONDS` while its entry is
    signed out), when its version differs from the version of this process's last good probe of
    it, or always while its entry is signed out, so a sign-in shows at the next check; a failed probe keeps that agent's cached
    entry and is tried again at the next check. The probe is given the version its check read,
    so the version runs once per probe. `probes` maps each agent to its probe and version check; a
    cached entry of an agent it does not name is dropped."""

    def __init__(self, state_path: Path, probes: Mapping[str, Prober]) -> None:
        self._path = state_path
        self._probes = dict(probes)
        self._lock = threading.Lock()
        self._agents = [item for item in _read(state_path) if item.get("agent") in self._probes]
        self._checked_at: dict[str, float] = {}
        # Each agent's version at its last good probe in this process.
        self._probed: dict[str, str | None] = {}

    def current(self) -> list[dict]:
        """What the heartbeat sends: each entry without its `resolved` ids."""
        with self._lock:
            agents = list(self._agents)
        return [{key: value for key, value in item.items() if key != "resolved"}
                for item in agents]

    def refresh_if_due(self, now: float, on_progress: Callable[[], None] = lambda: None) -> bool:
        """Probe each agent that is due, each on its own clock, so one that never answers does
        not hurry another's checks; True when a probe answered and the catalog holds its answer.
        `on_progress` is called after each version check and each probe."""
        with self._lock:
            listed = {item.get("agent") for item in self._agents
                      if item.get("signed_in") is not False}
            signed_out = {item.get("agent") for item in self._agents
                          if item.get("signed_in") is False}
        answers: dict[str, dict] = {}
        for agent, (probe, version_of) in self._probes.items():
            period = VERSION_CHECK_SECONDS if agent in listed \
                else SIGNED_OUT_SECONDS if agent in signed_out else RETRY_SECONDS
            checked = self._checked_at.get(agent)
            if checked is not None and now - checked < period:
                continue
            self._checked_at[agent] = now
            version = version_of()
            on_progress()
            if agent in self._probed and version == self._probed[agent] \
                    and agent not in signed_out:
                continue
            entry = probe(version)
            on_progress()
            if entry is not None:
                answers[agent] = entry
                self._probed[agent] = version
        if not answers:
            return False
        with self._lock:
            kept = {item.get("agent"): item for item in self._agents} | answers
            agents = [kept[agent] for agent in self._probes if agent in kept]
        statefile.write_text(self._path, json.dumps(agents), dir_mode=0o700)
        with self._lock:
            self._agents = agents
        return True

    def _entry(self, agent: str) -> dict:
        with self._lock:
            return next((item for item in self._agents if item.get("agent") == agent), {})

    def table(self, agent: str) -> tuple[dict, ...]:
        """The models as the Claude adapter maps them, `{value, resolvedModel}` (no
        `resolvedModel` for a value Claude resolved to no id); empty when the cached entry holds
        no resolved ids, so the adapter waits for Claude's own table."""
        entry = self._entry(agent)
        resolved = entry.get("resolved")
        if not isinstance(resolved, dict):
            return ()
        table = []
        for value in self.models(agent):
            row = {"value": value}
            if isinstance(resolved.get(value), str):
                row["resolvedModel"] = resolved[value]
            table.append(row)
        return tuple(table)

    def models(self, agent: str) -> tuple[str, ...]:
        return tuple(model["value"] for model in self._entry(agent).get("models", [])
                     if isinstance(model, dict) and isinstance(model.get("value"), str))

    def efforts(self, agent: str, model: str) -> tuple[str, ...]:
        for item in self._entry(agent).get("models", []):
            if isinstance(item, dict) and item.get("value") == model:
                return tuple(level for level in item.get("efforts", [])
                             if isinstance(level, str))
        return ()


def run_catalog(catalog: Catalog, wall: Callable[[], float]
                ) -> Callable[[threading.Event, Callable[[], None]], None]:
    """The catalog as an extra daemon thread: a probe never runs inside a heartbeat."""

    def run(stop: threading.Event, on_progress: Callable[[], None]) -> None:
        while not stop.is_set():
            on_progress()
            try:
                catalog.refresh_if_due(wall(), on_progress)
            except Exception as error:  # noqa: BLE001 - one failed pass must not end the loop
                log.error("model catalog pass raised %s", type(error).__name__)
            for _ in range(int(LOOP_SECONDS / PROGRESS_SECONDS)):
                on_progress()
                if stop.wait(PROGRESS_SECONDS):
                    return

    return run
