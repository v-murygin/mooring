"""Fake executables for the commands the agent shells out to.

Each fake appends one JSON line to the file named by `WM_FAKE_LOG`, prints the
file named by `WM_FAKE_<NAME>_STDOUT` when set, sleeps `WM_FAKE_<NAME>_SLEEP` seconds when
set, and exits with `WM_FAKE_<NAME>_EXIT` (default 0). `<NAME>` is the name upper-cased, with
`-` as `_`."""
import json
import stat
import sys
from collections.abc import Sequence
from pathlib import Path

_TEMPLATE = '''#!{python}
import json, os, sys, time
name = {name!r}
with open(os.environ["WM_FAKE_LOG"], "a") as log:
    log.write(json.dumps({{"name": name, "argv": sys.argv[1:], "cwd": os.getcwd()}}) + "\\n")
key = "WM_FAKE_" + name.upper().replace("-", "_")
out = os.environ.get(key + "_STDOUT")
if out:
    sys.stdout.buffer.write(open(out, "rb").read())
    sys.stdout.flush()
if os.environ.get(key + "_SLEEP"):
    time.sleep(float(os.environ[key + "_SLEEP"]))
sys.exit(int(os.environ.get(key + "_EXIT", "0")))
'''


def install(bin_dir: Path, log: Path,
            names: Sequence[str] = ("tmux", "cswap", "claude", "launchctl", "xcode-select", "brew",
                                     "uv", "gh", "pmset")) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.touch()
    for name in names:
        path = bin_dir / name
        path.write_text(_TEMPLATE.format(python=sys.executable, name=name))
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def calls(log: Path, name: str | None = None) -> list[list[str]]:
    """The argv lists recorded in `log`, optionally for one fake only."""
    if not log.exists():
        return []
    records = [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
    return [r["argv"] for r in records if name is None or r["name"] == name]


_CAFFEINATE = '''#!{python}
import json, os, sys, time
log = os.environ.get("WM_FAKE_LOG")
if log:
    with open(log, "a") as handle:
        handle.write(json.dumps({{"name": "caffeinate", "argv": sys.argv[1:],
                                  "cwd": os.getcwd()}}) + "\\n")
pid = int(sys.argv[sys.argv.index("-w") + 1])
while True:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        sys.exit(0)
    except PermissionError:
        pass
    time.sleep(0.1)
'''


def install_caffeinate(bin_dir: Path, log: Path) -> Path:
    """A `caffeinate` that logs its argv like the other fakes, holds no assertion, and lives
    until it is signalled or the `-w` pid exits."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.touch()
    path = bin_dir / "caffeinate"
    path.write_text(_CAFFEINATE.format(python=sys.executable))
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path
