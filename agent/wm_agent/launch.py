"""The first process in a session's pane: `python -I -m wm_agent.launch <spec>`.

Owner text, the cwd and env values never travel as tmux arguments (its lexer eats a trailing `;`);
they come in a 0600 JSON spec `{argv, cwd, env}` that this reads, removes and execs, so the pane
pid IS the `claude` pid. Stdlib only, nothing from the rest of the package.
"""
import json
import os
import sys
from typing import NoReturn


def main(argv: list[str] | None = None) -> NoReturn:
    args = sys.argv[1:] if argv is None else argv
    try:
        (spec_path,) = args
        with open(spec_path) as handle:
            spec = json.load(handle)
        os.unlink(spec_path)
        command, cwd, env = spec["argv"], spec["cwd"], spec["env"]
        os.chdir(cwd)
        # The tmux server keeps the environment of whatever started it; one started from
        # inside a Claude Code shell would hand these to every pane's claude.
        for name in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
            os.environ.pop(name, None)
        os.environ.update(env)
        os.execvp(command[0], command)
    except Exception as exc:  # noqa: BLE001 - any failure is a dead pane with status 127
        message = " ".join(f"tether launch: {type(exc).__name__}: {exc}".split())
        print(message, file=sys.stderr, flush=True)
    os._exit(127)


if __name__ == "__main__":
    main()
