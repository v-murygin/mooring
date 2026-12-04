# The `tether` command line

`tether` is the agent's command line. It runs on a Mac, installs from the `agent/` package, and is both the interface a person types at and the interface the Mac app calls with `--json`.

```
tether <command> [arguments]
tether --version
tether --help
```

- `wm` is installed as a second name for the same program, for scripts that still call it.
- `tether --version` prints `tether <version>`.
- `tether --help` (or `-h`) lists every command. `tether <command> --help` prints that command's one-line usage and does nothing else.
- An unknown or missing command prints the list on stderr and exits 2.
- No command runs as root. Each prints "tether must not run as root" and exits 1 (with `--json`, the `root` error). The one exception is `tether hook`, which exits 0 and prints nothing, because Claude Code fires it on every event.

The commands, in the order of a Mac's life:

| Command | What it does |
|---|---|
| [`pair`](#tether-pair) | Trade a one-time code for this Mac's token |
| [`join`](#tether-join) | Ask to connect this Mac; approve it in the panel |
| [`install`](#tether-install) | Install the hooks and the LaunchAgents |
| [`agent`](#tether-agent-and-tether-watchdog) | The agent daemon (launchd runs it) |
| [`watchdog`](#tether-agent-and-tether-watchdog) | The watchdog daemon (launchd runs it) |
| [`hook`](#tether-hook) | Claude Code's hook entry point (not run by hand) |
| [`run`](#tether-run) | Start `claude` as a tracked session of this Mac |
| [`ask`](#tether-ask) | Inside a session: ask the owner a question |
| [`report`](#tether-report) | Inside a session: send a final report |
| [`meta`](#tether-meta) | Inside a session: label it |
| [`status`](#tether-status) | The agent, the watchdog and power on this Mac |
| [`doctor`](#tether-doctor) | Check the install and the agent, with a fix for each failure |
| [`ctl`](#tether-ctl) | Start, stop, restart or update the agent's launchd job |
| [`config`](#tether-config) | Read or change `config.toml` |
| [`tools`](#tether-tools) | The programs the agent uses |
| [`accounts`](#tether-accounts) | Switch the active cswap account |
| [`machine`](#tether-machine) | Rename this Mac on the platform |

## `--json`

Every command the Mac app calls takes `--json`: `pair`, `join`, `status`, `doctor`, `ctl`, `config`, `tools`, `accounts` and `machine`. With it the command prints JSON on stdout and nothing else, and the exit code still tells success from failure.

- **One object.** Most commands print one line, `{"v": 1, "ok": true, ...}` on success or `{"v": 1, "ok": false, "error": {"code", "message"}, ...}` on failure. The `message` is meant to be shown as is; the `code` is what a program branches on. The codes and their texts are in [Error codes](#error-codes).
- **A stream.** `join` and `tools run` print one JSON object per line while they work, ending with a line whose `t` is `done`.
- **The shape is a contract.** Every answer has a fixture in [`mac/Contract/`](../../mac/Contract) that the agent's tests and the app's tests both read. See [the Mac app contract](protocol.md#the-mac-app-contract).

Exit codes: 0 on success, 1 on a failure, 2 on a usage error (a missing argument, a bad server URL), 4 when another `tether` action holds the control lock.

## `tether pair`

```
tether pair <code> --server <url> [--json]
```

Trades a one-time pairing code, made in the panel under Machines > Add machine, for this Mac's machine token, and saves it to the credentials file (mode 0600). Pairing again replaces the earlier pairing.

| Argument | Meaning |
|---|---|
| `<code>` | The pairing code from the panel (single use, valid for 10 minutes) |
| `--server <url>` | `https://<host>`, or `http://127.0.0.1:<port>` or `http://localhost:<port>` for a local stack. Required |
| `--json` | Print `{"v": 1, "ok": true, "machine_id", "server", "replaced_machine_id"}` |

Errors: `bad_server` (exit 2), `unreachable`, `refused`, `bad_answer`.

## `tether join`

```
tether join --server <url> --name <name> [--json]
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

## `tether install`

```
tether install [--watchdog] [--alias] [--launcher <path> | --no-launcher]
```

Run after `pair` or `join`. It:

1. writes the fast-path hook script;
2. merges Tether's hook entries and its [guard rules](../security.md#sessions-and-the-key-file) into `~/.claude/settings.json` (a backup of the file first, every other hook and rule untouched);
3. writes the agent's LaunchAgent and loads it into the `gui/<uid>` domain.

| Flag | Meaning |
|---|---|
| `--watchdog` | Also install the watchdog's LaunchAgent, and tell the platform the watchdog is installed |
| `--alias` | Add `alias claude='tether run'` to `~/.zshrc` (a missing line is added, an older spelling of it is replaced) |
| `--launcher <path>` | Start both jobs through this Tether app's launcher (`agent-launcher`); the path is checked and a path that is not a Tether launcher is refused with `bad_launcher` |
| `--no-launcher` | Start both jobs as `tether` directly |

Run from the agent built into Tether.app, `install` first links `~/.local/bin/tether` and `wm` to it (replacing a link, refusing a regular file).

`--launcher` and `--no-launcher` exclude each other, and the choice is remembered. Without either flag an existing job keeps its shape. `install` takes the control lock, so it exits 4 with the `busy` message while another action runs. It prints text only; it has no `--json`.

## `tether agent` and `tether watchdog`

```
tether agent
tether watchdog
```

The two long-running processes. launchd starts them; a person does not. `agent` is the daemon described in [protocol](protocol.md): heartbeat, command claims, event forwarding and the panel websocket. `agent` refuses to start while the crash-loop fuse is tripped, and exits 0 when the Mac is not paired. `watchdog` restarts a hung agent, carries the owner's start, stop, restart and update commands to it, and lets the Mac sleep again when it finds the agent gone while it held `SleepDisabled` for remote access. Both are covered in [the agent README](../../agent/README.md).

## `tether hook`

```
tether hook <event>
```

Claude Code runs it for every hook event `install` registered. It reads the event payload on stdin, keeps only an allowlist of fields (no prompt text, no tool output), and appends one line to the spool. It always exits 0 and prints nothing, even when the install is broken. Do not run it by hand.

## `tether run`

```
tether run [claude arguments...]
```

Starts `claude` as a tracked session of this Mac, from the folder it is run in. Every argument goes to `claude` unchanged, and none is checked against `forbidden_modes` ([configuration.md](configuration.md)), so a forbidden mode passed here starts a session the panel and Telegram can type into. With the alias from `install --alias`, typing `claude` runs this.

- When the agent is up and the Mac is paired, the platform registers a `local` session and `tether run` attaches to its tmux session, so the session is watchable and answerable from the panel.
- When the agent is not running, the Mac is not paired or the platform cannot be reached, it starts `claude` directly and says why on stderr.
- When the platform may have received the request but did not answer in time, it does not start a second `claude`; it prints how to look for the session and exits 1.
- `tether run --help` prints the usage. For Claude Code's own help use `command claude --help`.

## `tether ask`

```
tether ask <text...>
```

Inside a Claude Code session: queues a question for the owner. The text is at most 4000 characters and holds no NUL. Outside a session it prints "tether ask must run inside a claude session" and exits 1; bad input exits 2. It prints nothing on success.

## `tether report`

```
tether report --status done|failed --summary-file <file> [--attach <json file>]...
```

Inside a session: queues a final report.

| Flag | Meaning |
|---|---|
| `--status` | `done` or `failed`. Required |
| `--summary-file` | A UTF-8 text file, at most 64 KiB. Required |
| `--attach` | A JSON file, at most 64 KiB each; repeat the flag for several |

The whole report may be at most 800 KiB once encoded. A file that is too large, unreadable, not UTF-8, holds NUL or (for `--attach`) is not valid JSON exits 2.

The notice quotes the first 600 characters of the summary. In Telegram, a longer summary also arrives whole as a file, `report-<session id>.md` ([how](../sessions.md#how-a-message-reads)).

## `tether meta`

```
tether meta key=value...
```

Inside a session: labels it. A key matches `[a-z][a-z0-9_]{0,31}`; a value is at most 200 characters with no NUL. Bad input exits 2.

## `tether status`

```
tether status [--json]
```

What this Mac knows without asking the platform: the version, whether it is paired, the agent's and the watchdog's launchd jobs, the crash-loop fuse, how long ago the agent and the watchdog were alive, the agent's own status file (core and panel link, sessions, accounts, roots, keep awake and remote access), whether a restart is needed, power, and whether another action is running.

With `--json` the answer is the object in [`mac/Contract/wm-status-v1.json`](../../mac/Contract/wm-status-v1.json). Its `commands` list names the optional commands this version has (`accounts switch`, `install --launcher`, `join`, `machine rename`, `tools latest`); the app turns a feature on only when its entry is there.

## `tether doctor`

```
tether doctor [--json]
```

Runs about 28 checks of the install and the agent: the executable launchd runs, pairing, the LaunchAgents, the launcher, whether the agent is loaded, running and alive, the fuse, the version, the watchdog, whether core answers and accepts the token, the panel link, the hooks, the fast hook, the tools, roots, the console session and keep awake. Each has an `id`, a severity (`error`, `warn` or `info`), a `title`, a `detail` and a `fix` (an action the app offers, a line of text, or none).

The exit code is 0 when no check of severity `error` fails, and 1 otherwise. `--json` prints `{"v": 1, "ok": <bool>, "checks": [...]}` in both cases (see [`wm-doctor-v1.json`](../../mac/Contract/wm-doctor-v1.json)).

## `tether ctl`

```
tether ctl start|stop|restart|update <tag> [--json]
```

Controls the agent's launchd job.

| Action | Does |
|---|---|
| `start` | Clears the crash-loop fuse, enables the job and starts it (loads it first when it is not loaded) |
| `stop` | Disables the job and unloads it, so the watchdog does not bring it back |
| `restart` | Clears the crash-loop fuse and restarts a loaded job; a job that is not loaded fails with `not_loaded` |
| `update <tag>` | Installs the release `<tag>` (`vX.Y.Z`) with `uv tool install`, then restarts the agent and the watchdog |

`update` takes a tag and no other action does. The agent built into Tether.app refuses it with the `bundled` error: it is updated with the app. The watchdog is restarted along with the agent. The answer is `{"v": 1, "ok", "action", "detail"}`, with `error` on a failure.

Errors: `busy` (exit 4), `not_loaded`, `launchd_unanswered`, `launchctl_failed`, `background_disabled`, `bad_tag`, `no_install_source`, `install_failed`, `bundled` (the agent ships inside Tether.app).

## `tether config`

```
tether config get [--json]
tether config set <key> <json value> [--json]
```

Reads or changes `config.toml` one key at a time. A write keeps every key the file holds, refuses a file with a key `tether` does not manage, and keeps a backup of a file whose text it would not have written itself. The file's location and keys are in [configuration](configuration.md).

`get` prints the path, whether the file exists, and the effective settings: `roots`, `roots_effective`, `models`, `forbidden_modes` and `keep_awake`.

`set` takes a key and a JSON value:

| Key | Value | Takes effect |
|---|---|---|
| `roots` | A JSON list of at most 20 folders | After an agent restart |
| `keep_awake.when` | `"off"`, `"sessions"` or `"always"` | Within 5 seconds |
| `keep_awake.power` | `"ac"` or `"any"` | Within 5 seconds |
| `keep_awake.display` | `"allow"` or `"on"` | Within 5 seconds |
| `keep_awake.lid` | `"off"`, `"sessions"` or `"always"` | Within 5 seconds |
| `keep_awake.battery_floor` | `"10"`, `"20"`, `"30"`, `"40"` or `"50"` | Within 5 seconds |

```
tether config set roots '["/Users/me/Development"]'
tether config set keep_awake.when '"always"'
```

The `--json` answer of `set` is `{"v": 1, "ok", "key", "value", "applies": "restart"|"live", "warnings": [...]}`. A folder inside Desktop, Documents, Downloads, iCloud Drive or an external disk adds a warning, because macOS protects those folders.

Errors: `bad_key`, `bad_value`, `config_unreadable`, `config_unknown_key`.

## `tether tools`

```
tether tools [--json]
tether tools latest [--json]
tether tools run <tool> <action> [--json]
tether tools prepare cswap [--json]
```

The programs the agent uses: `claude`, `cswap`, `tmux`, `uv`, `git`, `gh` and `brew`.

| Form | Does |
|---|---|
| `tether tools` | Lists each tool: whether it is found, where, its version, who manages it, the newest version known from the last check, and the actions offered |
| `tether tools latest` | Checks for newer versions first, then lists |
| `tether tools run <tool> <action>` | Runs one action from the list, one at a time under the control lock (900 s limit) |
| `tether tools prepare cswap` | Lists cswap's accounts from this login session, so a Keychain prompt can be answered at the Mac's own screen |

The actions are `install`, `update`, `signin` and `check`, and which ones a tool offers depends on whether it is found and how it was installed (`tether tools` shows them). `run` ends every outcome with one `done` event; with `--json` it streams lines of `start`, `line` (the program's output, cleaned of terminal escapes) and `done` (`ok`, `exit`, `seconds`, `error`, and the tool's row). Updating `tmux` is refused while a session runs.

`prepare cswap` works only from the Mac's own console session, not over SSH.

Errors: `unknown_tool`, `no_action`, `sessions_live`, `timeout`, `cancelled`, `busy` (exit 4), `not_console`, `cswap_failed`, `latest_failed`.

## `tether accounts`

```
tether accounts switch <number> [--json]
```

Makes cswap account `<number>` the active one, then tells the agent to read the accounts again. The answer is `{"v": 1, "ok": true, "account", "changed"}`; `changed` is `false` when the account was already active.

Errors: `cswap_missing`, `bad_account`, `switch_failed`.

## `tether machine`

```
tether machine rename <name> [--json]
```

Renames this Mac on the platform. The answer is `{"v": 1, "ok": true, "machine_id", "name"}`.

Errors: `not_paired`, `bad_name`, `name_taken`, `unreachable`, `refused`, `bad_answer`.

## Error codes

Every `--json` failure carries `error.code` and `error.message`. The full table, with the `{placeholders}` each message fills, is `ERRORS` in [`agent/wm_agent/cliout.py`](../../agent/wm_agent/cliout.py) and is mirrored by [`mac/Contract/wm-errors-v1.json`](../../mac/Contract/wm-errors-v1.json), which the app reads.

| Code | Meaning |
|---|---|
| `root` | `tether` was run as root |
| `busy` | Another `tether` action holds the control lock |
| `not_paired` | This Mac has no credentials |
| `bad_server`, `unreachable`, `refused`, `bad_answer` | The platform URL is not accepted, did not answer, refused the request, or answered unexpectedly |
| `not_loaded`, `launchd_unanswered`, `launchctl_failed`, `background_disabled` | A launchd job is missing, did not answer, failed, or is blocked in System Settings |
| `bad_tag`, `no_install_source`, `install_failed`, `bundled` | An update could not be installed (`bundled`: the agent ships inside Tether.app) |
| `bad_key`, `bad_value`, `config_unreadable`, `config_unknown_key` | `config` refused the key, the value or the file |
| `unknown_tool`, `no_action`, `sessions_live`, `timeout`, `cancelled`, `not_console`, `cswap_failed`, `latest_failed` | `tools` could not do what was asked |
| `bad_launcher` | `install --launcher` got a path that is not a Tether launcher |
| `cswap_missing`, `bad_account`, `switch_failed` | `accounts switch` could not switch |
| `bad_name`, `name_taken` | `machine rename` or `join` was refused for the name |
| `join_unsupported`, `join_busy`, `join_denied`, `join_expired` | A `join` request could not be made or was not approved |
