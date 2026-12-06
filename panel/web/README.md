# panel/web

The panel's single-page app: React 19, TypeScript, Vite, Tailwind 3 and Radix primitives. [panel/](../README.md) serves the built files.

## Run locally

Node 22 and npm.

```sh
cd panel/web
npm ci
npm run dev
```

Vite serves the app on <http://localhost:5173>. The dev server has no proxy, so API calls need a backend: see [the web app against a backend](../../docs/development.md#the-web-app-against-a-backend) and [run the server side locally](../../docs/development.md#run-the-server-side-locally).

## Test

```sh
npm test                          # the whole suite
npx vitest run src/routes/Sessions.test.tsx   # one file
```

Tests run in jsdom with Vitest and Testing Library.

## Type check and lint

```sh
npx tsc -b --force
npm run lint
```

Use `--force`: a plain `tsc -b` skips files it believes are unchanged. Lint is [Oxlint](https://oxc.rs/docs/guide/usage/linter). Prettier is not used anywhere in the repo.

## Build

```sh
npm run build
```

This type checks, then writes `dist/`, including the service worker `dist/sw.js` as its own entry. The panel image runs this step.

## Layout

| Path | What |
|---|---|
| `src/App.tsx` | routes; each one also has an entry in `panel/wm_panel/main.py` |
| `src/routes/` | screens |
| `src/components/` | shared components; `ui/` holds the shadcn primitives |
| `src/chat/` | the chat: the item store (`items.ts`), the live facts (`derive.ts`) and how each kind of item is drawn (`render/`); the stream of `chat` frames is `src/lib/chatStream.ts` |
| `src/api/` | the panel API client |
| `src/lib/` | tone mapping, offline help and other helpers |
| `src/sw.ts` | the service worker (push and notification clicks only) |
| `public/` | icons and the manifest |

## Related docs

- [DESIGN.md](DESIGN.md) - tokens, components, copy rules and what not to change
- [THIRD_PARTY.md](THIRD_PARTY.md) - code adapted from other projects, with licenses
- [docs/guides/panel.md](../../docs/guides/panel.md) - using the panel
