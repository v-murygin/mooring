"""`mooring agents check`: whether a command speaks ACP, before the owner adds it as an agent.

It runs the probe the heartbeat runs for an ACP agent: `initialize` and one `session/new` in a
scratch folder of the agent's state, no prompt, ended within the probe's timeout. The answer
names the version, whether it is signed in, the models and the modes; never an env value."""
import argparse
import os
import shutil
import sys

from wm_agent import agents_probe, cliout, paths
from wm_agent.adapters import acp_profiles
from wm_agent.config import ENV_NAME_RX, CustomAgent
from wm_agent.install import launchd_path_env

CHECK_NAME = "check"


def _parse(argv: list[str]) -> argparse.Namespace:
    """Options come before `--`; everything after it is the agent's command, untouched."""
    parser = argparse.ArgumentParser(
        prog="mooring agents", usage="mooring agents check [--env NAME=VALUE] [--json] -- "
                                    "<command> [args]")
    parser.add_argument("action", choices=("check",))
    parser.add_argument("--env", action="append", default=[], metavar="NAME=VALUE")
    parser.add_argument("--json", action="store_true")
    cut = argv.index("--") if "--" in argv else len(argv)
    args = parser.parse_args(argv[:cut])
    args.command = argv[cut + 1:]
    if not args.command:
        parser.error("check takes the agent's command after --")
    return args


def _env(pairs: list[str]) -> tuple[tuple[str, str], ...]:
    out = []
    for pair in pairs:
        name, sep, value = pair.partition("=")
        if not sep or not ENV_NAME_RX.fullmatch(name):
            raise ValueError(f"--env {name or pair!r} must be NAME=VALUE")
        out.append((name, value))
    return tuple(out)


def check(command: list[str], env: tuple[tuple[str, str], ...]) -> dict:
    """`{works, version, signed_in, models, modes, error}`; `error` a sentence for the owner."""
    path = {**os.environ, "PATH": launchd_path_env()}
    failed = {"works": False, "version": None, "signed_in": None, "models": [], "modes": []}
    if shutil.which(command[0], path=path["PATH"]) is None:
        return {**failed, "error": f"{command[0]} is not found on this Mac"}
    profile = acp_profiles.custom_profile(CustomAgent(
        name=CHECK_NAME, label=command[0], command=command[0], args=tuple(command[1:]), env=env))
    entry = agents_probe.probe_acp(profile, env=path, state_dir=paths.state_dir())
    if entry is None:
        return {**failed, "error": f"{command[0]} did not answer as an ACP agent"}
    return {"works": True, "version": entry["version"], "signed_in": entry["signed_in"],
            "models": [model["label"] for model in entry["models"]], "modes": entry["modes"],
            "error": None if entry["signed_in"] else "It answers, but asks to sign in first"}


def main(argv: list[str]) -> int:
    args = _parse(argv)
    try:
        env = _env(args.env)
    except ValueError as error:
        if args.json:
            return cliout.emit_fail("bad_value", key="env", reason=str(error))
        print(error, file=sys.stderr)
        return 1
    answer = check(args.command, env)
    if args.json:
        return cliout.emit_ok(answer)
    if answer["works"]:
        print(f"{args.command[0]} speaks ACP: version {answer['version'] or 'unknown'}, "
              f"models {', '.join(answer['models']) or 'none'}")
        if answer["error"]:
            print(answer["error"])
        return 0
    print(answer["error"], file=sys.stderr)
    return 1
