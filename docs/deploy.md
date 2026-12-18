# Deploy

How Mooring's server side is set up from nothing: the database, the source, three apps on Coolify, the DNS record and Cloudflare Access. The steps use Coolify; any Docker host with a reverse proxy that routes by path works the same way, with the same images, routes and variables. Everything here is done by hand once; shipping a new version afterwards is [release.md](release.md). Every environment variable is described in [reference/configuration.md](reference/configuration.md).

Mooring runs as three containers and one database on a single Coolify server:

| Piece | What it is | Source |
|---|---|---|
| core | HTTP API, scheduler, the only Postgres client | [core/](../core) |
| panel | The web UI and its relay to core and the Macs | [panel/](../panel) |
| telegram | The Telegram bot, outbound calls only | [telegram/](../telegram) |
| `mooring-pg` | PostgreSQL 17 | none (Coolify standalone database) |

## Layout

The examples below use `mooring.example.com` for the panel's host: put your own everywhere it appears.

| Piece | Fact |
|---|---|
| Host | One host name, for example `mooring.example.com`, a proxied Cloudflare `A` record to the Coolify server (section 3) |
| Coolify | One project and environment of your choice, on one server; all apps and the database sit on the shared `coolify` network |
| Source | This repository (or your fork), branch `main` (section 2) |

| App | Coolify name | Dockerfile | Ports Exposes | Domain | Network alias | Watch paths |
|---|---|---|---|---|---|---|
| core | `mooring-core` | `/core/Dockerfile` | `8000` | `https://mooring.example.com/api` | `wm-core` | `core/**`, `db/**` |
| panel | `mooring-panel` | `/panel/Dockerfile` | `8080` | `https://mooring.example.com` | `wm-panel` | `panel/**` |
| telegram | `mooring-telegram` | `/telegram/Dockerfile` | none | none | none | `telegram/**` |
| database | `mooring-pg` | Postgres 17 | not public | none | none | none |

The ports match the images: core's Dockerfile exposes 8000, the panel's exposes 8080 (public) and 8001 (internal input listener, never routed), and the telegram image exposes nothing.

## 1. Database

In your project and environment: New Resource > PostgreSQL 17 (standalone), name `mooring-pg`, not public. Copy its internal URL into core's `WM_DATABASE_URL`. Core applies [db/schema.sql](../db/schema.sql) when it starts, so there is nothing to create by hand. Backups are your call: Coolify offers scheduled backups on the database's page.

## 2. Source

A public repository needs nothing: create each app from the public URL `https://github.com/v-murygin/mooring` (or your fork's), branch `main`.

A private fork needs one read-only deploy key, made on your Mac and given to both sides:

```bash
ssh-keygen -t ed25519 -N '' -f ~/.ssh/coolify_mooring_deploy
gh repo deploy-key add ~/.ssh/coolify_mooring_deploy.pub --repo <owner>/<repo> --title 'coolify (mooring apps)'
```

`gh repo deploy-key add` makes a read-only key unless told otherwise. The private half goes into Coolify as a private key (Keys & Tokens > Private Keys, or `POST /api/v1/security/keys`), and each app is created with it (in the API, `POST /api/v1/applications/private-deploy-key`) from the SSH URL `git@github.com:<owner>/<repo>.git`, branch `main`.

## 3. Applications

**DNS first.** The panel's host needs its own proxied `A` record in Cloudflare to the server. If the zone has a wildcard record that points elsewhere (a parking page, for example), the name still resolves without it (a `dig` proves nothing) while every request, and Let's Encrypt's HTTP-01 challenge, reaches that target: no certificate is issued and HTTPS answers 526. Check:

```bash
curl -sS -o /dev/null -w '%{http_code} %{redirect_url}\n' http://mooring.example.com/
```

The answer must not be a redirect to another host. A record added after core's first deploy needs one more core deploy, so Traefik asks for the certificate again.

Settings common to all three apps (values per app are in the [Layout](#layout) table):

- Build pack Dockerfile, base directory `/`.
- Dashboard Healthcheck **off**. A dashboard check replaces the Dockerfile `HEALTHCHECK`, and an HTTP check needs `curl` or `wget`, which `python:3.13-slim` lacks. Each Dockerfile carries a Python `HEALTHCHECK`.
- Auto Deploy **off**: a deploy is started by hand, one app at a time, in the order of [release.md](release.md).
- Watch paths take one pattern per line, not a comma list.

An app made with no domain still gets an `sslip.io` domain from Coolify. On telegram, empty the Domains field (in the API, `PATCH` the app with `"domains": ""`) and check that the app reads back no domain.

Routing without custom labels:

- Core's domain has a path. Coolify strips a domain path by default, so set **Advanced > Proxy > Path prefixes > "Keep paths as-is"** on core (in the API, `is_stripprefix_enabled: false`; a new app has it true). The request `/api/health` must reach core as `/api/health`.
- The more specific path (`/api`) takes priority over the root route of the panel.
- The panel's Ports Exposes is `8080` only. Port 8001 (the internal input route for telegram) is in no domain, so Traefik never routes it; telegram reaches it as `http://wm-panel:8001` on the Docker network.
- Core binds `0.0.0.0` inside the container: `WM_CORE_HOST` is set in the image, not in a Coolify variable.

If you prefer custom labels, put the same two rules in the core app's custom labels, with no strip-prefix middleware on the core router:

```
traefik.http.routers.wm-core.rule=Host(`mooring.example.com`) && PathPrefix(`/api`)
traefik.http.routers.wm-core.service=wm-core
traefik.http.services.wm-core.loadbalancer.server.port=8000
```

and a panel router `Host(`mooring.example.com`)` to port 8080. Keep the router entrypoints and TLS settings Coolify generates for the app. Traefik ranks routers by rule length, so `/api` outranks the bare host.

## 4. Environment

Every variable is runtime only (not build-time) and literal. Mark a secret as "secret" in Coolify (locked, `is_shown_once` in the API). `WM_PANEL_TOKEN` and `WM_TELEGRAM_TOKEN` have the same value in every app that lists them. Coolify adds a preview copy (`is_preview`) of every variable it is given; delete those copies, so each app lists only its production variables.

What to set on each app (meaning and defaults of each variable: [reference/configuration.md](reference/configuration.md)):

| Variable | core | telegram | panel | Value | Secret |
|---|---|---|---|---|---|
| `WM_DATABASE_URL` | yes | | | internal URL of `mooring-pg` | yes |
| `WM_PANEL_TOKEN` | yes | | yes | minted below | yes |
| `WM_TELEGRAM_TOKEN` | yes | yes | yes | minted below | yes |
| `WM_SECRET_KEY` | yes | | | 32 random bytes, base64url (below) | yes |
| `WM_CORE_URL` | | yes | yes | `http://wm-core:8000` | no |
| `WM_PANEL_INTERNAL_URL` | | yes | | `http://wm-panel:8001` | no |
| `WM_PANEL_PUBLIC_URL` | yes | yes | yes | `https://mooring.example.com` | no |
| `WM_CORE_PORT` | yes | | | `8000` | no |
| `WM_PANEL_PORT` | | | yes | `8080` | no |
| `WM_PANEL_INTERNAL_PORT` | | | yes | `8001` | no |
| `WM_ACCESS_TEAM_DOMAIN` | | | yes | the Access team domain (section 5) | no |
| `WM_ACCESS_AUD` | | | yes | the Access application AUD (section 5) | no |
| `WM_AGENT_INSTALL` | | | yes | the install line, for example `git+https://github.com/v-murygin/mooring.git@vX.Y.Z#subdirectory=agent` | no |
| `WM_TZ` | yes | | | your IANA time zone, for example `Europe/Berlin` (UTC when unset) | no |
| `WM_VAPID_PUBLIC_KEY`, `WM_VAPID_PRIVATE_KEY` | | | optional | web push key pair ([VAPID keys](reference/configuration.md#vapid-keys)) | private: yes |
| `WM_TELEGRAM_BOT_TOKEN`, `WM_TELEGRAM_CHAT_ID` | | optional | | seed a new install only (below) | token: yes |

The bot token is normally pasted in the panel (Settings > Telegram) and stored encrypted in core. The two optional telegram variables only seed an install that has none saved; once a token is saved in the panel they are not read.

### Minting the front tokens

On your Mac, without printing them:

```bash
python3 -c 'import secrets; print("WM_PANEL_TOKEN=" + secrets.token_urlsafe(32))' >> ~/.credentials/mooring.env
python3 -c 'import secrets; print("WM_TELEGRAM_TOKEN=" + secrets.token_urlsafe(32))' >> ~/.credentials/mooring.env
chmod 600 ~/.credentials/mooring.env
```

Paste the values into Coolify from that file.

### The secret key

`WM_SECRET_KEY` encrypts the Telegram bot token in Postgres (AES-256-GCM). Make it once:

```bash
python3 -c 'import os,base64;print(base64.urlsafe_b64encode(os.urandom(32)).decode())'
```

Keep it only in core's Coolify env as a runtime secret (not in `~/.credentials/mooring.env`) and never print it or write it to a file. Losing or changing it does not stop core: the saved bot token becomes unreadable (the panel says so) and you paste the token again in Settings > Telegram.

## 5. Cloudflare Access

Access policies have no paths, so the split is by application; the more specific application wins.

1. One self-hosted application "Mooring" on `mooring.example.com` covering everything, with one Allow policy (your email).
2. Two self-hosted applications, "Mooring API" and "Mooring agent socket", on the paths `mooring.example.com/api/*` and `mooring.example.com/ws/agent`, each with one Bypass (Everyone) policy. These are the machine routes; they authenticate with their own tokens.
3. A long session duration (for example 1 month), which also keeps the installed web app from asking for a login at each launch.
4. Copy the team domain and the application AUD into the panel env (`WM_ACCESS_TEAM_DOMAIN`, `WM_ACCESS_AUD`). The panel verifies the Access JWT itself. Renaming an Access application keeps its AUD.

The routes a Mac uses to join without a code (`POST /api/machines/join`, `/api/machines/join/poll`, `/api/machines/join/cancel`) are under `/api/*`, so the Bypass covers them. They carry no login: creating a request is limited by caps (3 open at once, 10 an hour), and poll and cancel check the secret only the joining Mac holds. The owner's side (`GET /api/join-requests` and its approve and deny) is under `/api/*` too, so it is open to the internet as far as Access goes; core refuses any caller without a token: listing needs the panel's token or the Telegram service's, and approve and deny are the panel's alone. Your browser reaches them through the panel's `/_api/join-requests`, which is behind Access.

Never put a browser path under `/api/*`: it is open to the internet. The panel's internal listener (port 8001) is not routed publicly at all (section 3).

## 6. First deploy and checks

Order: the DNS record, database, the source (a deploy key for a private fork), core, telegram, panel, Access.

After each deploy:

- `curl -sS https://mooring.example.com/api/health` returns 200 with `"db": "ok"` (a 526 is the missing DNS record of section 3).
- Coolify status is `running:healthy` for each app.
- Once Access is in place, `curl -sS -o /dev/null -w '%{http_code} %{redirect_url}\n' https://mooring.example.com/` is a 302 to `<team>.cloudflareaccess.com`.

Then pair a Mac: [guides/install.md](guides/install.md).
