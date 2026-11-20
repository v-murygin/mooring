"""Fake executables for the commands the agent shells out to.

Each fake appends one JSON line to the file named by `WM_FAKE_LOG`, prints the
file named by `WM_FAKE_<NAME>_STDOUT` when set, and exits with
`WM_FAKE_<NAME>_EXIT` (default 0)."""
import json
import stat
import sys
from collections.abc import Sequence
from pathlib import Path

_TEMPLATE = '''#!{python}
import json, os, sys
name = {name!r}
with open(os.environ["WM_FAKE_LOG"], "a") as log:
    log.write(json.dumps({{"name": name, "argv": sys.argv[1:], "cwd": os.getcwd()}}) + "\\n")
key = "WM_FAKE_" + name.upper()
out = os.environ.get(key + "_STDOUT")
if out:
    sys.stdout.write(open(out).read())
sys.exit(int(os.environ.get(key + "_EXIT", "0")))
'''


def install(bin_dir: Path, log: Path,
            names: Sequence[str] = ("tmux", "cswap", "claude", "launchctl")) -> None:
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

