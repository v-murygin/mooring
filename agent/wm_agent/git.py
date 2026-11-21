"""Every `git` the agent runs: argv only, `-C <folder>`, paths unquoted, and an environment
that never takes the index lock a running session may need and never asks for a password.

Inherited `GIT_*` variables are dropped, so the folder named by `-C` is the repository read,
whatever the daemon's own environment says.
"""
import os
import subprocess
import threading
from collections.abc import Sequence
from pathlib import Path

GIT_ENV: dict[str, str] = {"GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
TOPLEVEL_TIMEOUT_SECONDS = 10.0
_READ_STEP = 65536


def _argv(args: Sequence[str], cwd: Path) -> list[str]:
    return ["git", "-c", "core.quotepath=off", "-C", str(cwd), *args]


def _env() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_ENV)
    return env


def run_git(args: Sequence[str], cwd: Path, timeout: float) -> subprocess.CompletedProcess[bytes]:
    """`git` with `args` in `cwd`, output captured as bytes. Raises `OSError` when git cannot
    run and `subprocess.TimeoutExpired` (the child killed) after `timeout` seconds."""
    return subprocess.run(_argv(args, cwd), env=_env(), stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=timeout, check=False)


def run_git_capped(args: Sequence[str], cwd: Path, timeout: float,
                   limit: int) -> tuple[int, bytes, bool]:
    """`git` with `args` in `cwd`, reading at most `limit` bytes of stdout: (exit status, the
    bytes, cut). A cut run is killed, so its status is not git's own. Raises like `run_git`."""
    proc = subprocess.Popen(_argv(args, cwd), env=_env(), stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    expired = threading.Event()

    def expire() -> None:
        expired.set()
        proc.kill()

    timer = threading.Timer(timeout, expire)
    timer.daemon = True
    timer.start()
    chunks: list[bytes] = []
    size = 0
    cut = False
    try:
        assert proc.stdout is not None
        while size <= limit:
            chunk = proc.stdout.read(_READ_STEP)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        cut = size > limit
        if cut:
            proc.kill()
    except BaseException:
        proc.kill()
        raise
    finally:
        timer.cancel()
        if proc.stdout is not None:
            proc.stdout.close()
        status = proc.wait()
    if expired.is_set() and not cut:
        raise subprocess.TimeoutExpired(_argv(args, cwd), timeout)
    return status, b"".join(chunks)[:limit], cut


def toplevel(cwd: Path) -> Path | None:
    """The work tree's top folder holding `cwd`, or None outside a work tree (also inside
    a `.git` folder or a bare repository, and when git cannot run)."""
    try:
        done = run_git(["rev-parse", "--show-toplevel"], cwd, TOPLEVEL_TIMEOUT_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = done.stdout.rstrip(b"\n")
    if done.returncode != 0 or not out:
        return None
    return Path(os.fsdecode(out))
