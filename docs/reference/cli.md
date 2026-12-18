# The `mooring` command line

`mooring` is the agent's command line. It runs on a Mac, installs from the `agent/` package, and is both the interface a person types at and the interface the Mac app calls with `--json`.

```
mooring <command> [arguments]
mooring --version
mooring --help
```

- `wm` is installed as a second name for the same program, for scripts that still call it.
- `mooring --version` prints `mooring <version>`.
- `mooring --help` (or `-h`) lists every command. `mooring <command> --help` prints that command's one-line usage and does nothing else.
- An unknown or missing command prints the list on stderr and exits 2.
- No command runs as root. Each prints "mooring must not run as root" and exits 1 (with `--json`, the `root` error). The one exception is `mooring hook`, which exits 0 and prints nothing, because Claude Code fires it on every event.

The commands, in the order of a Mac's life:

| Command | What it does |
|---|---|
| [`pair`](#mooring-pair) | Trade a one-time code for this Mac's token |
| [`join`](#mooring-join) | Ask to connect this Mac; approve it in the panel |
| [`install`](#mooring-install) | Install the hooks and the LaunchAgents |
| [`agent`](#mooring-agent-and-mooring-watchdog) | The agent daemon (launchd runs it) |
| [`watchdog`](#mooring-agent-and-mooring-watchdog) | The watchdog daemon (launchd runs it) |
| [`hook`](#mooring-hook) | Claude Code's hook entry point (not run by hand) |
| [`ask`](#mooring-ask) | Inside a session: ask the owner a question |
| [`report`](#mooring-report) | Inside a session: send a final report |
| [`meta`](#mooring-meta) | Inside a session: label it |
| [`status`](#mooring-status) | The agent, the watchdog and power on this Mac |
| [`doctor`](#mooring-doctor) | Check the install and the agent, with a fix for each failure |
| [`ctl`](#mooring-ctl) | Start, stop, restart or update the agent's launchd job |
| [`config`](#mooring-config) | Read or change `config.toml` |
| [`tools`](#mooring-tools) | The programs the agent uses |
| [`accounts`](#mooring-accounts) | Switch the active cswap account, or sign an agent's account in |
| [`agents`](#mooring-agents) | Check that a command speaks ACP before it is added as your own agent |
| [`machine`](#mooring-machine) | Rename this Mac on the platform |
| [`continue`](#mooring-continue) | Open a session handed over to this Mac in this terminal |
| [`dev`](#mooring-dev) | For development: record an agent CLI's protocol as a test fixture |

## `--json`

Every command the Mac app calls takes `--json`: `pair`, `join`, `status`, `doctor`, `ctl`, `config`, `tools`, `accounts`, `agents` and `machine`. With it the command prints JSON on stdout and nothing else, and the exit code still tells success from failure.

- **One object.** Most commands print one line, `{"v": 1, "ok": true, ...}` on success or `{"v": 1, "ok": false, "error": {"code", "message"}, ...}` on failure. The `message` is meant to be shown as is; the `code` is what a program branches on. The codes and their texts are in [Error codes](#error-codes).
- **A stream.** `join` and `tools run` print one JSON object per line while they work, ending with a line whose `t` is `done`.
- **The shape is a contract.** Every answer has a fixture in [`mac/Contract/`](../../mac/Contract) that the agent's tests and the app's tests both read. See [the Mac app contract](protocol.md#the-mac-app-contract).

Exit codes: 0 on success, 1 on a failure, 2 on a usage error (a missing argument, a bad server URL), 4 when another `mooring` action holds the control lock.

## `mooring pair`

```
mooring pair <code> --server <url> [--json]
```

Trades a one-time pairing code, made in the panel under Machines > Add machine, for this Mac's machine token, and saves it to the credentials file (mode 0600). Pairing again replaces the earlier pairing.

| Argument | Meaning |
|---|---|
| `<code>` | The pairing code from the panel (single use, valid for 10 minutes) |
| `--server <url>` | `https://<host>`, or `http://127.0.0.1:<port>` or `http://localhost:<port>` for a local stack. Required |
| `--json` | Print `{"v": 1, "ok": true, "machine_id", "server", "replaced_machine_id"}` |

Errors: `bad_server` (exit 2), `unreachable`, `refused`, `bad_answer`.

## `mooring join`

```
mooring join --server <url> --name <name> [--json]
```

Connects this Mac without a code. The command sends a request to the panel and shows a short fingerprint, for example `BRW6-K5HH`. Approve "New Mac `<name>` wants to connect" in the panel, only when it shows the same fingerprint. The command waits until the request is approved, denied or expired, and ends the request if it is stopped with Ctrl-C or SIGTERM.

| Argument | Meaning |
|---|---|
| `--server <url>` | As for `pair`. Required |
| `--name <name>` | The name this Mac gets in the panel. Required |
| `--json` | Stream JSON lines (below) |

With `--json` the stream has three kinds of line, told apart by `t`:

| `t` | Fields | When |
|---|---|---|
| `request` | `id`, `fingerprint`, `expires_at`, `server` | The request is made and waits for approval |
| `waiting` | `reachable` | The platform stopped (`false`) or started (`true`) answering while the request waits |
| `done` | `ok`, `machine_id`, `name`, `replaced_machine_id`, `error` | The last line. On failure `error` is `{code, message}` |

Errors: `bad_server` (exit 2), `unreachable`, `refused`, `bad_answer`, `bad_name`, `name_taken`, `join_unsupported`, `join_busy`, `join_denied`, `join_expired`.

## `mooring install`

```
mooring install [--watchdog] [--launcher <path> | --no-launcher]
```

Run after `pair` or `join`. It:

1. writes the fast-path hook script;
2. merges Mooring's hook entries and its [guard rules](../security.md#sessions-and-the-key-file) into `~/.claude/settings.json` (a backup of the file first, every other hook and rule untouched);
3. writes the agent's LaunchAgent and loads it into the `gui/<uid>` domain.

| Flag | Meaning |
|---|---|
| `--watchdog` | Also install the watchdog's LaunchAgent, and tell the platform the watchdog is installed |
| `--launcher <path>` | Start both jobs through this Mooring app's launcher (`agent-launcher`); the path is checked and a path that is not a Mooring launcher is refused with `bad_launcher` |
| `--no-launcher` | Start both jobs as `mooring` directly |

Run from the agent built into Mooring.app, `install` first links `~/.local/bin/mooring` and `wm` to it (replacing a link, refusing a regular file).

`--launcher` and `--no-launcher` exclude each other, and the choice is remembered. Without either flag an existing job keeps its shape. `install` takes the control lock, so it exits 4 with the `busy` message while another action runs. It prints text only; it has no `--json`.

## `mooring agent` and `mooring watchdog`

```
mooring agent
mooring watchdog
```

The two long-running processes. launchd starts them; a person does not. `agent` is the daemon described in [protocol](protocol.md): heartbeat, command claims, event forwarding and the panel websocket. `agent` refuses to start while the crash-loop fuse is tripped, and exits 0 when the Mac is not paired. `watchdog` restarts a hung agent, carries the owner's start, stop, restart and update commands to it, and lets the Mac sleep again when it finds the agent gone while it held `SleepDisabled` for remote access. Both are covered in [the agent README](../../agent/README.md).

## `mooring hook`

```
mooring hook <event>
```

Claude Code runs it for every hook event `install` registered. It reads the event payload on stdin, keeps only an allowlist of fields (no prompt text, no tool output), and appends one line to the spool. It always exits 0 and prints nothing, even when the install is broken. Do not run it by hand.

## `mooring ask`

```
mooring ask <text...>
```

Inside a Claude Code session: queues a question for the owner. The text is at most 4000 characters and holds no NUL. Outside a session it prints "mooring ask must run inside a claude session" and exits 1; bad input exits 2. It prints nothing on success.

## `mooring report`

```
mooring report --status done|failed --summary-file <file> [--attach <json file>]...
```

Inside a session: queues a final report.

| Flag | Meaning |
|---|---|
| `--status` | `done` or `failed`. Required |
| `--summary-file` | A UTF-8 text file, at most 64 KiB. Required |
| `--attach` | A JSON file, at most 64 KiB each; repeat the flag for several |

The whole report may be at most 800 KiB once encoded. A file that is too large, unreadable, not UTF-8, holds NUL or (for `--attach`) is not valid JSON exits 2.

The notice quotes the first 600 characters of the summary. In Telegram, a longer summary also arrives whole as a file, `report-<session id>.md` ([how](../sessions.md#how-a-message-reads)).

## `mooring meta`

```
mooring meta key=value...
```

Inside a session: labels it. A key matches `[a-z][a-z0-9_]{0,31}`; a value is at most 200 characters with no NUL. Bad input exits 2.

## `mooring status`

```
mooring status [--json]
```

What this Mac knows without asking the platform: the version, whether it is paired, the agent's and the watchdog's launchd jobs, the crash-loop fuse, how long ago the agent and the watchdog were alive, the agent's own status file (core and panel link, sessions, the agents and their accounts, cswap's read, roots, keep awake and remote access), whether a restart is needed, power, and whether another action is running.

With `--json` the answer is the object in [`mac/Contract/wm-status-v1.json`](../../mac/Contract/wm-status-v1.json). Its `commands` list names the optional commands this version has (`accounts signin`, `accounts switch`, `continue`, `install --launcher`, `join`, `machine rename`, `tools latest`); the app turns a feature on only when its entry is there.

## `mooring doctor`

```
mooring doctor [--json]
```

Runs the checks of the install and the agent: the executable launchd runs, pairing, the LaunchAgents, the launcher, whether the agent is loaded, running and alive, the fuse, the version, the watchdog, whether core answers and accepts the token, the panel link, the hooks, the fast hook, the agents, the tools, roots, the console session and keep awake. Each has an `id`, a severity (`error`, `warn` or `info`), a `title`, a `detail` and a `fix` (an action the app offers, a line of text, or none).

The agents' checks come three per built-in agent, in the registry's order (`claude`, `codex`, `hermes`, `agy`, `opencode`), then two for the Codex folders and one for the owner's `custom_agents`:

| Check | Severity | Fails when | Fix |
|---|---|---|---|
| `tool_<agent>` | `error` for Claude, `info` for the others | Claude Code is not found, or the running agent offers an agent mooring cannot find. Any other agent not installed passes: its sessions are not offered | `tool:<agent>`, Install |
| `agent_version_<agent>` | `warn` | The installed version is older than the agent's minimum (Hermes 0.23.4, agy 1.5.0); an agent with no minimum passes | `tool:<agent>:update`, Update |
| `signed_in_<agent>` | `warn` | The agent's catalog entry in `status.json` says it is signed out. Unknown while the agent is not running or has not asked it yet. Codex passes with a note while its folders are listed in `accounts`: `codex_signed_in` judges them, so one signed-out folder gives one warning | `signin:<agent>:<id>`, Sign In (Claude's id is cswap's active account) |
| `codex_homes` | `error` | A folder of `codex_homes` is not an absolute, readable folder (passes when Codex is not installed) | `open_settings:agents:codex` |
| `codex_signed_in` | `warn` | A Codex folder is signed out; the detail names each one and its folder | `signin:codex:<id>`, Sign In for the first |
| `custom_agents` | `warn` | An entry of `custom_agents` does not read ("<name> is not used: <reason>"), an agent's command is not found on the agent's PATH, or the agent's last probe of it says it asks to sign in first. One that is off is not judged; one the agent has not asked yet passes as unknown; none added passes | `open_settings:agents` |

The exit code is 0 when no check of severity `error` fails, and 1 otherwise. `--json` prints `{"v": 1, "ok": <bool>, "checks": [...]}` in both cases (see [`wm-doctor-v1.json`](../../mac/Contract/wm-doctor-v1.json)).

## `mooring ctl`

```
mooring ctl start|stop|restart|update <tag> [--json]
```

Controls the agent's launchd job.

| Action | Does |
|---|---|
| `start` | Clears the crash-loop fuse, enables the job and starts it (loads it first when it is not loaded) |
| `stop` | Disables the job and unloads it, so the watchdog does not bring it back |
| `restart` | Clears the crash-loop fuse and restarts a loaded job; a job that is not loaded fails with `not_loaded` |
| `update <tag>` | Installs the release `<tag>` (`vX.Y.Z`) with `uv tool install`, then restarts the agent and the watchdog |

`update` takes a tag and no other action does. The agent built into Mooring.app refuses it with the `bundled` error: it is updated with the app. The watchdog is restarted along with the agent. The answer is `{"v": 1, "ok", "action", "detail"}`, with `error` on a failure.

Errors: `busy` (exit 4), `not_loaded`, `launchd_unanswered`, `launchctl_failed`, `background_disabled`, `bad_tag`, `no_install_source`, `install_failed`, `bundled` (the agent ships inside Mooring.app).

## `mooring config`

```
mooring config get [--json]
mooring config set <key> <json value> [--json]
```

Reads or changes `config.toml` one key at a time. A write keeps every key the file holds, refuses a file with a key `mooring` does not manage, and keeps a backup of a file whose text it would not have written itself. The file's location and keys are in [configuration](configuration.md).

`get` prints the path, whether the file exists, and the effective settings: `roots`, `roots_effective`, `forbidden_modes`, `claude_api_key`, `codex_homes` (each folder with `~` expanded; `["~/.codex"]` expanded when the file names none), `disabled_agents`, `custom_agents` (with their `env`, read only on this Mac), `skipped_agents` (`[{name, reason}]`, the entries of `custom_agents` the agent does not use; `name` is `#<n>` for an entry without one) and `keep_awake`.
`set` takes a key and a JSON value:

| Key | Value | Takes effect |
|---|---|---|
| `roots` | A JSON list of at most 20 folders | After an agent restart |
| `codex_homes` | A JSON list of at least one absolute folder (`~` expands); none twice, a symlink to a listed folder counts as the same one; a folder need not exist yet | After an agent restart |
| `claude_api_key` | `true` or `false` | After an agent restart |
| `disabled_agents` | A JSON list of agent ids; `claude` is refused ("Claude cannot be turned off") | At the next heartbeat |
| `custom_agents` | A JSON list of objects `{name, label, command, args, env}` ([configuration](configuration.md)); written as inline tables. The answer's `value` is the list of names only, never an `env` value | After an agent restart |
| `keep_awake.when` | `"off"`, `"sessions"` or `"always"` | Within 5 seconds |
| `keep_awake.power` | `"ac"` or `"any"` | Within 5 seconds |
| `keep_awake.display` | `"allow"` or `"on"` | Within 5 seconds |
| `keep_awake.lid` | `"off"`, `"sessions"` or `"always"` | Within 5 seconds |
| `keep_awake.battery_floor` | `"10"`, `"20"`, `"30"`, `"40"` or `"50"` | Within 5 seconds |

```
mooring config set roots '["/Users/me/Development"]'
mooring config set keep_awake.when '"always"'
```

The `--json` answer of `set` is `{"v": 1, "ok", "key", "value", "applies": "restart"|"live", "warnings": [...]}`. A folder inside Desktop, Documents, Downloads, iCloud Drive or an external disk adds a warning, because macOS protects those folders.

Errors: `bad_key`, `bad_value`, `config_unreadable`, `config_unknown_key`.

## `mooring tools`

```
mooring tools [--json]
mooring tools latest [--json]
mooring tools run <tool> <action> [--json]
mooring tools prepare cswap [--json]
```

The programs the agent uses: the agents `claude`, `codex`, `hermes`, `agy` and `opencode`, then `cswap`, `tmux`, `uv`, `git`, `gh` and `brew`. Each row carries a `group`: `agent` (the five agents), `accounts` (`cswap`), `system` (`tmux`) or `helper` (`uv`, `git`, `gh`, `brew`). `uv` is listed only for an agent installed with uv, not the one inside Mooring.app, and `brew` only while it is missing and a missing `tmux` or `gh` needs it. Only Claude Code is required; the other agents are optional.

Each agent has `install`, `update` and `signin`. Install is the vendor's installer line from its site (`curl ... | sh` or `| bash`), shown in full before it runs. Update is the agent's own command (`claude update`, `hermes update`, `agy update`) or, for Codex and OpenCode, the installer run again; it is offered only for an install the vendor's installer made. Sign in is a copy line to run in Terminal: `codex login`, `hermes model`, `agy acp --login`, `opencode auth login`.

| Form | Does |
|---|---|
| `mooring tools` | Lists each tool: whether it is found, where, its version, who manages it, the newest version known from the last check, and the actions offered |
| `mooring tools latest` | Checks for newer versions first, then lists |
| `mooring tools run <tool> <action>` | Runs one action from the list, one at a time under the control lock (900 s limit) |
| `mooring tools prepare cswap` | Lists cswap's accounts from this login session, so a Keychain prompt can be answered at the Mac's own screen |

The actions are `install`, `update`, `signin` and `check`, and which ones a tool offers depends on whether it is found and how it was installed (`mooring tools` shows them). `run` ends every outcome with one `done` event; with `--json` it streams lines of `start`, `line` (the program's output, cleaned of terminal escapes) and `done` (`ok`, `exit`, `seconds`, `error`, and the tool's row). Updating `tmux` is refused while a session runs.

`prepare cswap` works only from the Mac's own console session, not over SSH.

Errors: `unknown_tool`, `no_action`, `sessions_live`, `timeout`, `cancelled`, `busy` (exit 4), `not_console`, `cswap_failed`, `latest_failed`.

## `mooring accounts`

```
mooring accounts switch <number> [--json]
mooring accounts signin <agent> <id>
```

`switch` makes cswap account `<number>` the active one, then tells the agent to read the accounts again. The answer is `{"v": 1, "ok": true, "account", "changed"}`; `changed` is `false` when the account was already active.

Errors: `cswap_missing`, `bad_account`, `switch_failed`.

`signin` signs account `<id>` (from 1) of `<agent>` in, in the terminal it runs in; the Mac app's Sign In opens it in Terminal. It replaces itself with the agent's own sign-in, never through a shell, with every `WM_*` variable removed from the environment and nothing else changed:

| Agent | What runs |
|---|---|
| `codex` | `codex login` with `CODEX_HOME` set to the `<id>`-th folder of `codex_homes` |
| `claude` | `cswap run <id> --share-history -- claude` (only `claude` for account 1 without cswap); type `/login` in it |
| `hermes`, `agy`, `opencode` | `hermes model`, `agy acp --login`, `opencode auth login`; each has one account, 1 |

It exits 2 with one line on stderr, and runs nothing, for an agent outside the registry, an id that is not a positive integer or is past the agent's accounts (cswap's list, `codex_homes`), and an agent that is not installed. A `claude` sign-in whose cswap cannot list its accounts (it cannot be run, or fails) is refused the same way. It exits 1, with one line, when the exec itself fails.

## `mooring agents`

```
mooring agents check [--env NAME=VALUE]... [--json] -- <command> [args]
```

`check` tells whether `<command>` speaks ACP, before it is added to `custom_agents` ([configuration](configuration.md)). It runs the probe the heartbeat runs for an ACP agent: `initialize` and one `session/new` in a scratch folder of the agent's state, no prompt, cut off by the probe's timeout. The command is looked up on the agent's PATH; each `--env` is set for it alone. The answer is `{"v": 1, "ok": true, "works", "version", "signed_in", "models", "modes", "error"}`: `works` is whether it answered as an ACP agent, `models` the labels the agent offers (one, "Agent's default", when it lists none), `error` a sentence for the owner when the command is not found, does not answer as an ACP agent, or asks to sign in first. An env value never appears in the answer.

Errors: `bad_value` for an `--env` that is not `NAME=VALUE`.

## `mooring machine`

```
mooring machine rename <name> [--json]
```

Renames this Mac on the platform. The answer is `{"v": 1, "ok": true, "machine_id", "name"}`.

Errors: `not_paired`, `bad_name`, `name_taken`, `unreachable`, `refused`, `bad_answer`.

## `mooring continue`

```
mooring continue <session>
```

Opens a session of this Mac in this terminal: the conversation the panel ran headless goes on in an interactive `claude`, or `codex` for a Codex session, as the same session in the panel ([Continue on the Mac](../sessions.md)).

- **A handed-over session opens at once.** After Continue on the Mac the agent keeps a handoff record for the session ([files](configuration.md#files-on-a-mac)). The command changes into the session's folder, removes the `WM_*` variables from its environment and removes the handoff record (it is put back when the exec fails) and runs `claude --resume <conversation id>` in place of itself; for a session pinned to a cswap account, `cswap run <n> --share-history -- claude --resume <conversation id>`; for a Codex session, `codex resume <thread id>` with `CODEX_HOME` set to the session's account folder (the first of `codex_homes` for a session without one); for an ACP agent's session (Hermes, agy, OpenCode), the command its profile names with the conversation id in it (`hermes --resume <id>`, `agy --conversation <id>`, `opencode --session <id>`), without the variables its launch removes; for an agent whose profile names none, the command says that the agent cannot continue a session in a terminal and exits 1. It refuses when that folder is gone, when the session is pinned and cswap is not installed, or when a Codex session's account is past `codex_homes`, and when `claude`, `codex`, `cswap` or an ACP agent cannot be run it prints "could not run <command>: <reason>" and exits 1. No shell runs: the command is a list of ids.
- **A running platform session is handed over first.** With no record, the command asks the platform for Continue on the Mac with this Mac's token, prints "Waiting for session <n> to finish its turn" (or "to stop" for an idle session) and checks for the record every second, with no time limit; then it opens the session as above. Every 5 s it also asks the platform whether the handoff still goes: when the stop expired, gave up or a Stop cancelled it, it prints "Session <n> was not stopped and still runs in the panel: run mooring continue <n> to ask again" or "Session <n> ended (<reason>) and does not continue on this Mac" and exits 1. When the platform reads the session ended on this Mac 3 times (about 15 s) and still no record came, it prints "Session <n> ended on this Mac; the command to continue it is shown in the panel" and exits 1. A platform it cannot reach during the wait changes nothing. Ctrl-C, also while the request is on its way, stops the command and exits 130; the handoff stays asked for, and the session still moves to this Mac once its turn ends. The record works with the platform unreachable, the request does not: the command then says so and does nothing. When the request went out and no answer came back (a timeout), it says the request may have reached the platform and to run `mooring continue <session>` again to check. A refusal prints the platform's reason (the session ended, is still starting, or was started by hand), and exits 1.
- `<session>` is the session number, digits only; anything else is a usage error (exit 2).

## `mooring dev`

```
mooring dev record --out <file> [--script <file> [--set <name>=<value>]...] [--agent <name>]
                  [--cli-version <v>] [--ignore-key <key>]... [--redact <regex>]... -- <command...>
mooring dev redact <file> [--redact <regex>]...
```

For development: records what an agent CLI (such as `codex app-server`) sends and accepts on its stdio, as a fixture for the agent's tests ([Recording an agent's protocol](../development.md#recording-an-agents-protocol)). It touches nothing of the agent's own: no config, state or LaunchAgents.

- **`record` runs `<command>` as a child** and sits between it and the terminal. Each line read from stdin goes to the child, each line the child prints goes to stdout, and both are written to `--out` as they happen, one JSON record per line: `{"t": <seconds since start>, "dir": "in" | "out", "line": "..."}`, then `{"dir": "in", "eof": true}` when the child's stdin closes and `{"exit": <code or null>}` last; nothing is written after it. The first line is a header: `agent` (`--agent`, else the command's name), `cli_version`, `recorded_at`, `argv`, `ignore_keys` (the keys a replay leaves out when it compares what a client sends) and `redacted_sha256`, the SHA-256 of each word the redactor replaced as a name, so the fixture tests can check none is left without the fixture holding them. The file is created readable by its owner only (0600). The child's stderr passes through and is not recorded; output that is not UTF-8 is recorded with replacement characters.
- **`--script <file>` drives the child** instead of the terminal: one JSON object per line, `#` lines skipped. An object with `method` or `id` is sent. `{"$wait": {"<dotted path>": <value>, ...}, "$save": {"<name>": "<dotted path>"}, "$timeout": <seconds>}` waits for the earliest output line not taken by an earlier wait whose paths hold those values (default 120 s) and saves values from it; a wait on `id` without `method` takes only an answer, never a request of the child's with the same id. `{"$auto": {"<method>": <result>}}` answers, from then on, any request of the child's with that method that no wait takes, while a later wait runs; the Codex scripts decline every approval they do not expect, so a model that asks again never hangs a recording. `{"$sleep": <seconds>}` pauses. `"${name}"` in a later line or key is replaced by a saved value, or by a `--set <name>=<value>`; alone in a string it keeps the value's type. A wait that times out stops the script and the command exits 1. The scripts for the Codex fixtures are in `agent/tests/fixtures/codex/record/`, those for the ACP agents in `agent/tests/fixtures/acp/record/<agent>/`; an ACP script answers a `session/request_permission` by the `optionId` it is given with `--set`.
- **When the script or stdin ends,** the child's stdin is closed; a child still running after 10 s gets SIGTERM, and SIGKILL 5 s later. The exit code is the child's, or 1 when the script failed or a signal ended the child. Ctrl-C stops the child the same way, still writes the exit record and exits 130.
- **What is written is redacted, what passes through is not.** Every line is redacted before it reaches the file:
  - The value of a key whose name holds `token`, `secret`, `key`, `passw`, `auth`, `cookie`, `session` or `credential`, in any case, becomes `[REDACTED]`, whatever its type, apart from a flag or `null` and the Codex and ACP keys that hold counts, flags or capability objects (such as `inputTokens`, `requiresOpenaiAuth`, `sessionUpdate` or `sessionCapabilities`). Tokens and keys in the common vendor formats, `Bearer ...`, `Basic ...` and `Authorization: ...` become `[REDACTED]` anywhere.
  - Emails become `user-<n>@redacted`; the home folder and any `/Users/<name>` or `/home/<name>` become `/home/user`; the login name and the git author's name, in any case, become `user`; the Mac's host name, with or without `.local`, becomes `host`. The git author is read from `git config` in the folder `--set cwd=` names, else in the current folder.
  - UUIDs become `00000000-0000-4000-8000-<n>`; account ids (`accountId`, `userId` and the like) become `account-<n>`, and thread or session ids that are not UUIDs `thread-<n>`. One value gets the same placeholder throughout a recording, so ids still pair up.
  - `--redact <regex>` adds patterns whose matches become `[REDACTED]`. A JSON line is written back compact.
- **`redact` redacts a fixture again,** in place, with the same rules, the git author of the current folder and its own `--redact` patterns. A placeholder is never replaced, and a new one is numbered past the highest the file holds. It exits 1 when the file is missing or is not a fixture.
- A missing `--out`, command or `--`, or a `--set` without `=`, is a usage error (exit 2).

## Error codes

Every `--json` failure carries `error.code` and `error.message`. The full table, with the `{placeholders}` each message fills, is `ERRORS` in [`agent/wm_agent/cliout.py`](../../agent/wm_agent/cliout.py) and is mirrored by [`mac/Contract/wm-errors-v1.json`](../../mac/Contract/wm-errors-v1.json), which the app reads.

| Code | Meaning |
|---|---|
| `root` | `mooring` was run as root |
| `busy` | Another `mooring` action holds the control lock |
| `not_paired` | This Mac has no credentials |
| `bad_server`, `unreachable`, `refused`, `bad_answer` | The platform URL is not accepted, did not answer, refused the request, or answered unexpectedly |
| `not_loaded`, `launchd_unanswered`, `launchctl_failed`, `background_disabled` | A launchd job is missing, did not answer, failed, or is blocked in System Settings |
| `bad_tag`, `no_install_source`, `install_failed`, `bundled` | An update could not be installed (`bundled`: the agent ships inside Mooring.app) |
| `bad_key`, `bad_value`, `config_unreadable`, `config_unknown_key` | `config` refused the key, the value or the file |
| `unknown_tool`, `no_action`, `sessions_live`, `timeout`, `cancelled`, `not_console`, `cswap_failed`, `latest_failed` | `tools` could not do what was asked |
| `bad_launcher` | `install --launcher` got a path that is not a Mooring launcher |
| `cswap_missing`, `bad_account`, `switch_failed` | `accounts switch` could not switch |
| `bad_name`, `name_taken` | `machine rename` or `join` was refused for the name |
| `join_unsupported`, `join_busy`, `join_denied`, `join_expired` | A `join` request could not be made or was not approved |
