# panel

The web panel: a React app (in [web/](web/README.md)) and the FastAPI service that serves it. The service also proxies the browser's API calls to core, relays sockets between the browser and the agents, and runs web push.

Two listeners run in one process:

| Listener | Port | Serves |
|---|---|---|
| public | 8080 | the app, `/healthz`, the browser API and sockets, behind Cloudflare Access |
| internal | 8001 | two routes for the Telegram bot; reachable from the container network only |

`/healthz` reports process liveness only and never asks core.

## Run locally

You need Python 3.13, [uv](https://docs.astral.sh/uv/), Node 22 and a running [core](../core/README.md).

```sh
cd panel/web && npm ci && npm run build && cd ..
uv sync
WM_CORE_URL=http://127.0.0.1:8000 \
WM_PANEL_TOKEN=panel-token \
WM_TELEGRAM_TOKEN=telegram-token \
WM_PANEL_PUBLIC_URL=http://127.0.0.1:8080 \
uv run python -m wm_panel.main
```

Run it from `panel/`: the app is served from `web/dist` relative to the working directory. Then:

```sh
curl http://127.0.0.1:8080/healthz
```

Every path except `/healthz` and `/ws/agent` requires a Cloudflare Access assertion, which the panel verifies with `WM_ACCESS_TEAM_DOMAIN` and `WM_ACCESS_AUD`. Without them the panel logs a warning at start and refuses every request for the app with 403, so this recipe only proves `/healthz`. For a usable local panel, see [run the server side locally](../docs/development.md#run-the-server-side-locally).

| Variable | Required | Meaning |
|---|---|---|
| `WM_CORE_URL` | yes | core's base URL |
| `WM_PANEL_TOKEN` | yes | bearer token for core; must equal core's |
| `WM_TELEGRAM_TOKEN` | yes | bearer token the Telegram bot presents on the internal listener |
| `WM_ACCESS_TEAM_DOMAIN`, `WM_ACCESS_AUD` | for the browser | Cloudflare Access team domain and application audience |
| `WM_PANEL_PORT`, `WM_PANEL_INTERNAL_PORT` | no | default 8080 and 8001 |
| `WM_PANEL_PUBLIC_URL` | yes | the panel's public URL; a state-changing request or a socket must come from this origin |
| `WM_AGENT_INSTALL` | no | install command shown for a new Mac |
| `WM_VAPID_PUBLIC_KEY`, `WM_VAPID_PRIVATE_KEY`, `WM_VAPID_SUBJECT` | no | web push; without both keys push is off |

Without the four required variables the module raises `unset: ...` at import. See [docs/reference/configuration.md](../docs/reference/configuration.md).

## Test

```sh
cd panel
uv run pytest tests -q
```

`tests/test_main.py` compares the SPA routes the service serves with the routes in `web/src/App.tsx`: add a route in both places. The web tests are in [web/README.md](web/README.md).

## Lint

```sh
cd panel
uv run ruff check wm_panel tests
```

Line length is 100.

## Build

The image builds from the repo root. A Node stage builds `panel/web`, and the Python stage serves the result:

```sh
docker build -f panel/Dockerfile -t mooring-panel .
```

## Layout

| Path | What |
|---|---|
| `wm_panel/main.py` | the app, the enumerated SPA routes, both listeners |
| `wm_panel/access.py` | Cloudflare Access verification |
| `wm_panel/shim.py`, `telegram_shim.py`, `upstream.py` | browser API proxy to core |
| `wm_panel/ws.py`, `relay.py` | sockets between browser and agents; a `chat` frame of chat items goes to its one viewer as the agent sent it, read only for `t`, `session` and `viewer` |
| `wm_panel/shell.py` | the machine shell's socket: one tab per machine, relayed to its agent |
| `wm_panel/presence.py` | reports the sessions the owner is watching to core |
| `wm_panel/internal.py` | the internal listener |
| `wm_panel/push.py`, `webpush.py` | web push |
| `web/` | the React app |
| `tests/` | pytest suite |

## Related docs

- [docs/guides/panel.md](../docs/guides/panel.md) - using the panel
- [docs/security.md](../docs/security.md) - Access and tokens
- [docs/deploy.md](../docs/deploy.md) - running the panel on a server
