# AGENTS.md

## Rules

- core is the only Postgres client; telegram, panel and agent reach it over HTTP.
- The boundary: `tests/test_boundary.py` must pass before every commit; its patterns are the boundary test's FORBIDDEN list, and no file here spells them out.
- No secrets in the repo, a log line, a fixture or a Postgres row other than sha256 columns.
- Pane bytes and transcript content are never logged, never sent to core and never stored. A hook record carries only allowlisted fields.
- Tests never touch the real machine: not `~/.claude`, `~/Library/LaunchAgents`, `~/.config/workflow-murygin`, `~/.local/state/workflow-murygin`, cswap state or the default tmux socket. The agent's isolation fixture redirects these; tmux runs only on a private `wm-test-*` socket; `tmux`, `cswap`, `claude` and `launchctl` are fakes. Never run `claude` or `cswap` in a test.
- Databases fail, never skip: a conftest that needs Postgres errors when `WM_TEST_DSN` is unreachable.
- Short dash `-` only; no em-dash or en-dash anywhere.
- No Prettier, anywhere (it rewrites whole files).
- Python is formatted for ruff with line length 100.
- No AI attribution lines in commits.
- Backlog: GitHub Issues with labels idea / bug / later - see Brain dev/backlog-github-issues

## Tests

Start a database first: `scripts/test_db.sh start wm-<task>-pg <port>` (stop with `scripts/test_db.sh stop wm-<task>-pg <port>`). DSN: `postgresql://postgres:test@127.0.0.1:<port>/postgres`.

- core: `cd core && WM_TEST_DSN=<dsn> uv run pytest <node ids> -q`
- agent: `cd agent && WM_TEST_TMUX_SOCKET=wm-test-<task> uv run pytest <node ids> -q` (the tmux socket name must start with `wm-test-`; the integration tests under `agent/tests/integration` also read `WM_TEST_DSN`, `WM_IT_CORE_PORT` and `WM_IT_TMUX_SOCKET`)
- telegram / panel: `cd <component> && uv run pytest <node ids> -q`
- web: `cd panel/web && npx vitest run <files>`; type check `npx tsc -b --force`; lint `npx oxlint`
- boundary: `uv run --with pytest pytest tests/test_boundary.py -q`
- ruff: `cd <component> && uv run ruff check <package> tests` (core: `wm_core`, agent: `wm_agent`)
