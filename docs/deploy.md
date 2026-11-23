# Deploy sheet

Everything the owner does by hand in Coolify, GitHub and Cloudflare. Nothing here is automated; the values are decided. Order: see section 7.

Coolify project: "Personal", environment `production`, server `localhost`. All three apps and the database sit on the shared `coolify` network.

## 1. Database

Name `tether-pg`: Coolify project "Personal", environment `production`, New Resource > PostgreSQL 17 (standalone). Not public. Copy its internal URL into core's `WM_DATABASE_URL`. Backups are the owner's call.

## 2. Deploy key

One read-only deploy key for `v-murygin/tether`, made on the owner's Mac and given to both sides:

```bash
ssh-keygen -t ed25519 -N '' -f ~/.ssh/coolify_tether_deploy
gh repo deploy-key add ~/.ssh/coolify_tether_deploy.pub --repo v-murygin/tether --title 'coolify (tether apps)'
```

`gh repo deploy-key add` makes a read-only key unless told otherwise. The private half goes into Coolify as a private key (Keys & Tokens > Private Keys, or `POST /api/v1/security/keys`), and each app is created with it (in the API, `POST /api/v1/applications/private-deploy-key`). The three apps use the SSH URL `git@github.com:v-murygin/tether.git`, branch `main`.

## 3. Applications

**DNS first.** `agents.murygin.app` needs its own proxied `A` record in Cloudflare to the server, the same target as `api.murygin.app`. The zone's `*.murygin.app` wildcard is a proxied CNAME to a parking page, so without the record the name still resolves (a `dig` proves nothing) while every request, and Let's Encrypt's HTTP-01 challenge, reaches the parking page: no certificate is issued and HTTPS answers 526. The check: `curl -sS -o /dev/null -w '%{http_code} %{redirect_url}\n' http://agents.murygin.app/` must not be a 301 to `murygin.app`. A record added after core's first deploy needs one more core deploy, so Traefik asks for the certificate again.

Common to all three: build pack Dockerfile, base directory `/`, dashboard Healthcheck OFF (a dashboard check replaces the Dockerfile `HEALTHCHECK`, and an HTTP check needs `curl` or `wget`, which `python:3.13-slim` lacks; each Dockerfile carries a Python `HEALTHCHECK`), Auto Deploy OFF until OG-11.

| App | Dockerfile path | Ports Exposes | Domain | Network Alias | Watch paths |
|---|---|---|---|---|---|
| `tether-core` | `/core/Dockerfile` | `8000` | `https://agents.murygin.app/api` | `wm-core` | `core/**` and `db/**` |
| `tether-telegram` | `/telegram/Dockerfile` | none | none | none | `telegram/**` |
| `tether-panel` | `/panel/Dockerfile` | `8080` | `https://agents.murygin.app` | `wm-panel` | `panel/**` |

Watch paths take one pattern per line, not a comma list.

An app made with no domain still gets an `sslip.io` domain from Coolify: on telegram, empty the Domains field (in the API, `PATCH` the app with `"domains": ""`) and check that the app reads back no domain.

Routing without custom labels:

- Core's domain has a path. Coolify strips a domain path by default, so set **Advanced > Proxy > Path prefixes > "Keep paths as-is"** on core (in the API, `is_stripprefix_enabled: false`; a new app has it true): the request `/api/health` must reach core as `/api/health`.
- The more specific path (`/api`) takes priority over the root route of the panel.
- Panel Ports Exposes is `8080` only. Port 8001 (the internal input route for telegram) is in no domain, so Traefik never routes it; telegram reaches it as `http://wm-panel:8001` on the Docker network.
- Core binds `0.0.0.0` inside the container (`WM_CORE_HOST` is set in the image, not a Coolify variable).

Fallback if the owner prefers custom labels: the same two rules in the core app's custom labels, with no strip-prefix middleware on the core router:

```
traefik.http.routers.wm-core.rule=Host(`agents.murygin.app`) && PathPrefix(`/api`)
traefik.http.routers.wm-core.service=wm-core
traefik.http.services.wm-core.loadbalancer.server.port=8000
```

and the panel router `Host(`agents.murygin.app`)` to port 8080. Keep the router entrypoints and TLS settings Coolify generates for the app. A longer rule wins in Traefik by rule length, so `/api` outranks the bare host.

## 4. Environment

Secret = mark "secret"/hidden in Coolify (locked, `is_shown_once` in the API). Every variable is runtime only (not build-time) and literal. `WM_PANEL_TOKEN` and `WM_TELEGRAM_TOKEN` have the same value in every app that lists them.

Coolify adds a preview copy (`is_preview`) of every variable it is given; delete those copies, so each app lists only its production variables.

### core

| Variable | Value | Secret |
|---|---|---|
| `WM_DATABASE_URL` | internal URL of `tether-pg` | yes |
| `WM_PANEL_TOKEN` | minted below | yes |
| `WM_TELEGRAM_TOKEN` | minted below | yes |
| `WM_SECRET_KEY` | 32 random bytes, base64url (see below) | yes |
| `WM_PANEL_PUBLIC_URL` | `https://agents.murygin.app` | no |
| `WM_CORE_PORT` | `8000` | no |

`WM_SECRET_KEY` encrypts the Telegram bot token in Postgres (AES-256-GCM). Make it once with `python3 -c 'import os,base64;print(base64.urlsafe_b64encode(os.urandom(32)).decode())'`, keep it only in core's Coolify env as a runtime secret (it is not kept in `~/.credentials/tether.env`), and never print it: the release steps never print it or write it to a file. Losing it or changing it does not stop core: the saved token becomes unreadable (the panel says so) and the bot token is pasted again in the panel, Settings > Telegram.

### telegram

| Variable | Value | Secret |
|---|---|---|
| `WM_TELEGRAM_BOT_TOKEN` | optional: the bot token from BotFather, only to seed a new install | yes |
| `WM_TELEGRAM_CHAT_ID` | optional: the owner's chat id, only to seed a new install | no |
| `WM_CORE_URL` | `http://wm-core:8000` | no |
| `WM_TELEGRAM_TOKEN` | same as core's | yes |
| `WM_PANEL_INTERNAL_URL` | `http://wm-panel:8001` | no |
| `WM_PANEL_PUBLIC_URL` | `https://agents.murygin.app` | no |

The bot token is normally set in the panel (Settings > Telegram) and stored encrypted in core under `WM_SECRET_KEY`. The two optional variables only seed a new install that has none; once a token is saved in the panel they are not read.

### panel

| Variable | Value | Secret |
|---|---|---|
| `WM_CORE_URL` | `http://wm-core:8000` | no |
| `WM_PANEL_TOKEN` | same as core's | yes |
| `WM_TELEGRAM_TOKEN` | same as core's | yes |
| `WM_ACCESS_TEAM_DOMAIN` | the Access team domain (section 5) | no |
| `WM_ACCESS_AUD` | the Access application AUD (section 5) | no |
| `WM_AGENT_INSTALL` | the install line chosen at OG-1, for example `git+ssh://git@github.com/v-murygin/tether.git@<tag>#subdirectory=agent` | no |
| `WM_PANEL_PUBLIC_URL` | `https://agents.murygin.app` (the panel's origin check) | no |
| `WM_VAPID_PUBLIC_KEY` | the base64url public key of the web push pair (made as in [operations.md](operations.md), Web push) | no |
| `WM_VAPID_PRIVATE_KEY` | the matching base64url private key | yes |
| `WM_VAPID_SUBJECT` | optional; default `https://agents.murygin.app`. A URL, never a personal address: push services see it | no |
| `WM_PANEL_PORT` | `8080` | no |
| `WM_PANEL_INTERNAL_PORT` | `8001` | no |

### Minting the front tokens

On the owner's Mac, without printing them:

```bash
python3 -c 'import secrets; print("WM_PANEL_TOKEN=" + secrets.token_urlsafe(32))' >> ~/.credentials/tether.env
python3 -c 'import secrets; print("WM_TELEGRAM_TOKEN=" + secrets.token_urlsafe(32))' >> ~/.credentials/tether.env
chmod 600 ~/.credentials/tether.env
```

Paste the values into Coolify from that file.

## 5. Cloudflare Access (OG-8)

Access policies have no paths, so the split is by application; the more specific application wins.

1. One self-hosted application "Tether" on `agents.murygin.app` covering everything, with one Allow policy (the owner's email).
2. Two self-hosted applications, "Tether API" and "Tether agent socket", on the paths `agents.murygin.app/api/*` and `agents.murygin.app/ws/agent`, each with one Bypass (Everyone) policy. These are the machine routes; they authenticate with their own tokens.
3. Session duration long (for example 1 month, the owner's choice).
4. Copy the team domain and the application AUD into the panel env (`WM_ACCESS_TEAM_DOMAIN`, `WM_ACCESS_AUD`).

The routes a Mac uses to join without a code (`POST /api/machines/join`, `/api/machines/join/poll`, `/api/machines/join/cancel`) are under `/api/*`, so the Bypass covers them: they carry no login: creating a request is limited by caps (3 open at once, 10 an hour), and poll and cancel check the secret only the joining Mac holds. The owner's side (`GET /api/join-requests` and its approve and deny) is under `/api/*` too, so it is open to the internet as far as Access goes; core refuses any caller without a token: listing needs the panel's token or the Telegram service's, and approve and deny are the panel's alone. The owner's browser reaches them through the panel's `/_api/join-requests`, which is behind Access.

Never put a browser path under `/api/*`: it is open to the internet. The panel's internal listener (port 8001) is not routed publicly at all (section 3).

The installable PWA meta in the panel depends on spike row 21; a long session is what keeps the installed app from asking for a login each launch.

## 6. Checks after each deploy

- `curl -sS https://agents.murygin.app/api/health` returns 200 with `"db": "ok"` (a 526 is the missing DNS record of section 3).
- Coolify status `running:healthy` for each app.
- At M2: `curl -sS -o /dev/null -w '%{http_code} %{redirect_url}\n' https://agents.murygin.app/` is a 302 to `<team>.cloudflareaccess.com`.

## 7. Order

The `agents` DNS record, database, deploy key, core, telegram (M1); panel and Access (M2).

## 8. The 0.4.0 features

- **Order.** core, then panel, then telegram. Core applies the schema when it starts, so it goes first; a 0.3.x panel against a 0.4.0 core only lacks the new screens. Then each Mac's agent: the watchdog's Update (tag `v0.4.0`) or `uv tool install --force '<WM_AGENT_INSTALL>'`. Until a Mac is updated the version gate applies to it (operations.md, Version gate).
- **Schema.** Additive and idempotent, safe to apply twice and with production data in place: the columns `sessions.archived_at`, `sessions.forked_from`, `sessions.worktree`, `sessions.schedule_id`, `notifications.push_claimed_at` and `notifications.push_done_at`; the tables `push_subscriptions`, `schedules` and `schedule_runs`; their indexes; and a `machine_commands.type` check, swapped in one guarded step to also accept `worktree_remove`. No table or column is dropped and no row is rewritten.
- **Web push.** Without `WM_VAPID_PUBLIC_KEY` and `WM_VAPID_PRIVATE_KEY` the panel runs as before and Settings says "Push is not configured on this panel". With them, the panel's push sender starts with the app and needs outbound HTTPS to the push services. Make the pair once, keep it in `~/.credentials/tether.env` and in the panel's Coolify env as secret variables, and never print it in a log. The service worker `/sw.js` is served by the panel; it handles push only and caches nothing, so the sign-in through Access behaves as before.
- **Browser API.** The new browser routes (`/_api/schedules`, `/_api/push`, attachments, changes) are under the panel's `/_api/*` behind the Access application of section 5; none is under `/api/*`.

## 9. The Mac app release

The Mac app is built, signed and notarized on the owner's MacBook (Xcode 27.2; the Mac Studio never needs Xcode) and published as a GitHub release of the same tag as the server and the agent. Versions move in lockstep: `version` in the four `pyproject.toml` files and `MARKETING_VERSION` in `mac/Config/Version.xcconfig` are bumped in one commit, and `tests/test_versions.py` fails while they differ.

**Once per MacBook.** The `Developer ID Application` certificate of team `S5W3985ZD8` in the login keychain (`security find-identity -v -p codesigning` lists it), and the notarytool profile `wm-notary` in the login keychain, made from the App Store Connect API key:

```bash
xcrun notarytool store-credentials wm-notary --key <AuthKey .p8 path> --key-id <key id> --issuer <issuer id>
```

`xcrun notarytool history --keychain-profile wm-notary` proves it signs in. Nothing secret is in the repo or the script.

**Before the tag**, on the release commit: `scripts/build_mac_app.sh --preflight`. It archives the Release build, exports it with the Developer ID, runs `codesign --verify --deep --strict` and checks the Team ID, the Developer ID authority, the hardened runtime and the version in the bundle. Output in `mac/build/preflight/`; nothing is notarized or uploaded.

**Release.** After the tag and the server deploys (core, panel, telegram), with HEAD at the tag and a clean tree:

```bash
scripts/build_mac_app.sh v0.6.0
```

1. Refuses unless HEAD is exactly the tag, the tree is clean, and the tag is `v` + `MARKETING_VERSION` = the version in each of the four `pyproject.toml` files (it names the one that differs). `CURRENT_PROJECT_VERSION` is the number of commits on the tag (`git rev-list --count <tag>`).
2. `xcodebuild archive` (Release), then `-exportArchive` with method `developer-id`.
3. `codesign --verify --deep --strict` and the Team ID `S5W3985ZD8`.
4. Notarizes the app (`ditto` zip, `xcrun notarytool submit --keychain-profile wm-notary --wait`) and staples it, so a copy taken out of the disk image opens offline too.
5. Builds `Tether-<version>.dmg` with `hdiutil create ... -format UDZO` (the app and an Applications link), signs it with the Developer ID, notarizes and staples it. On macOS 27 `hdiutil` prints a deprecation warning that names `diskutil image create`; it is expected, and `hdiutil` stays because it is the path measured end to end through notarization and Gatekeeper.
6. `spctl` must say `source=Notarized Developer ID` for the disk image (`-t open --context context:primary-signature`) and the app (`-t exec`).
7. Writes `Tether-<version>.dmg.sha256`, which names the file without a folder, so `shasum -a 256 -c` works in the download folder.
8. Prints the `gh release create` line; it publishes nothing itself.

Each submission takes about a minute. On a failure the script names the step and why; for a notarization Apple did not accept it prints the `xcrun notarytool log <id> --keychain-profile wm-notary` line that shows the reason. A wait that ended before Apple finished prints the `xcrun notarytool wait <id> --keychain-profile wm-notary` line instead. The build copies of the app are unregistered from LaunchServices, so they never take the `wm-murygin://` links from the installed app.

Then publish the two files (output in `mac/build/release/`):

```bash
gh release create v0.6.0 -R v-murygin/tether --verify-tag --latest --title "v0.6.0" \
  --notes-file <notes> mac/build/release/Tether-0.6.0.dmg mac/build/release/Tether-0.6.0.dmg.sha256
```

The release carries exactly two assets, `Tether-<version>.dmg` and `Tether-<version>.dmg.sha256`; the app's own update looks for those names. The newest release is created with `--latest`; a back-port of an older version uses `--latest=false`, because the app reads the repository's Latest release. The notes say what changed and how to install, and carry no secrets. The repo is private, so only an authenticated `gh` or a signed-in browser can fetch the release.

**Each Mac.** Update the agent first (the watchdog's Update to the tag), then install the app from the release ([operations.md](operations.md), Mac app) and run Settings > Agent > Repair install > Repair once, which re-renders the LaunchAgents (the watchdog's Update does not).
