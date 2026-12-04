# Security

Who can reach what in Tether, how each caller proves who it is, and what Tether never stores or logs. The parts are described in [architecture.md](architecture.md). The Cloudflare and Coolify setup steps are in [deploy.md](deploy.md), and every variable is in [reference/configuration.md](reference/configuration.md).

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
- **No configuration, no access.** Without `WM_ACCESS_TEAM_DOMAIN` and `WM_ACCESS_AUD`, every browser path is refused.

Only `/healthz` (the container probe) and `/ws/agent` skip these checks. A browser path never moves under `/api/*`, because `/api/*` is open to the internet as far as Access goes. When the Access session expires, the SPA reloads the page so Access can sign the owner in again, at most once every 30 seconds.

The panel's browser API is bounded by the shim, not by the UI: each `/_api` route makes one core call and forwards only the body fields it names.

## Pairing a Mac with a code

1. Machines > Add machine makes a single-use code: 8 symbols from a 32-symbol alphabet with no look-alike characters, valid 10 minutes, stored only as sha256.
2. `tether pair <code> --server <url>` trades it for the machine token. The server must be `https://`, or `http://` on `127.0.0.1` or `localhost` with a port.
3. Core stores only the token's sha256 and shows the token once, to that one call. On the Mac it lives in `~/.config/workflow-murygin/credentials.json`, file 0600 in a 0700 folder. HTTP calls send it as `Authorization: Bearer`; the websocket sends it as `X-WM-Machine-Token`.
4. Remove machine revokes the token at once: the row becomes `removed` and its token hash is cleared. Once core confirms, the panel closes the Mac's open `/ws/agent` socket, so its terminal and chat stop at once. The agent reconnects as after any close, and every handshake is refused.

The Mac app's pairing link (`tether://pair?server=<url>&code=<code>`; the older `wm-murygin://` scheme works too) is accepted only for the built-in host `https://agents.murygin.app` and an 8-symbol code. A web page can open such a link, and a pairing to another server would hand that server this Mac's commands. The link only fills the Pair sheet; the owner's click pairs.

## Joining a Mac without a code

A Mac can ask to be added, and the owner approves it in the panel.

1. `tether join --server <url> --name <name>` makes a random 32-byte secret in memory and sends only its sha256, with the name, hostname and agent version.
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

Every `claude` on a Mac runs as the owner, so without a guard a session could read `credentials.json` and act as the Mac towards core, or write the spool and forge hook events. `tether install` adds three rules to `permissions.deny` in `~/.claude/settings.json`: no `Read` or `Edit` of `~/.config/workflow-murygin/credentials.json`, and no `Edit` under `~/.local/state/workflow-murygin/spool/`. They cover every session on the Mac, panel-started or not, in every permission mode including bypass.

What they stop and what they do not:

- They stop Claude Code's file tools and the simple shell commands it recognises as file reads or writes, such as `cat`, so an accident or a prompt injection that names the file is refused.
- They do not stop a script that opens the file itself (a Python one-liner, for example). They are a guard, not a wall; only Claude Code's sandbox enforces paths at the OS level.
- Tether's own hooks run outside the permission system, so they keep writing the spool, and every `tether` command keeps working.

`tether doctor` reports the hooks check as failed while a rule is missing, and Repair Install puts it back.

## Actions from the panel or Telegram

The panel sits behind Cloudflare Access and Telegram has two-step login, but someone who got into either could start sessions on a Mac. So every such action leaves a trace: core writes a `remote_action` notice to the bot's main chat when

- a session is started or resumed from the panel or Telegram (a scheduled run is not);
- a Mac's account is switched from either;
- keys reach a session from either, the first time after 30 minutes with no typing from the panel or Telegram. The bot reports each send, and the panel at most once a minute per session, with `POST /api/sessions/<id>/typed`, since the keys themselves never pass through core; core keeps only the time and which side reported it in `session_events`.

The notice says what happened, where and from which side ("Started from the panel · build", "cs-42 on Mac Studio."), never what was typed. It arrives silent out of the box. Set to normal in Settings it makes a sound and also goes out by web push, so an action taken in Telegram shows on the panel's devices too; off turns it off.

## The Telegram bot token

The owner pastes the bot token in the panel (Settings > Telegram). The panel checks it with Telegram's `getMe`, and core stores it.

- **The one encrypted secret in Postgres.** The token is kept in `telegram_bot.token_enc` as AES-256-GCM: a 12-byte nonce, the ciphertext and the tag, with fixed associated data. Every other secret column holds a sha256.
- **The key** is `WM_SECRET_KEY`: 32 random bytes, base64url. It lives only in core's Coolify environment as a runtime secret, and the release steps never print it or write it to a file.
- **One module.** Only `core/wm_core/secrets.py` encrypts or decrypts. `tests/test_boundary.py` fails if the cipher or the `token_enc` column is named in any code file outside its listed owners.
- **Never returned.** The token is never answered back: no reveal, no copy, no partial mask. Only the telegram service's `bot` scope can read it, through one route, to run the bot. The panel never echoes it in an answer, a log line or an error. telegram's log lines name exception types only, because a Telegram API URL holds the token.
- **A lost or changed key** does not stop core. The saved token becomes unreadable, the panel says "The saved bot token cannot be read on this server. Paste it again.", the chats stay linked, and the service treats the bot as not configured until the token is pasted again.

## Never stored, never logged

- **Session content stays on the Mac.** Pane bytes, transcript text, file contents, diffs and uploaded files travel from the agent through the panel's relay to the browser (or back), live, held in memory only for one frame or one request. They never reach core, Postgres or a log line. The panel logs a frame's op, size, duration and outcome code, never its contents. The session text that does reach core is what the [hook allowlist](#the-hook-allowlist) keeps and what a session sends on purpose with `tether report`, `tether ask` and `tether meta`.
- **On the Mac** these live only where they already belong: the pane capture `panes/cs-<id>.log` (capped at 8 MiB) and the uploads in `attachments/cs-<id>/` (folder 0700, files 0600, deleted after 7 days) in the agent's state folder `~/.local/state/workflow-murygin`, and Claude Code's own transcripts. History reads only an id, a folder, a title and a time from each transcript.
- **No secret** enters the repo, a log line, a test fixture or a Postgres row, other than the sha256 columns and the one encrypted bot token. Session text can still quote one, so core hides it first.
- **Secret-like text is hidden.** Before core stores or sends session text, it replaces token- and password-like parts with `[secret hidden]`: private key blocks; GitHub, GitLab, Anthropic, OpenAI, Stripe, Slack, AWS, Telegram bot and Google key shapes; Slack webhook URLs; `Bearer` and `Basic` credentials and the value of an `Authorization` header; JWTs; the password in `scheme://user:password@host`; the value of a `--password` or `--token` style flag; and the value of a `key=value` or `"key": "value"` pair whose key names a secret (password, secret, token, api_key, access_key, private_key, auth and the like). A `key: value` in prose or code is hidden only when the value looks like a credential (six or more characters with a letter and a digit or symbol), so `password: str` or `auth: AuthConfig` stays. A `tether meta` value whose key names a secret is hidden whole. This covers notification and elicitation messages, question text, `tether ask` text, a report's summary and attachments, `tether meta` values, a failed command's detail, and the title, text and quote of every notice. Option labels, form values, call keys, ids and paths stay exact, because an answer is matched against them on the screen. Long random-looking text with no known shape is kept, so paths and commit hashes stay readable. A match is never logged, and every rule runs in linear time, so a large report cannot stall core. The rules live in `core/wm_core/redact.py`.
- **Topics.** A topic's name is the session title with secrets hidden, and `telegram_topics` holds ids only. The topic routes take the telegram token's `bot` scope, so the panel cannot call them.
- **Pairing codes and link codes** are stored only as sha256. A pairing code travels to `tether pair` as one argv item and is never stored on the Mac.
- **Health is counts only.** `/api/health` is public, so it answers the database state and outbox counts, never a notification's content.

## The hook allowlist

The global hook runs inside every `claude` on the Mac. It always exits 0, never writes to stdout or stderr (Claude Code feeds some hooks' stdout into the model's context), and keeps only these fields of an event:

| Event | Fields kept |
|---|---|
| every event | the event type, Claude's session id, the folder, the `claude` pid and its start time, the transcript path, and Tether's session id from `WM_SESSION_ID` |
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

## Owner text and commands

- Every machine command is an argv template on the agent. Owner text (a prompt, a resume message, a title) becomes one argv item, or keys typed with `send-keys`. It never reaches a shell.
- tmux sees only the socket, `cs-<id>`, format strings, digits and the path of a 0600 launch spec. The text and the environment travel in that spec, which the pane's first process reads, deletes and execs.
- A session never inherits another Claude Code session's identity (its id, messaging socket and token): the launcher drops those names, listed in [Sessions](sessions.md#tmux), even from a tmux server started inside a Claude Code shell.
- A prompt that starts with `-` or names a `claude` subcommand is refused, because `claude`'s own parser would read it as an option or run the subcommand.
- Owner text is capped at 256 KiB and may not hold a NUL.
- Every `tether` subcommand refuses to run as root.

A session started from the panel, Telegram or a schedule runs full Claude Code on the Mac, as the owner. It sees every MCP server in `~/.claude.json` and every skill, and works in the permission mode it was started in or switched to, `bypassPermissions` included. Tether is not a sandbox and filters no tools: the owner chooses the mode of each session and the MCP servers of each Mac.

## The Mac app

Tether.app is a controller for the agent on its own Mac. It is signed with a Developer ID, uses the Hardened Runtime and is not sandboxed.

- **No network of its own.** The app never talks to the server and makes no network request. `tests/test_boundary.py` fails on a URL session, `NSURLConnection`, an `import Network` or an `Authorization` header anywhere in `mac/`.
- **No token.** The app never opens `credentials.json` and never reads the GitHub token; the boundary test greps `mac/` for both.
- **Two narrow exceptions**, each pinned by a test:
  - **Self-update runs `gh`** as a child process that keeps its own credentials, and only as `gh release view` or `gh release download`. The trust anchor is the signature and notarization, not GitHub. The disk image must pass `spctl` as notarized Developer ID. The app inside must satisfy a code requirement (the app's own identifier and the owner's Developer ID team) and pass `spctl`, once mounted and again once staged. It is then swapped in with one atomic rename, so `Tether.app` and the launcher inside it exist at every instant. The checksum catches a broken download; it is not what the update trusts. The app never downgrades.
  - **Remote access** is the one administrator action: the app writes `/etc/sudoers.d/tether` through the macOS administrator prompt, after `visudo -c` accepts it. The rule lets the owner's account run exactly `/usr/bin/pmset -a disablesleep 0` and `/usr/bin/pmset -a disablesleep 1` without a password; sudoers matches the arguments literally, so nothing else runs. The only value put into the script is the account's short name, and only after it matches `^[A-Za-z_][A-Za-z0-9_.-]{0,31}$`. Any process of that account can then toggle sleep, and nothing more. The agent uses it with `sudo -n` and clears only a flag it set. Remove Permission deletes the rule. The script text lives in one file.
- **No helper.** The app has no privileged helper; the remote access rule above is the only sudo. Tool installs run the vendor's own installer from the agent's compiled-in catalog, over HTTPS from the vendor's domain, after the owner confirms the exact command, as the owner, with `SUDO_ASKPASS` removed and stdin from `/dev/null`.
- **The agent never depends on the app.** The agent and the watchdog are LaunchAgents that launchd runs; quitting the app or a crash of it stops nothing; deleting the app removes a built-in agent with it.

## The launcher and privacy

With the app installed, both LaunchAgents start `Tether.app/Contents/MacOS/agent-launcher`, which starts `tether agent` or `tether watchdog`.

- **Who may be the launcher.** `tether install` accepts a launcher only inside an app directly in `/Applications` or `~/Applications` that satisfies a code requirement: Apple's anchor, the launcher's identifier, a Developer ID Application leaf and the owner's team. An Apple Development build fails it, so a Debug build can never launch the agent.
- **Small and exact.** The launcher runs only `agent` or `watchdog` for an absolute path, forwards SIGTERM, SIGINT, SIGHUP and SIGQUIT, and exits with the child's exact status. It imports only Darwin and Foundation, and a boundary test keeps it that way.
- **Privacy follows the launcher.** macOS asks for protected folders (Desktop, Documents, Downloads, iCloud Drive, external disks) on behalf of Tether: one prompt for both jobs and everything they start. A grant follows the launcher's signature, so it survives Python, Homebrew and agent updates.
- **A grant covers every session.** It also covers the tmux server, every session the panel, Telegram or a schedule starts, and every tool those sessions run. Full Disk Access for Tether is Full Disk Access for every remote session. Anything running as the owner could borrow it by starting the launcher with its own script, which is no worse than a grant to Python. The app never asks for Full Disk Access for itself.

## Guard tests

`tests/test_boundary.py` and `tests/test_names.py` run before every commit:

- the project boundary: no other project's name anywhere in the tree, tracked or not;
- the old-name guard, with an allowlist that only shrinks;
- the cipher and `token_enc` used only by their owners;
- the Mac app's limits: no network code, no credentials file, no GitHub token, `gh` asked only for `release view` or `release download`, the administrator script in one file, and a launcher that imports no networking.
