# AGENTS.md

## Rules

- core is the only Postgres client; telegram, panel and agent reach it over HTTP.
- The boundary: `tests/test_boundary.py` must pass before every commit; its patterns are the boundary test's FORBIDDEN list, and no file here spells them out.
- No secrets in the repo, a log line, a fixture or a Postgres row other than sha256 columns.
- Tests never touch the real machine: not `~/.claude`, `~/Library/LaunchAgents`, `~/.config/workflow-murygin`, `~/.local/state/workflow-murygin`, cswap state or the default tmux socket. Never run `claude` or `cswap` in a test.
- Databases fail, never skip: a conftest that needs Postgres errors when `WM_TEST_DSN` is unreachable.
- Short dash `-` only; no em-dash or en-dash anywhere.
- No Prettier.
- No AI attribution lines in commits.

## Tests

Start a database first: `scripts/test_db.sh start wm-<task>-pg <port>` (stop with `scripts/test_db.sh stop wm-<task>-pg <port>`). DSN: `postgresql://postgres:test@127.0.0.1:<port>/postgres`.

- core: `cd core && WM_TEST_DSN=<dsn> uv run pytest <node ids> -q`
- agent: `cd agent && WM_TEST_TMUX_SOCKET=wm-test-<task> uv run pytest <node ids> -q`
- telegram / panel: `cd <component> && uv run pytest <node ids> -q`
- web: `cd panel/web && npx vitest run <files>`; type check `npx tsc -b --force`; lint `npx oxlint`
- boundary: `uv run --with pytest pytest tests/test_boundary.py -q`
