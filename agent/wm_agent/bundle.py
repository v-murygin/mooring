"""The agent Tether.app carries: its Python, the agent and `bin/tether` under
`Tether.app/Contents/Resources/agent`. `~/.local/bin/tether` and `wm` link to `bin/tether`, so the
LaunchAgents and Claude Code's hooks name the same path as with a uv install."""
import os
import sys
from pathlib import Path

LINK_NAMES = ("tether", "wm")
_INSIDE = ("Contents", "Resources", "agent", "python", "bin")


def agent_dir(executable: str | None = None) -> Path | None:
    """`.../Tether.app/Contents/Resources/agent` when this Python is the bundled one, else None."""
    exe = Path(os.path.realpath(executable or sys.executable))
    parts = exe.parent.parts
    if len(parts) <= len(_INSIDE) or parts[-len(_INSIDE):] != _INSIDE:
        return None
    app = Path(*parts[:-len(_INSIDE)])
    return app / "Contents" / "Resources" / "agent" if app.suffix == ".app" else None


class NotALink(RuntimeError):
    """A file that is not a symbolic link stands where a link goes; it is left alone."""


def link(agent: Path, bin_dir: Path) -> list[Path]:
    """Point `tether` and `wm` in `bin_dir` at the bundle's `bin/tether`, replacing a link (a uv
    install's, or an older app's) in one rename; a regular file there is refused."""
    target = agent / "bin" / "tether"
    bin_dir.mkdir(parents=True, exist_ok=True)
    done = []
    for name in LINK_NAMES:
        path = bin_dir / name
        if path.exists() and not path.is_symlink():
            raise NotALink(str(path))
        tmp = bin_dir / f".{name}.tether-link"
        tmp.unlink(missing_ok=True)
        tmp.symlink_to(target)
        os.replace(tmp, path)
        done.append(path)
    return done
