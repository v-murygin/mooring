"""Mooring's signed launcher, the program both LaunchAgents may start `mooring` through.

A launcher is used only when it verifies: an executable file at `Contents/MacOS/agent-launcher`
inside an app directly in /Applications or ~/Applications, signed with the Developer ID. macOS
then names the jobs after Mooring and asks for folder access on its behalf, not Python's."""
import os
import plistlib
import time
from pathlib import Path

from wm_agent import install, paths, statefile, watchdog

REQUIREMENT = (
    f'anchor apple generic and identifier "{install.APP_BUNDLE_ID}.agent-launcher" and '
    "certificate 1[field.1.2.840.113635.100.6.2.6] exists and "
    "certificate leaf[field.1.2.840.113635.100.6.1.13] exists and "
    'certificate leaf[subject.OU] = "S5W3985ZD8"')
CODESIGN = "/usr/bin/codesign"
SUFFIX = "/Contents/MacOS/agent-launcher"
APP_NAME = "Mooring.app"
SYSTEM_APPLICATIONS = Path("/Applications")
VERIFY_TIMEOUT_SECONDS = 5
PID_ENV = "WM_LAUNCHER_PID"

NOT_IN_APPLICATIONS = "not inside an app in /Applications or ~/Applications"
NOT_FOUND = "not found"
SIGNATURE_FAILED = "signature check failed"


class Refused(Exception):
    """`--launcher` named a path that does not verify."""

    def __init__(self, reason: str, path: str):
        super().__init__(f"{path}: {reason}")
        self.reason = reason
        self.path = path


def _in_applications(path: Path, home: Path) -> bool:
    if not str(path).endswith(SUFFIX):
        return False
    app = path.parents[2]
    return app.suffix == ".app" and app.parent in (SYSTEM_APPLICATIONS, home / "Applications")


def verify(path: Path, *, run=None, home: Path | None = None) -> str | None:
    """None when `path` is a launcher the jobs may start through, else the reason it is not."""
    run = run or watchdog.run
    if not _in_applications(path, home or Path.home()):
        return NOT_IN_APPLICATIONS
    if not (path.is_file() and os.access(path, os.X_OK)):
        return NOT_FOUND
    rc, out = run([CODESIGN, "--verify", "--strict", f"-R={REQUIREMENT}", str(path)],
                  timeout=VERIFY_TIMEOUT_SECONDS)
    if rc == 0:
        return None
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    return f"{SIGNATURE_FAILED}: {lines[-1]}" if lines else SIGNATURE_FAILED


def defaults(home: Path) -> tuple[Path, Path]:
    """Where an installed Mooring's launcher is looked for, in order."""
    return (Path(str(SYSTEM_APPLICATIONS / APP_NAME) + SUFFIX),
            Path(str(home / "Applications" / APP_NAME) + SUFFIX))


def program_arguments(plist: Path) -> list[str] | None:
    """The plist's ProgramArguments; None when it is missing or unreadable."""
    try:
        args = plistlib.loads(plist.read_bytes()).get("ProgramArguments")
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(args, list) or not args or not all(isinstance(a, str) for a in args):
        return None
    return args


def shape_of(plist: Path) -> tuple[str | None, str | None]:
    """`("launcher", <launcher path>)`, `("wm", None)`, or `(None, None)` with no plist."""
    args = program_arguments(plist)
    if args is None:
        return None, None
    if args[0].endswith(SUFFIX):
        return "launcher", args[0]
    return "wm", None


def off_path() -> Path:
    return paths.state_dir() / "launcher.off"


def turned_off() -> bool:
    """The owner chose `--no-launcher`, and no `--launcher` came after it."""
    return off_path().exists()


def save_choice(*, off: bool, now=time.time) -> None:
    if off:
        statefile.write_json(off_path(), {"since": statefile.utc(now())})
    else:
        off_path().unlink(missing_ok=True)


def choose(*, flag: str | None, no_launcher: bool, plist: Path, home: Path,
           run=None) -> Path | None:
    """The launcher `mooring install` writes into both plists, or None for `mooring` directly:
    `--no-launcher` or the owner's saved choice of it; else `--launcher <path>` (Refused when it
    does not verify); else the launcher the agent plist names, then an installed Mooring's,
    whichever verifies first."""
    if no_launcher or (flag is None and turned_off()):
        return None
    if flag is not None:
        path = Path(flag)
        reason = verify(path, run=run, home=home)
        if reason is not None:
            raise Refused(reason, flag)
        return path
    _, current = shape_of(plist)
    candidates = [Path(current)] if current else []
    candidates += [path for path in defaults(home) if path not in candidates]
    return next((path for path in candidates if verify(path, run=run, home=home) is None),
                None)


def take_pid(environ=os.environ) -> int | None:
    """The launcher this process was started through, taken out of its environment so that
    nothing it starts inherits it (a `mooring agent` run by hand in a session would otherwise
    read itself as orphaned)."""
    value = environ.pop(PID_ENV, None)
    try:
        return None if value is None else int(value)
    except ValueError:
        return None


def orphaned(pid: int | None, *, getppid=os.getppid) -> bool:
    """Started through the launcher `pid`, which is no longer this process's parent."""
    return pid is not None and getppid() != pid
