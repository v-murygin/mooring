# Configuration

Every setting each component reads: environment variables for the three server apps and the agent, the agent's `config.toml`, and the files Mooring keeps on a Mac. Setting these up on Coolify is [deploy.md](../deploy.md); installing a Mac is [guides/install.md](../guides/install.md).

## Server apps

A variable marked **required** stops the app at start (core, telegram) or raises at import (panel) when it is empty, with a message naming it. Secrets are marked; set them as secret, runtime-only variables.

### core

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `WM_DATABASE_URL` | yes | none | Postgres DSN, for example `postgresql://user:pass@host:5432/dbname`. Secret. Error messages mask it. |
| `WM_PANEL_TOKEN` | yes | none | Bearer token of the panel. Secret. Same value on the panel. |
| `WM_TELEGRAM_TOKEN` | yes | none | Bearer token of the telegram service. Secret. Same value on telegram and the panel. |
| `WM_SECRET_KEY` | no | unset | 32 random bytes, base64url. Encrypts the bot token saved in the panel (AES-256-GCM). Unset or malformed: everything works except saving or reading that token, and the panel says so. Secret; lives only in core's environment. Make one with `python3 -c 'import os,base64;print(base64.urlsafe_b64encode(os.urandom(32)).decode())'`. |
| `WM_PANEL_PUBLIC_URL` | yes | none | The panel's public origin, for example `https://mooring.example.com`; core builds the "Open" link of a notice from it. |
| `WM_TZ` | no | `UTC` | The owner's time zone, an IANA name such as `Europe/Berlin`: quiet hours, the clock times in notices, a schedule's zone when none is given, and the zone a schedule's rule leaves unnamed. A name the system does not know stops core at start. |
| `WM_CORE_HOST` | no | `127.0.0.1` | Bind address. The image sets `0.0.0.0`; leave it out of Coolify. |
| `WM_CORE_PORT` | no | `8000` | Listen port. |
| `WM_SCHEMA_PATH` | no | `db/schema.sql` at the repo root | The schema file applied at start. The image sets `/app/schema.sql`. |

### telegram

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `WM_CORE_URL` | yes | none | Core's base URL, `http://wm-core:8000` on the Coolify network. |
| `WM_TELEGRAM_TOKEN` | yes | none | The telegram service's bearer token for core and for the panel's input route. Secret. |
| `WM_PANEL_INTERNAL_URL` | yes | none | The panel's internal listener, `http://wm-panel:8001`. |
| `WM_PANEL_PUBLIC_URL` | yes | none | The panel's public origin, used for the "Open" buttons. |
| `WM_TELEGRAM_BOT_TOKEN` | no | unset | Bot token from BotFather. Only seeds an install that has no bot saved in the panel; once a token is saved in Settings > Telegram it is not read. Secret. |
| `WM_TELEGRAM_CHAT_ID` | no | unset | Your chat id (an integer), paired with the bot token above for the same seeding. A value that is not an integer stops the app at start. |

The app writes `/tmp/wm-telegram.alive` while its workers run; the image's `HEALTHCHECK` fails once the file is older than 60 seconds.

### panel

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `WM_CORE_URL` | yes | none | Core's base URL, `http://wm-core:8000`. |
| `WM_PANEL_TOKEN` | yes | none | Same value as core's. Secret. |
| `WM_TELEGRAM_TOKEN` | yes | none | Same value as core's. Secret. |
| `WM_ACCESS_TEAM_DOMAIN` | for the browser | empty | Cloudflare Access team domain, `<team>.cloudflareaccess.com`; the panel verifies the Access JWT against it. Without it and `WM_ACCESS_AUD` the panel starts, logs a warning, and answers 403 on every browser path ([security](../security.md#cloudflare-access)). |
| `WM_ACCESS_AUD` | for the browser | empty | The Access application AUD the JWT must carry. |
| `WM_AGENT_INSTALL` | no | empty | The agent install line the Add machine dialog shows, for example `git+https://github.com/v-murygin/mooring.git@vX.Y.Z#subdirectory=agent` (or the `git+ssh://git@github.com/...` form for a private fork). Set it to the release tag before deploying the panel. Empty: the dialog shows no install line. |
| `WM_PANEL_PUBLIC_URL` | yes | none | The panel's public origin, for example `https://mooring.example.com`, used for the browser origin check. |
| `WM_PANEL_PORT` | no | `8080` | Public listener; `/healthz` answers here. |
| `WM_PANEL_INTERNAL_PORT` | no | `8001` | Internal input listener for telegram; never routed publicly. |
| `WM_VAPID_PUBLIC_KEY` | no | empty | Web push public key, base64url. Without both keys push is off and Settings says "Push is not configured on this panel". |
| `WM_VAPID_PRIVATE_KEY` | no | empty | Web push private key, base64url. Secret. A pair that does not match is refused at start with a log line. |
| `WM_VAPID_SUBJECT` | no | `WM_PANEL_PUBLIC_URL` | The VAPID `sub` claim. A URL, never a personal address: push services see it. |

#### VAPID keys

Make the key pair once, on your Mac, without printing it; the script appends both lines to the credentials file:

```bash
uv run --with cryptography python - <<'PY'
import base64, os
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

key = ec.generate_private_key(ec.SECP256R1())
public = key.public_key().public_bytes(serialization.Encoding.X962,
                                       serialization.PublicFormat.UncompressedPoint)
private = key.private_numbers().private_value.to_bytes(32, "big")
path = os.path.expanduser("~/.credentials/mooring.env")
with open(path, "a", opener=lambda p, f: os.open(p, f, 0o600)) as out:
    out.write(f"WM_VAPID_PUBLIC_KEY={b64(public)}\nWM_VAPID_PRIVATE_KEY={b64(private)}\n")
PY
```

Copy the two values into the panel's Coolify environment (the private one as a secret) and redeploy the panel. Keep the pair: a new pair makes every stored device unusable until each turns push off and on again.

## The agent on a Mac

### Environment

The agent reads a few variables, mostly to redirect its files for tests:

| Variable | Default | Meaning |
|---|---|---|
| `WM_CONFIG_DIR` | `~/.config/workflow-murygin` | Where `credentials.json` and `config.toml` live. |
| `WM_STATE_DIR` | `~/.local/state/workflow-murygin` | Where state, logs, the spool and the alive file live. |
| `WM_SPOOL` | `<state dir>/spool` | The hook spool folder. The agent sets it for every session it starts. |
| `WM_TMUX_SOCKET` | `wm` | The private tmux socket name. |
| `CLAUDE_CONFIG_DIR` | `~/.claude` | Claude Code's own config folder; the agent reads transcripts and the enabled plugins there. `mooring install` always writes its hooks to `~/.claude/settings.json`. |

Two more are set by Mooring, not by you. The agent puts `WM_SESSION_ID` (the session's numeric id) and `WM_SPOOL` in the environment of every platform session it starts, whatever its agent, so a hook or a `mooring ask`, `report` or `meta` call inside a session knows which session it belongs to. `WM_BRIDGED` is set for the agent process of every session; `mooring hook` writes nothing when it is set. A `claude` started from inside such a session inherits it, so its hooks write nothing either and it does not show up as an external session. The Mac app's launcher passes `WM_LAUNCHER_PID` to the agent, which removes it from its own environment at start so nothing it starts inherits it.

### config.toml

`<config dir>/config.toml` is optional; a missing file means the defaults. Edit it by hand or with `mooring config set` ([cli.md](cli.md)) or the Mac app's Settings. The agent applies `keep_awake` within 5 seconds.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `roots` | list of strings | your home folder | Folders a session may start in and the panel's folder browser shows. At most 20; `~` expands. Folders inside Desktop, Documents, Downloads, iCloud Drive or external disks are protected by macOS: prefer folders outside them, such as `~/Development`. |
| `forbidden_modes` | list of strings | `[]` | Permission modes a platform start (panel, Telegram, schedule) and a live mode change refuse, for every agent, by Mooring's names; with `full` listed, sessions start without `--allow-dangerously-skip-permissions`. The names: `ask`, `auto_edit`, `plan`, `auto`, `allowed_only`, `full`. Any other name stops the agent with an error that names it. A `permissions.defaultMode` in a `settings.json` is not checked, because it is not in the argv. |
| `machine_shell` | `true`, `false` | `true` | Whether the panel may open this Mac's machine shell. `false` refuses every open, and the page says so. Read at agent start. |
| `claude_api_key` | `true`, `false` | `false` | Whether a Claude session keeps `ANTHROPIC_API_KEY` and bills the API. `false` strips it, so sessions run on the signed-in account. It concerns Claude only: a Codex or ACP agent never keeps an API key. The key reaches a session only through the environment of the agent's tmux server (`tmux -L wm`), never through a file; that server takes the agent's environment when it starts and keeps it. So put the key in the agent's environment, restart the agent, and once no session runs end the server (`tmux -L wm kill-server`) so the next start opens one that has it. The key itself never goes in this file. Read at agent start; `mooring config set claude_api_key true` sets it. |
| `codex_homes` | list of strings | `["~/.codex"]` | The Codex accounts of this Mac, one `CODEX_HOME` folder each; the first is the one a session without an account uses. Account `n` is the `n`-th folder; each must be an absolute path once `~` expands and none may be listed twice, and an empty list stops the agent. A new folder must exist before its first use: Codex refuses a `CODEX_HOME` that does not exist, so create it with `mkdir`, then sign it in with `mooring accounts signin codex <n>` in a terminal. Every Codex process Mooring starts, and the one `mooring continue` execs for a Codex session, runs without `OPENAI_API_KEY`, `CODEX_API_KEY` and `ANTHROPIC_API_KEY`. Read at agent start; `mooring config set codex_homes '["~/.codex", "~/.codex-work"]'` sets it (at least one folder, none twice, a symlink to a listed folder counts as the same). |
| `disabled_agents` | list of strings | `[]` | The agents turned off on this Mac, built-in or custom, never `claude` (`mooring config set` refuses it; a hand edit that lists it is logged and ignored, as is an id that is not of the agent shape). No new session of an off agent starts here: a new session, a Duplicate, a Fork, a Continue from History and a schedule run are refused (core's 409 `agent_off`, and the agent's own check). Its running sessions go on, and Resume of an existing session works. An unknown id is kept and ignored. Read live, at the next heartbeat. |
| `custom_agents` | list of tables | `[]` | The owner's own agents that speak ACP, each `{name, label, command, args, env}`: `name` the agent's id (`^[a-z][a-z0-9-]{0,31}$`, not a built-in name, unique), `label` shown instead of the name (optional, at most 40 characters), `command` an absolute path or a program on the agent's PATH, `args` a list of strings, `env` a table of strings set for that agent alone (names `^[A-Za-z_][A-Za-z0-9_]*$`). Its values may hold API keys: they stay in this file and never reach the heartbeat, core, a log line or a diagnostics bundle. A custom agent offers the `ask` mode alone and stays in its own default mode, has no resume command and no sign-in, and is always shown with "runs shell commands without asking, in every mode". An agent whose probe finds no model option reports one model, `default` ("Agent's default"), and a start sends it no model. A bad entry is skipped, never fatal: the agent runs the others, and `mooring config get` lists it under `skipped_agents` with the reason. Read at agent start. |
| `keep_awake.when` | `off`, `sessions`, `always` | `sessions` | When the Mac stays awake: never, while a session runs, also while it waits for your reply (plus 2 minutes after the last one ends), or always. Scheduled runs and remote starts need `always`: a schedule never starts on a sleeping Mac; with the lid closed, also `keep_awake.lid`. |
| `keep_awake.power` | `ac`, `any` | `ac` | Keep awake only on the power adapter, or also on battery. |
| `keep_awake.display` | `allow`, `on` | `allow` | Whether the display may sleep. A dark display stops nothing. |
| `keep_awake.lid` | `off`, `sessions`, `always` | `off` | Remote access: when the Mac stays awake with its lid closed (the system `SleepDisabled` flag, through the sudoers rule the Mac app installs). Needs that rule; without it the state reads `needs_permission`. |
| `keep_awake.battery_floor` | `10`, `20`, `30`, `40`, `50` | `20` | On battery, the percent under which remote access lets the Mac sleep again. |

A key not in this table, or a wrong type for `roots`, `forbidden_modes`, `machine_shell`, `claude_api_key` or `codex_homes`, stops the agent with an error that names the key; a bad `keep_awake` value is logged and that key keeps its default, so a hand edit never stops the agent.

```toml
roots = ["~/Development"]
forbidden_modes = ["full"]
disabled_agents = ["hermes"]
custom_agents = [
  { name = "goose", label = "Goose", command = "/opt/homebrew/bin/goose", args = ["acp"], env = { GOOSE_PROVIDER = "anthropic" } },
]

[keep_awake]
when = "sessions"
power = "ac"
display = "allow"
lid = "off"
battery_floor = "20"
```

### Files on a Mac

| Path | What |
|---|---|
| `~/.config/workflow-murygin/credentials.json` | Server URL, machine id and machine token (mode 0600, folder 0700) |
| `~/.config/workflow-murygin/config.toml` | The keys above |
| `~/.local/state/workflow-murygin/agent.alive` | Touched every few seconds while the agent is healthy; the watchdog restarts an agent whose file goes stale |
| `~/.local/state/workflow-murygin/agent.log` | The agent's log, rotated at 5 MiB with 3 backups |
| `~/.local/state/workflow-murygin/status.json`, `watchdog.json` | The agent's and the watchdog's status files the Mac app reads. `status.json` carries `agents`, one row per agent the catalog holds, `{agent, version, signed_in, models, min_version, below_min}` (`models` a count); `accounts`, the heartbeat's list of every agent's accounts, `{agent, id, label, active, signed_in, usage}`; and `cswap`, cswap's last good read `{read_at, active, auto_running, accounts}` beside `cswap_version`. No token or provider key enters it; a label is the most an account shows |
| `~/.local/state/workflow-murygin/spool/` | Hook records and agent events waiting for the forwarder (folder 0700) |
| `~/.local/state/workflow-murygin/b/<id>.sock` | Each platform session's bridge socket, whatever its agent (folder 0700, socket 0600, one client at a time) |
| `~/.local/state/workflow-murygin/attachments/cs-<id>/` | Files uploaded to a session |
| `~/.local/state/workflow-murygin/handoffs/<id>.json` | A session handed over to this Mac: `{session_id, agent, agent_session_id, cwd, account, at}` (file 0600, folder 0700), read by `mooring continue`. It appears once core has the session's end (until then it waits beside it as `<id>-<generation>.staged`); removed when `mooring continue` hands over to the agent's command, when the next run attaches to the session, when a start or resume opens the session's pane (one that fails first keeps it), and 7 days after `at`. `status.json` lists them under `handoffs` as `[{session_id, at}]` |
| `~/.local/state/workflow-murygin/bin/wm-hook-fast` | The fast-path hook script `mooring install` writes |
| `~/.local/state/workflow-murygin/lid.held` | Present while the agent holds `SleepDisabled` for remote access |
| `~/.local/bin/mooring`, `wm` | Links into `Mooring.app/Contents/Resources/agent/bin/mooring` for the built-in agent |
| `/etc/sudoers.d/mooring` | The remote access rule: `pmset -a disablesleep 0` and `1` for this account |
| `~/.local/state/workflow-murygin/agent.crashloop`, `agent.starts` | The crash-loop fuse |
| `~/.local/state/workflow-murygin/launcher.off` | Present when you chose `mooring install --no-launcher` |
| `~/.local/state/workflow-murygin/agents.json` | The models each agent reported last, sent with the heartbeat ([protocol](protocol.md#heartbeat)) |
| `~/.local/state/workflow-murygin/probe/<agent>/` | The folder an ACP agent's model probe (`hermes acp`, `agy acp`, `opencode acp`) opens its empty session in (folder 0700); an agent that lists its sessions may list one there |
| `~/.local/state/workflow-murygin/opencode/permission-<mode>.json` | The permission block an OpenCode session starts with, named in `OPENCODE_CONFIG` (file 0600, folder 0700), one per Mooring mode |
| `~/.local/state/workflow-murygin/offsets.json`, `tools-latest.json`, `watchdog.owner`, `control.lock`, `accounts.reread` | Internal bookkeeping |
| `~/Library/LaunchAgents/com.murygin.workflow-murygin.agent.plist`, `...watchdog.plist` | The two jobs |
| `~/Library/Logs/workflow-murygin-agent.out.log`, `...-agent.err.log`, `...-watchdog.out.log`, `...-watchdog.err.log` | What launchd captures from each job |
| `~/.claude/settings.json` | Claude Code settings; `mooring install` adds its hook entries and keeps a backup beside it as `settings.json.wm-backup-<UTC time>` |

### launchd jobs

| Label | Runs |
|---|---|
| `com.murygin.workflow-murygin.agent` | `mooring agent`, restarted by launchd after a failure |
| `com.murygin.workflow-murygin.watchdog` | `mooring watchdog`, which keeps the agent alive and carries Start, Stop, Restart and Update |

Each job runs `mooring` directly, or through Mooring.app's `agent-launcher` when one is installed (see `mooring install --launcher` in [cli.md](cli.md#mooring-install)).

Both run in the GUI domain, so they run only while someone is logged in. Inspect one with `launchctl print gui/$(id -u)/com.murygin.workflow-murygin.agent`.

## Old names still in use

The product was renamed, and every name a person reads changed. Identifiers that a machine matches, or that live data and permissions hang on, keep their original spelling. A name moves only when keeping it would show the old product name to a user; it stays when it only carries `wm` or sits in the reverse-DNS family of the app's bundle id.

| Name | Where | Why it stays |
|---|---|---|
| Bundle id `com.murygin.workflow-murygin.app`, its `.debug` variant and the launcher's `.app.agent-launcher` | The Mac app, the launcher | The bundle id carries the app's defaults, notification permission and privacy grants. A new id starts all of them again. |
| LaunchAgent labels `com.murygin.workflow-murygin.agent` and `.watchdog` | launchd, the panel, core and the app's status contract | Same family as the bundle id. Moving a label means a new Background Items approval and a bootout and bootstrap on every Mac. If the bundle id ever changes, the labels move with it in one step. |
| `~/.config/workflow-murygin/`, `~/.local/state/workflow-murygin/`, `~/Library/Logs/workflow-murygin-agent.out.log` and the three log files beside it | Every Mac | Every reader uses these folders; moving them needs a migration run by `mooring install`, never by the agent or watchdog at start. |
| tmux socket `wm`, `wm/cs-<id>` branches, `.claude/worktrees/cs-<id>` folders | Live sessions, your repositories | A new socket hides every live session from the agent; the branches and folders exist in your repositories and the cleanup matches them by this spelling. |
| `WM_*` variables, the Python packages `wm_agent`, `wm_core`, `wm_panel` and `wm_telegram`, the Swift package `WMKit`, the `mac/Contract/wm-*.json` files, JSON keys such as `wm_version` | Code and Coolify | They carry `wm` only. Renaming each means a dual read, Coolify edits and a contract version bump for nothing a user sees. |
| Docker network aliases `wm-core` and `wm-panel`, the keychain profile `wm-notary`, the browser storage key `wm-theme`, the script `wm-hook-fast` | Coolify, the build Mac, browsers, every Mac | Same reason: machine-matched names with no product name in them. |
| The `wm` command | Every Mac | A second entry point to the same program as `mooring`. Live hooks, installed LaunchAgent plists and skills that call `wm ask`, `wm report` or `wm meta` keep working. Printed text says `mooring` even when run as `wm`. |
| The URL scheme `wm-murygin://` | The Mac app, the panel's pairing link | The app accepts it next to `mooring://`, because a Mac may run an app that knows only the old scheme. |
| The domain `agents.murygin.app`, the GitHub account that owns `v-murygin/mooring` | DNS, GitHub, the app's built-in server | They are the deployment's own domain and account. |
