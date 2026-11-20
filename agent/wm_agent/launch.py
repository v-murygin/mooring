"""The first process in a session's pane: `python -I -m wm_agent.launch <spec>`.

tmux's argument lexer eats a trailing `;` from any argv item and its `\\;` escape
is lossy, so the owner's text (prompt, title), the cwd and env values never
travel as tmux arguments. They travel in a 0600 JSON spec `{argv, cwd, env}`;
this reads it, removes it, changes to the cwd, adds the env and execs the argv.
The exec keeps the pid, so the pane pid tmux reports IS the `claude` pid.

Stdlib only, and nothing is imported from the rest of the package, so this
starts the same way whatever the agent's own state is.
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
        message = " ".join(f"wm launch: {type(exc).__name__}: {exc}".split())
        print(message, file=sys.stderr, flush=True)
    os._exit(127)


if __name__ == "__main__":
    main()
