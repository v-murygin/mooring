# Security

Who can reach what in Mooring, how each caller proves who it is, and what Mooring never stores or logs. The parts are described in [architecture.md](architecture.md). The Cloudflare and Coolify setup steps are in [deploy.md](deploy.md), and every variable is in [reference/configuration.md](reference/configuration.md).

## Callers and what proves them

| Caller | Reaches | Proof | Scopes in core |
|---|---|---|---|
| The owner's browser | the panel's browser paths | A Cloudflare Access session; the panel verifies the Access assertion and the Origin itself | none: the panel calls core for it |
| panel | core | `WM_PANEL_TOKEN` as a bearer | `owner`, `read` |
| telegram | core, and the panel's internal listener | `WM_TELEGRAM_TOKEN` as a bearer | `owner`, `read`, `bot` |
| An agent | core's `/api/machine/*`, and the panel's `/ws/agent` | its machine token | `machine` |
| A watchdog | core's `/api/machine/watchdog/*` | the same machine token, on a machine with a watchdog installed | `machine`, `watchdog` |
| Anyone | `/api/health`, `/api/machines/pair` and the join routes | nothing | `public` |

- **Front tokens.** The panel token and the telegram token are two random values, made once with `secrets.token_urlsafe(32)` and set to the same value in every app that lists them. Core compares them in constant time. An unset or empty front token never matches anything, so a deploy that lost a token refuses every request instead of accepting a header-less one.
- **Panel-only actions.** The telegram token holds `owner` too, but the decisions the owner makes on the panel's screen behind Access require the panel as the caller: approving or denying a joining Mac, saving or removing the bot, and linking, muting, unlinking or testing a chat. All of web push is the panel's too: listing, storing, looking up and removing a device's push subscription, and the push sender's lane (claiming a notice with the subscriptions' keys and reporting the result). So is reporting which sessions the owner is watching (`PUT /api/presence`). With the telegram token, core answers 403.
- **Machine tokens** are bound to one machine id. A machine principal has no `read` or `owner` scope, and every machine route touches only its own machine's rows. The panel routes every frame of an agent's socket by the machine id that socket proved, never by a field of the frame, and only while that socket is the machine's registered one: a socket another connection replaced is ignored.

## Cloudflare Access

Cloudflare Access is the only browser login. Access policies have no paths, so the split is made by applications, and the more specific application wins:

1. One self-hosted application on the whole panel host, with one Allow policy for the owner.
2. Two self-hosted applications on `/api/*` and `/ws/agent`, each with one Bypass (Everyone) policy. These are the machine routes, and they authenticate with their own tokens.

The panel does not trust that a request came through Access. On every browser request and every browser socket it checks:

- **The assertion.** The `Cf-Access-Jwt-Assertion` header must be an RS256 token signed by a key from `https://<team domain>/cdn-cgi/access/certs`, for the configured audience and issuer, with `exp` and `iat`. Keys are fetched again for an unknown key id at most once a minute. A request that reaches the container around Cloudflare has no valid assertion and is refused.
- **The Origin.** A `POST`, `PUT`, `PATCH` or `DELETE` must carry the panel's own origin (`WM_PANEL_PUBLIC_URL`). Access cookies ride along on cross-site requests from any sibling host under the same registrable domain, so the Origin is the control. A browser socket needs the assertion and the Origin too, because a websocket handshake is not subject to the same-origin policy.
- **No configuration, no access.** Without `WM_ACCESS_TEAM_DOMAIN` and `WM_ACCESS_AUD`, the panel logs a warning at start and refuses every browser path.

Only `/healthz` (the container probe) and `/ws/agent` skip these checks. A browser path never moves under `/api/*`, because `/api/*` is open to the internet as far as Access goes. When the Access session expires, the SPA reloads the page so Access can sign the owner in again, at most once every 30 seconds.

The panel's browser API is bounded by the shim, not by the UI: each `/_api` route makes one core call and forwards only the body fields it names.

## Pairing a Mac with a code

1. Machines > Add machine makes a single-use code: 8 symbols from a 32-symbol alphabet with no look-alike characters, valid 10 minutes, stored only as sha256.
2. `mooring pair <code> --server <url>` trades it for the machine token. The server must be `https://`, or `http://` on `127.0.0.1` or `localhost` with a port.
3. Core stores only the token's sha256 and shows the token once, to that one call. On the Mac it lives in `~/.config/workflow-murygin/credentials.json`, file 0600 in a 0700 folder. HTTP calls send it as `Authorization: Bearer`; the websocket sends it as `X-WM-Machine-Token`.
4. Remove machine revokes the token at once: the row becomes `removed` and its token hash is cleared. Once core confirms, the panel closes the Mac's open `/ws/agent` socket, so its chat and input stop at once. The agent reconnects as after any close, and every handshake is refused.

The Mac app's pairing link (`mooring://pair?server=<url>&code=<code>`; the older `wm-murygin://` scheme works too) is accepted only for the built-in host `https://agents.murygin.app` and an 8-symbol code. A web page can open such a link, and a pairing to another server would hand that server this Mac's commands. The link only fills the Pair sheet; the owner's click pairs.

## Joining a Mac without a code

A Mac can ask to be added, and the owner approves it in the panel.

1. `mooring join --server <url> --name <name>` makes a random 32-byte secret in memory and sends only its sha256, with the name, hostname and agent version.
2. Both ends show the same fingerprint, `XXXX-XXXX`, the first 40 bits of a hash of the secret's hash. Core computes it from the stored hash, and the Mac computes it on its own from its secret, so neither trusts the other's copy.
3. The owner, signed in behind Access, compares the fingerprints under "Waiting to connect" on the Machines page and approves (the name can be edited) or denies.
4. The Mac polls every 3 s with its secret. The poll that proves the secret after an approval mints the token, stores only its sha256, and answers it to that one process. If the answer is lost, the next poll mints again and replaces the hash, so only the newest token works and the Mac that holds the secret always ends up with one.

Why this is safe:

- **Asking gives nothing.** The create, poll and cancel routes are public, because a Mac without a token must reach them. A request makes no machine row, no token and no command. Poll and cancel need the secret that only the asking Mac holds.
- **Only the owner approves.** Approve and deny require the panel as the caller, behind Access. Listing open requests needs a front token.
- **The fingerprint is the anchor.** The name is the asker's choice, so it proves nothing. An attacker sees neither screen and cannot produce a matching fingerprint for their own secret.
- **Flooding is capped in the database:** 3 open requests at once, 10 an hour, each expiring after 10 minutes. The caps are global on purpose: core sits behind Cloudflare and Traefik and has no client address it can trust. An attacker who fills the slots is answered by denying them, and pairing with a code still works.
- **A wrong approval is undone** by Remove machine, which revokes the token and closes the Mac's panel socket at once.
- The join secret and the token never appear in the app, a log or a file other than `credentials.json`.

## Sessions and the key file

Every `claude` on a Mac runs as the owner, so without a guard a session could read `credentials.json` and act as the Mac towards core, or write the spool and forge hook events. `mooring install` adds three rules to `permissions.deny` in `~/.claude/settings.json`: no `Read` or `Edit` of `~/.config/workflow-murygin/credentials.json`, and no `Edit` under `~/.local/state/workflow-murygin/spool/`. They cover every Claude Code session on the Mac, panel-started or not, in every permission mode including bypass.

What they stop and what they do not:

- They stop Claude Code's file tools and the simple shell commands it recognises as file reads or writes, such as `cat`, so an accident or a prompt injection that names the file is refused.
- They do not stop a script that opens the file itself (a Python one-liner, for example). They are a guard, not a wall; only Claude Code's sandbox enforces paths at the OS level.
- Mooring's own hooks run outside the permission system, so they keep writing the spool, and every `mooring` command keeps working.
- They are rules of Claude Code. A Codex or ACP agent's session runs as the owner with its own tools, and no rule of Mooring's limits what those read: the file's mode (0600, in a 0700 folder) keeps out other users only, not a session that runs as the owner.

`mooring doctor` reports the hooks check as failed while a rule is missing, and Repair Install puts it back.

## Actions from the panel or Telegram

The panel sits behind Cloudflare Access and Telegram has two-step login, but someone who got into either could start sessions on a Mac. So every such action leaves a trace: core writes a `remote_action` notice to the bot's main chat when

- a session is started or resumed from the panel or Telegram (a scheduled run is not);
- a Mac's account is switched from either;
- a machine shell is opened from the panel.

The notice says what happened, where and from which side ("Started from the panel · build", "cs-42 on Mac Studio."), never the prompt. A shell notice reads "Shell opened from the panel · Mac Studio" and "On Mac Studio.", one per browser socket, so a reload leaves a new one. It arrives silent out of the box. Set to normal in Settings it makes a sound and also goes out by web push, so an action taken in Telegram shows on the panel's devices too; off turns it off.

## The Telegram bot token

The owner pastes the bot token in the panel (Settings > Telegram). The panel checks it with Telegram's `getMe`, and core stores it.

- **The one encrypted secret in Postgres.** The token is kept in `telegram_bot.token_enc` as AES-256-GCM: a 12-byte nonce, the ciphertext and the tag, with fixed associated data. Every other secret column holds a sha256.
- **The key** is `WM_SECRET_KEY`: 32 random bytes, base64url. It lives only in core's Coolify environment as a runtime secret, and the release steps never print it or write it to a file.
- **One module.** Only `core/wm_core/secrets.py` encrypts or decrypts. `tests/test_boundary.py` fails if the cipher or the `token_enc` column is named in any code file outside its listed owners.
- **Never returned.** The token is never answered back: no reveal, no copy, no partial mask. Only the telegram service's `bot` scope can read it, through one route, to run the bot. The panel never echoes it in an answer, a log line or an error. telegram's log lines name exception types only, because a Telegram API URL holds the token.
- **A lost or changed key** does not stop core. The saved token becomes unreadable, the panel says "The saved bot token cannot be read on this server. Paste it again.", the chats stay linked, and the service treats the bot as not configured until the token is pasted again.

## Never stored, never logged

- **Session content stays on the Mac.** Prompts, the agents' protocol lines, transcript text, file contents, diffs and uploaded files travel from the agent through the panel's relay to the browser (or back), live, held in memory only for one frame or one request. The conversation travels as [chat items](reference/chat-items.md), only in `chat` frames to the one viewer that attached; the agent holds a viewer's items not yet sent in memory, never on disk, and an adapter's items never reach the runtime's spool records. They never reach core, Postgres, Telegram or a log line. The panel logs a frame's op, size, duration and outcome code, never its contents. The session text that does reach core is what the [hook allowlist](#the-hook-allowlist) and the adapter's [event allowlist](#the-event-allowlist) keep and what a session sends on purpose with `mooring report`, `mooring ask` and `mooring meta`.
- **On the Mac** these live only where they already belong: the uploads in `attachments/cs-<id>/` (folder 0700, files 0600, deleted after 7 days) in the agent's state folder `~/.local/state/workflow-murygin`, and each agent's own conversation files (Claude Code's transcripts, Codex's threads, an ACP agent's sessions). The handoff records beside them hold ids, a folder and a time only ([below](#the-handoff-between-the-panel-and-the-mac)). History reads only an id, a folder, a title and a time from each transcript.
- **A carried conversation** (Continue of an off agent's conversation in another agent) is written on the Mac only, as `previous-conversation.md` in the new session's attachments folder, with the same modes and 7-day sweep; core sees only the agent, conversation and account ids of `carry_from`.
- **The owner's own agents are set on the Mac only.** A custom agent's command is code run on the Mac, so only Mooring.app or a hand edit of `config.toml` sets it, never the panel or Telegram. Its environment values may hold API keys: they stay in `config.toml` (0600 in a 0700 folder) and reach no heartbeat, core row, log line, `mooring status` answer or diagnostics bundle; `mooring config set custom_agents` answers with the names only.
- **No secret** enters the repo, a log line, a test fixture or a Postgres row, other than the sha256 columns and the one encrypted bot token. Session text can still quote one, so core hides it first.
- **Secret-like text is hidden.** Before core stores or sends session text, it replaces token- and password-like parts with `[secret hidden]`: private key blocks; GitHub, GitLab, Anthropic, OpenAI, Stripe, Slack, AWS, Telegram bot and Google key shapes; Slack webhook URLs; `Bearer` and `Basic` credentials and the value of an `Authorization` header; JWTs; the password in `scheme://user:password@host`; the value of a `--password` or `--token` style flag; and the value of a `key=value` or `"key": "value"` pair whose key names a secret (password, secret, token, api_key, access_key, private_key, auth and the like). A `key: value` in prose or code is hidden only when the value looks like a credential (six or more characters with a letter and a digit or symbol), so `password: str` or `auth: AuthConfig` stays. A `mooring meta` value whose key names a secret is hidden whole. This covers notification and elicitation messages, question text, `mooring ask` text, a report's summary and attachments, `mooring meta` values, a failed command's detail, and the title, text and quote of every notice. Option labels, form values, call keys, ids and paths stay exact, because an answer is matched against them on the screen. Long random-looking text with no known shape is kept, so paths and commit hashes stay readable. A match is never logged, and every rule runs in linear time, so a large report cannot stall core. The rules live in `core/wm_core/redact.py`.
- **Topics.** A topic's name is the session title with secrets hidden, and `telegram_topics` holds ids only. The topic routes take the telegram token's `bot` scope, so the panel cannot call them.
- **Pairing codes and link codes** are stored only as sha256. A pairing code travels to `mooring pair` as one argv item and is never stored on the Mac.
- **Health is counts only.** `/api/health` is public, so it answers the database state and outbox counts, never a notification's content.

## The hook allowlist

The global hook runs inside every `claude` on the Mac and writes nothing for a platform session's, which runs with `WM_BRIDGED=1`. It always exits 0, never writes to stdout or stderr (Claude Code feeds some hooks' stdout into the model's context), and keeps only these fields of an event:

| Event | Fields kept |
|---|---|
| every event | the event type, Claude's session id, the folder, the `claude` pid and its start time, the transcript path, and Mooring's session id from `WM_SESSION_ID` |
| `SessionStart` | `source` |
| `SessionEnd` | `reason` |
| `PreToolUse`, `PermissionRequest`, `PermissionDenied`, `PostToolUse`, `PostToolUseFailure` | the tool name, the subagent id, a sha256 of the tool input (`call_key`), whether a failure was an interrupt |
| `AskUserQuestion` (its `PreToolUse` and `PermissionRequest`) | each question's text, its option labels, and whether it is multi-select |
| `Notification` | the notification type and message |
| `Elicitation` | the MCP server name, the message, and the field of a one-field enum or boolean form |
| `ElicitationResult` | the MCP server name |
| `Stop` | the number of background subagents |
| `StopFailure` | the error code |
| `UserPromptSubmit` | only whether the prompt is Claude Code's own `<task-notification>` (`internal`), never the prompt |

No prompt, no tool input beyond its hash, no tool response and no assistant message ever leaves the hook.

## The event allowlist

A platform session's agent (`claude -p`, `codex app-server` or `<agent> acp`) writes its whole conversation to the bridge. The agent's adapter reads each line in memory and keeps only the fields of its [agent events](reference/protocol.md#agent-events), the same for every agent: ids, the model, the effort, the mode, a turn's status and error class, a tool's name and a sha256 of its input (`call_key`), the decisions an approval offers, a question's text with its option labels, and the title the agent gave the conversation (`agent.title`: Codex's thread name, an ACP agent's session title, or the `custom-title` or `ai-title` Claude wrote in its transcript; never a prompt), one line cut to 80 characters. No prompt, no tool input beyond its hash, no tool output and no assistant text reaches the spool, core or Telegram; the bridge's replay window holds the lines in memory only.

## Owner text and commands

- Every machine command is an argv template on the agent. Owner text never enters an argv: a prompt, a resume message or a decision reaches the agent as one JSON field of its protocol (a stream-json line for Claude, a JSON-RPC parameter for Codex and the ACP agents), written through the bridge socket. The socket is 0600 in a 0700 folder of the agent's state and serves one client. Owner text never reaches a shell.
- tmux sees only the socket, `cs-<id>`, format strings, digits and the path of a 0600 launch spec. The argv and the environment travel in that spec, which the pane's first process, the bridge, reads and deletes before it starts the agent.
- A session never inherits another Claude Code session's identity (its id, messaging socket and token): the bridge drops those names, listed in [Sessions](sessions.md#tmux), even from a tmux server started inside a Claude Code shell.
- Owner text is capped at 256 KiB.
- `ANTHROPIC_API_KEY` reaches `claude -p`, where a key bills the API instead of the subscription, only when the Mac's `claude_api_key` is on; the key comes from the environment of the agent's tmux server, which took it from the agent's environment when it started, and is never written to the config or the launch spec.
- The model probe that fills the heartbeat's `agents` runs `claude -p` with no prompt and without `ANTHROPIC_API_KEY` (unless `claude_api_key` is on), and ends it within 20 s. Of Claude's answer it keeps only the version, each model's value, label and effort levels, the default model and whether an account is signed in; the account's email and organization are dropped before anything is cached or sent.
- **The Codex environment.** Every Codex process Mooring starts (a session's `codex app-server`, the model probe, each one-shot) and the `codex resume` that `mooring continue` execs runs without `OPENAI_API_KEY`, `CODEX_API_KEY` and `ANTHROPIC_API_KEY`, so a folder that is not signed in never bills an API key. It runs with `CODEX_HOME` set to one folder of `codex_homes`: a session's account folder, the first for a session without one, so two accounts never share a sign-in. Mooring never reads a Codex auth file: an account's email comes from Codex's `account/read` and reaches core only as the account's label; the plan and every other field stay on the Mac.
- **The one-shot helper** (`oneshot`) runs a short-lived JSON-RPC child for the probes, the Codex accounts and Codex history: one at a time per Mac, at most 20 s, then SIGTERM and SIGKILL. It answers every request of the child with an error, so nothing waits on the owner, and logs an operation, a duration and an outcome code, never a line.
- A mode, a model and an account number reach argv or an agent only after a check against fixed lists or the Mac's model list: the modes the session's agent keeps (from Mooring's six names) minus `forbidden_modes`, the models that agent reported, an account number from 1 that the agent has on the Mac. A conversation id is a UUID for an agent whose ids Mooring picks and otherwise an id that never starts with a dash.
- Every `mooring` subcommand refuses to run as root.

A session started from the panel, Telegram or a schedule runs its agent in full on the Mac, as the owner. A Claude session sees every MCP server in `~/.claude.json` and every skill; each agent works in the permission mode it was started in or switched to, Full access included unless the Mac forbids it, and Codex's `full` runs with no sandbox. Mooring is not a sandbox and filters no tools: the owner chooses the mode of each session and the MCP servers of each Mac.

## ACP agents

Hermes, agy and OpenCode run through the Agent Client Protocol ([sessions](sessions.md#acp-agent-sessions)).

- **No client file system and no terminal.** The agent's `initialize` says Mooring lends neither, so the agent reads, writes and runs with its own tools. A request for `fs/*` or `terminal/*` gets a JSON-RPC error: Mooring reads and writes no file and runs no command for an ACP agent, and no owner text or path goes through such a request.
- **Stripped variables.** Every ACP process (a session, the probe, a history read, `mooring continue`) runs without `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `CODEX_API_KEY` and `CODEX_HOME`, plus any names its profile adds. A session, the probe and a history read also get `WM_BRIDGED=1`; `mooring continue` removes every `WM_*` variable. Each agent reads its provider login from its own config, so a key in the agent's environment never reaches it.
- **The gates warning.** An agent whose capabilities say `gates_commands: false` runs shell commands without asking, whatever the mode: an `ask` session asks before an edit, not before a command. Hermes is one. New session, the session's info, the composer's mode menu and the Telegram start warn "Hermes runs shell commands without asking, in every mode"; the warning follows the flag, so any such agent gets it.
- **What leaves the Mac.** An approval carries the tool call's kind and its title cut to 64 characters; a command's title is the command, so a command's approval names the ACP kind instead, and so does a title that is one of the call's input strings. Prompts, replies, tool input and output and diffs are chat items only.
- **OpenCode's permission file.** The launch writes the session mode's permissions (`{"permission": {"edit": ..., "bash": ...}}`, no secrets) to `<state>/opencode/permission-<mode>.json` (file 0600, folder 0700), whole, and names it in `OPENCODE_CONFIG`.

## The handoff between the panel and the Mac

A conversation moves between the panel and its Mac ([sessions](sessions.md#continue-on-the-mac-and-continue-in-panel)). Two parts of that reach past a session's own pane.

- **Stopping a hand-started `claude`.** Continue in panel is the one case where the agent signals a process it did not start. Core sends it only for an `external` row that is `idle` with no markers, as a `resume` carrying that process's pid and start time. Before each signal (SIGINT, SIGTERM at 5 s, SIGKILL at 15 s, giving up at 17 s) the agent checks that the pid is alive, started at that time and runs a `claude`; a pid that is gone or reused counts as stopped and is never signalled. It signals nothing while the hook's spool markers show a dialog for that pid. A prompt typed in the terminal between core's check and the signal is lost with the turn it starts.
- **The handoff record.** After Continue on the Mac the agent writes `handoffs/<session id>.json` in its state folder (file 0600, folder 0700): the session id, the agent, the conversation's id, the folder, the account number and a time. `status.json` lists only the session id and the time. Neither holds prompt, message or transcript text. The record goes once the next run attaches, when a start or resume of the session opens its pane, or after 7 days.
- **Ids only in commands.** `mooring continue` checks the conversation id (a uuid for Claude, an id that never starts with a dash for any other agent) and the account as a number, removes the `WM_*` variables from its environment and execs an argv list (`claude --resume <uuid>`, or behind `cswap run <n> --share-history --`, or `codex resume <id>` with the account's `CODEX_HOME`, or an ACP agent's profile's template, whose one placeholder entry becomes the checked id); no shell runs. Core builds the command it shows to copy (`continue_command`) from the same checked values, and the panel shows the folder beside the commands, never inside one. Mooring.app's `wm-continue-<n>.command` (0700) holds only `exec '<mooring>' continue <n>`, and the app refuses an id that is not a positive number.
- **A Mac asks only for its own sessions.** `mooring continue` asks for a handoff through `POST /api/machine/sessions/<id>/handoff` with the machine token, and reads whether it still goes with `GET` on the same path; core answers 404 for a session of another Mac. A hand-started run attaches only to a row of the same Mac with the same `agent_session_id` that ended `handed_off`.

## The machine shell

The machine shell is the owner's login shell on a Mac, typed into from the panel ([how it works](guides/panel.md#machine-shell)).

- **Who opens it.** Only the owner, from the panel. The browser socket `/ws/shell/<machine_id>` needs the Access assertion and the panel's Origin. The panel then calls core's `POST /api/machines/<id>/shell` with the panel token; the route is panel-only, so the telegram token gets 403, and an unknown or removed machine gets 404. The socket closes before anything reaches the agent, and the agent takes shell frames only from its own authenticated channel. The bot has no shell.
- **A notice for every open.** Core writes a `remote_action` notice, "Shell opened from the panel", for each socket it admits, a refused or reattaching one included, so an open the owner did not make shows.
- **One tab.** A machine's shell has one browser tab. A new open takes it over: the old tab is told so and closed, and the panel and the agent drop every frame of a viewer that is not the current one.
- **A shell nobody watches dies.** When the page leaves without Close, the shell lives 5 minutes more; with no key typed for 15 minutes it ends, whatever it prints. The agent kills a leftover shell at start and the live one when it stops.
- **Bytes stay in memory.** Output and keys exist on the agent, the panel and the browser for one frame only. They are never logged, stored, written to a file, sent to core or Telegram, or put in a URL; a log line carries an op, the machine id, a reason code and a duration. Keys reach the shell only as bytes on its pty, never as a tmux argument or an argv item. The scrollback is tmux's own, in tmux's memory, and it ends with the shell's session.
- **The launcher's grants.** The shell runs under the agent like every session, so it holds the launcher's privacy grants ([below](#the-launcher-and-privacy)).
- **A Mac can refuse it.** `machine_shell = false` in a Mac's `config.toml` refuses every open on that Mac without a tmux call ([configuration](reference/configuration.md#configtoml)).

## The Mac app

Mooring.app is a controller for the agent on its own Mac. It is signed with a Developer ID, uses the Hardened Runtime and is not sandboxed.

- **No network of its own.** The app never talks to the server and makes no network request. `tests/test_boundary.py` fails on a URL session, `NSURLConnection`, an `import Network` or an `Authorization` header anywhere in `mac/`.
- **No token.** The app never opens `credentials.json` and never reads the GitHub token; the boundary test greps `mac/` for both.
- **Two narrow exceptions**, each pinned by a test:
  - **Self-update runs `gh`** as a child process that keeps its own credentials, and only as `gh release view` or `gh release download`. The trust anchor is the signature and notarization, not GitHub. The disk image must pass `spctl` as notarized Developer ID. The app inside must satisfy a code requirement (the app's own identifier and the owner's Developer ID team) and pass `spctl`, once mounted and again once staged. It is then swapped in with one atomic rename, so `Mooring.app` and the launcher inside it exist at every instant. The checksum catches a broken download; it is not what the update trusts. The app never downgrades.
  - **Remote access** is the one administrator action: the app writes `/etc/sudoers.d/mooring` through the macOS administrator prompt, after `visudo -c` accepts it. The rule lets the owner's account run exactly `/usr/bin/pmset -a disablesleep 0` and `/usr/bin/pmset -a disablesleep 1` without a password; sudoers matches the arguments literally, so nothing else runs. The only value put into the script is the account's short name, and only after it matches `^[A-Za-z_][A-Za-z0-9_.-]{0,31}$`. Any process of that account can then toggle sleep, and nothing more. The agent uses it with `sudo -n` and clears only a flag it set. Remove Permission deletes the rule. The script text lives in one file.
- **No helper.** The app has no privileged helper; the remote access rule above is the only sudo. Tool installs run the vendor's own installer from the agent's compiled-in catalog, over HTTPS from the vendor's domain, after the owner confirms the exact command, as the owner, with `SUDO_ASKPASS` removed and stdin from `/dev/null`.
- **The agent never depends on the app.** The agent and the watchdog are LaunchAgents that launchd runs; quitting the app or a crash of it stops nothing; deleting the app removes a built-in agent with it.

## The launcher and privacy

With the app installed, both LaunchAgents start `Mooring.app/Contents/MacOS/agent-launcher`, which starts `mooring agent` or `mooring watchdog`.

- **Who may be the launcher.** `mooring install` accepts a launcher only inside an app directly in `/Applications` or `~/Applications` that satisfies a code requirement: Apple's anchor, the launcher's identifier, a Developer ID Application leaf and the owner's team. An Apple Development build fails it, so a Debug build can never launch the agent.
- **Small and exact.** The launcher runs only `agent` or `watchdog` for an absolute path, forwards SIGTERM, SIGINT, SIGHUP and SIGQUIT, and exits with the child's exact status. It imports only Darwin and Foundation, and a boundary test keeps it that way.
- **Privacy follows the launcher.** macOS asks for protected folders (Desktop, Documents, Downloads, iCloud Drive, external disks) on behalf of Mooring: one prompt for both jobs and everything they start. A grant follows the launcher's signature, so it survives Python, Homebrew and agent updates.
- **A grant covers every session.** It also covers the tmux server, every session the panel, Telegram or a schedule starts, and every tool those sessions run. Full Disk Access for Mooring is Full Disk Access for every remote session. Anything running as the owner could borrow it by starting the launcher with its own script, which is no worse than a grant to Python. The app never asks for Full Disk Access for itself.

## Guard tests

`tests/test_boundary.py` and `tests/test_names.py` run before every commit:

- the project boundary: no other project's name anywhere in the tree, tracked or not;
- the old-name guard, with an allowlist that only shrinks;
- the cipher and `token_enc` used only by their owners;
- the Mac app's limits: no network code, no credentials file, no GitHub token, `gh` asked only for `release view` or `release download`, the administrator script in one file, and a launcher that imports no networking.
