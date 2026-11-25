"""The first process in a session's pane: `python -I -m wm_agent.launch <spec>`.

Owner text, the cwd and env values never travel as tmux arguments (its lexer eats a trailing `;`);
they come in a 0600 JSON spec `{argv, cwd, env}` that this reads, removes and execs, so the pane
pid IS the `claude` pid. Stdlib only, nothing from the rest of the package.
"""
import json
import os
import sys
from typing import NoReturn

# What Claude Code, its hooks and an IDE's terminal set for a child, and Tether's launcher for the
# agent: one session's identity, never configuration. The tmux server keeps the environment of
# whatever started it, and one started from inside a Claude Code shell would hand these to every
# pane's claude. A denylist, so what the owner sets on purpose (ANTHROPIC_BASE_URL,
# CLAUDE_CODE_USE_BEDROCK, a proxy, a CA, GIT_EDITOR) still reaches claude.
SESSION_SCOPED = (
    "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PID",
    "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_CHILD_NOTES_DIR", "CLAUDE_CODE_MESSAGING_SOCKET",
    "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_EXECPATH",
    "CLAUDE_CODE_VERSION", "CLAUDE_EFFORT", "CLAUDE_PLUGIN_DATA", "CLAUDE_PLUGIN_ROOT",
    "CLAUDE_PROJECT_DIR", "CLAUDE_ENV_FILE", "CLAUDE_CODE_SSE_PORT", "AI_AGENT",
    "WM_LAUNCHER_PID",
)


def main(argv: list[str] | None = None) -> NoReturn:
    args = sys.argv[1:] if argv is None else argv
    try:
        (spec_path,) = args
        with open(spec_path) as handle:
            spec = json.load(handle)
        os.unlink(spec_path)
        command, cwd, env = spec["argv"], spec["cwd"], spec["env"]
        os.chdir(cwd)
        # dropped before the spec's own values, so a name the spec sets still wins
        for name in SESSION_SCOPED:
            os.environ.pop(name, None)
        os.environ.update(env)
        os.execvp(command[0], command)
    except Exception as exc:  # noqa: BLE001 - any failure is a dead pane with status 127
        message = " ".join(f"tether launch: {type(exc).__name__}: {exc}".split())
        print(message, file=sys.stderr, flush=True)
    os._exit(127)


if __name__ == "__main__":
    main()
