# telegram

The Telegram bot service. It lets the owner follow and steer sessions from a chat: lists, session pages, answer buttons, new sessions, schedules, settings. When the bot has topic mode on, the notices of a session go to its own topic. It is stdlib-only by construction: it has no database driver and no dependencies, and reaches core and the panel over HTTP. Its outbound calls go to `api.telegram.org`, core and the panel.

## Run locally

You need Python 3.13 and a running [core](../core/README.md) and [panel](../panel/README.md).

```sh
cd telegram
WM_CORE_URL=http://127.0.0.1:8000 \
WM_TELEGRAM_TOKEN=telegram-token \
WM_PANEL_INTERNAL_URL=http://127.0.0.1:8001 \
WM_PANEL_PUBLIC_URL=http://127.0.0.1:8080 \
python3 -m wm_telegram.main
```

`WM_TELEGRAM_TOKEN` must equal the value core runs with. Without the four required variables the process prints `missing required env: ...` and exits with status 1.

| Variable | Required | Meaning |
|---|---|---|
| `WM_CORE_URL` | yes | core's base URL |
| `WM_TELEGRAM_TOKEN` | yes | bearer token for core and the panel's internal listener |
| `WM_PANEL_INTERNAL_URL` | yes | the panel's internal listener |
| `WM_PANEL_PUBLIC_URL` | yes | the panel's public URL, used in links the bot sends |
| `WM_TELEGRAM_BOT_TOKEN`, `WM_TELEGRAM_CHAT_ID` | no | seed the bot on an install that has not saved one in the panel; set both or neither |

The bot token itself is normally saved in the panel's settings and held encrypted by core. See [docs/reference/configuration.md](../docs/reference/configuration.md).

While every worker is turning its loop the service touches `/tmp/wm-telegram.alive`. The container health check fails when that file is older than 60 seconds.

## Test

```sh
cd telegram
uv run pytest tests -q
```

`tests/test_isolation.py` checks that every import in the package is the standard library or the package itself. It runs before a deploy.

`tests/test_buttons_reachable.py` renders every screen over 0, 1 or 2 machines and 0, 1, 9 or 17 sessions, and checks that every button reaches a handler and has `callback_data` under 64 bytes.

## Lint

```sh
cd telegram
uv run ruff check wm_telegram tests
```

Line length is 100.

## Build

The Docker image builds from the repo root and installs nothing:

```sh
docker build -f telegram/Dockerfile -t mooring-telegram .
```

## Layout

| Path | What |
|---|---|
| `wm_telegram/main.py` | entry point: the poll, delivery and config workers and the alive file |
| `wm_telegram/bot.py`, `tgapi.py` | update handling and the Bot API client |
| `wm_telegram/core.py`, `panel_input.py` | clients for core and the panel |
| `wm_telegram/home.py`, `lists.py`, `sessions_view.py`, `machines_view.py`, `schedules_view.py`, `settings_view.py` | screens |
| `wm_telegram/rich.py` | the rich form of a screen: rich HTML blocks for `sendRichMessage` |
| `wm_telegram/answer_buttons.py`, `actions.py`, `newsession.py` | buttons and actions; the new-session card offers the Mac's own agents, models, modes and accounts; `actions.handoff` is Continue on the Mac (the card's Interrupt now interrupts through the panel first) |
| `wm_telegram/continue_as.py` | the paused notice's Continue as #N: switch the Mac after a warning, or stop and resume a pinned session or any other agent's |
| `wm_telegram/question_form.py` | a whole answer to a question dialog, one step at a time |
| `wm_telegram/delivery.py`, `replies.py`, `prompts.py` | notifications (rich, then plain HTML, then plain text; a report's full summary as a file) and message text |
| `wm_telegram/topics.py` | a session's topic: made, bound in core, made again when deleted |
| `tests/` | pytest suite |

## Related docs

- [docs/guides/telegram.md](../docs/guides/telegram.md) - using the bot
- [docs/security.md](../docs/security.md) - the bot's tokens
- [docs/architecture.md](../docs/architecture.md) - where the bot sits
