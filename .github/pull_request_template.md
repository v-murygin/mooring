## What and why

<!-- What this changes and why. Link the issue: "Closes #123". -->

## Components

- [ ] core
- [ ] panel (shim, relay)
- [ ] web app (`panel/web`)
- [ ] telegram
- [ ] agent
- [ ] Mac app (`mac/`)
- [ ] `db/schema.sql` (agreed in an issue first; additive only)
- [ ] docs only

## Checks run

<!-- Paste the commands you ran and their result. Say what you could not run, and why. -->

- [ ] targeted tests of what changed (component README)
- [ ] `uv run --with pytest pytest tests/ -q`
- [ ] lint and type check of each component touched

## Checklist

- [ ] Docs describing the changed behaviour, command, config or API are updated in this pull request.
- [ ] No secret, prompt, protocol line or transcript text in code, fixtures or logs.
- [ ] Short dashes only; no Prettier; no AI attribution lines in commit messages.
