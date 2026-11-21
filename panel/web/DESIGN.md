# Panel design system - "Switchboard"

The design rules for `panel/web`. The values themselves live in three files -
`src/index.css` (the tokens), `tailwind.config.js` (the scales and the colour
names) and `src/lib/tone.ts` (every status colour class) - and this document
says what they are and what a screen may do with them. Where it states a rule,
the rule is the answer: a screen does not re-decide it.

Behaviour is not this document's: API calls, socket frames, guards, refusals
and test-pinned copy follow the platform spec (sections 10-11) and do not move
for a look.

---

## 1. Direction

A remote **switchboard** for Claude Code agents on the owner's Macs. One owner,
mostly on an iPhone between other things, sometimes an iPad, a desktop with a
terminal open. The primary job: **see what is waiting on me, answer it, keep
typing to an agent.**

Settled decisions:

1. **The lamp is the one bold element.** Every session is a line and its state
   is a lamp. Calm lines are graphite and quiet; a running line's lamp breathes
   cyan; a line waiting on the owner lights **signal magenta**. One glance at
   any screen answers "is anything waiting on me".
2. **Magenta means "waiting on you" and nothing else** (2.6).
3. **Everything else is disciplined**: ink-navy graphite neutrals, flat
   surfaces with hairlines, shadows only on what floats, one sans and one mono,
   sentence-case copy.
4. **Elevation is the structure**: ground / surface / well, plus raised for
   floating layers (2.1).
5. **One status scale, six roles**, chosen by what the reader must do (2.4).
6. **Type**: Instrument Sans for every sentence, label and number; JetBrains
   Mono only for paths, ids, code and the terminal (3).
7. **Radius has a hierarchy** - 6 / 10 / 14 / 20 - and cards cast no shadow (4).
8. **Motion is small and purposeful**: the lamp, sheets, a press. No route
   transitions, no scroll-linked motion, no hover lifts (4.3).
9. **Light and dark**, default system, persisted, applied before first paint
   (`src/lib/theme.ts` + the inline script in `index.html`, which must agree on
   key, query and theme-color values).

What was avoided on purpose: a near-black page with one acid accent used for
everything (the ground is a blue ink `#0D0F17`, and the accent is reserved for
one meaning); the SaaS card kit (no card shadows, a radius hierarchy instead);
mono on every label; all-caps eyebrows.

---

## 2. Colour

All colour tokens are HSL triplets in `src/index.css`, wrapped by
`tailwind.config.js` as `hsl(var(--x) / <alpha-value>)`.

### 2.1 Tokens

| token | dark HSL | dark hex | light HSL | light hex | use |
|---|---|---|---|---|---|
| `--ground` | 228 28% 7% | #0D0F17 | 225 25% 96% | #F2F4F7 | page |
| `--surface` | 228 20% 12% | #181B25 | 0 0% 100% | #FFFFFF | card, row, pane |
| `--well` | 228 17% 15% | #20222D | 225 20% 90% | #E0E3EB | inset block inside a card, code, tool detail |
| `--raised` | 228 18% 16% | #212430 | 0 0% 100% | #FFFFFF | floating: sheet, popover, dialog, dock, tab bar (with `shadow-float`) |
| `--border` | 228 14% 21% | #2E313D | 225 16% 87% | #D9DBE3 | hairlines |
| `--border-strong` | 228 12% 30% | - | 225 12% 76% | - | hover edge, pressed segment |
| `--foreground` | 225 30% 96% | #F2F3F8 | 228 30% 11% | #141724 | body text |
| `--muted-foreground` | 226 14% 68% | #A2A7B9 | 226 12% 38% | #555B6D | secondary text |
| `--subtle-foreground` | 226 10% 54% | #7E8395 | 226 9% 48% | #6F7585 | redundant text only |
| `--input` | 226 10% 49% | #707689 | 226 10% 47% | #6C7184 | boundary of every transparent control |
| `--primary` | 225 30% 96% | - | 228 30% 11% | - | primary button fill (ink, not a colour) |
| `--primary-foreground` | 228 28% 7% | - | 0 0% 100% | - | |
| `--bubble` | 226 30% 23% | #29314C | 228 32% 18% | #1F253D | owner's chat bubble |
| `--bubble-foreground` | 225 30% 96% | - | 0 0% 100% | - | |
| `--terminal` | 228 32% 5% | #090A11 | 228 32% 5% | #090A11 | xterm and Bash output, both themes |
| `--focus` | 205 100% 62% | - | 210 100% 42% | - | focus ring only |
| `--st-idle` | 226 12% 64% | #989DAE | 226 10% 40% | #5C6170 | idle, ended, labels that are not states |
| `--st-running` | 192 85% 58% | #39CBEF | 196 90% 28% | #076588 | the machine has it |
| `--st-blocked` | 330 90% 70% | #F76EB3 | 330 72% 40% | #AF1D66 | waiting on YOU - the signal magenta |
| `--st-good` | 150 60% 55% | #47D18C | 152 72% 25% | #126E43 | measured and passed |
| `--st-bad` | 6 85% 67% | #F27263 | 4 74% 40% | #B1251B | failed |
| `--st-warn` | 40 95% 60% | #FAB938 | 32 92% 28% | #894C06 | degraded, offline, stale |

`--shadow-float`: dark `0 12px 32px -8px hsl(0 0% 0% / 0.6)`, light
`0 10px 30px -10px hsl(228 30% 11% / 0.22)`.

shadcn aliases point at the ladder: `--background: var(--ground)`,
`--card: var(--surface)`, `--popover: var(--raised)`,
`--secondary` / `--muted` / `--accent: var(--well)`,
`--destructive: var(--st-bad)`, **`--ring: var(--focus)`** (it used to be
`--st-running`, which made every focused control look like a running session).
Every literal in `:root` is restated under `.dark`; an alias re-resolves for
free and is not repeated.

The ladder does not point the same way in both themes, deliberately: in dark it
climbs (ground -> surface -> well, each lighter); in light the card is the
brightest plane and the well is darker than the page.

### 2.2 Measured contrast

WCAG 2.x relative luminance, computed from the HSL values above. Every figure
is the WORST of `--ground`, `--surface` and `--well` unless the row says
otherwise.

| pair | dark | light | target |
|---|---|---|---|
| `--foreground` | 14.26 | 13.89 | >= 7 |
| `--muted-foreground` | 6.60 | 5.29 | >= 4.5 |
| every status colour as text | >= 5.53 (bad) | >= 4.84 (idle) | >= 4.5 |
| status text on its own `/15` tint, over ground and over surface (non-idle) | >= 4.85 (bad) | >= 4.62 (good) | >= 4.5 |
| idle chip (`text-st-idle` on `--well`) | 5.86 | 4.84 | >= 4.5 |
| `--foreground` on any `/15` tint | >= 11.29 | >= 12.63 | >= 7 |
| `--input` boundary | 3.50 | 3.76 | >= 3 |
| `--focus` ring, worst of the four planes | 6.38 | 4.01 | >= 3 |
| `--subtle-foreground` | 4.20 | 3.60 | redundant text only |
| bubble text | 11.55 | 15.10 | >= 7 |
| signal on its `/10` tint over `--raised` (attention card) | 4.94 | 5.57 | >= 4.5 |
| ladder steps ground->surface / surface->well / ground->well | 1.115 / 1.089 / 1.214 | 1.104 / 1.284 / 1.162 | separable; borders carry the rest |

Known thin spot: a status `/15` tint over `--raised` in dark measures 4.32
(bad) and 4.43 (idle). A status pill on a floating layer sits on a `--surface`
element inside it, or uses the attention card's `/10`.

### 2.3 Rules for colour

- **Every colour entry carries `/ <alpha-value>`.** Without it an opacity
  modifier has nothing to inject alpha into and a tint renders SOLID.
- **Opacity modifiers are multiples of five.** Tailwind's scale is 0-100 in
  steps of five; `/12` emits no rule and the tint silently vanishes.
- **A tint is never composited over `--well`.** Status text on a tint over the
  well fill drops under 4.5:1; `Well` drops `bg-well` when it is toned.
- **`bad` and `warn` are never told apart by colour alone** - glyph + word.
- **`--subtle-foreground` never carries a fact.** Only text redundant beside
  something already on screen: a `-` placeholder, a unit beside a stated
  number, a path echoed under a value. The answer to "I want this quieter" is
  `--muted-foreground` one size down, not a fourth grey.
- **`--input` is the boundary of every transparent control** (Input, Textarea,
  Select trigger, `outline` button, Toggle, the Switch's unchecked track) -
  WCAG 1.4.11 wants 3:1. `--border-strong` is decoration and owes nothing.
- **`--primary` is ink**, never a hue: no brand colour competes with the status
  scale.
- **`--terminal` is dark in both themes.**

### 2.4 Status roles and the mapping

A role is chosen by **what the reader must do**, never by the word's mood.

| role | means |
|---|---|
| `idle` | nothing is happening and nothing is wrong |
| `running` | the machine has it, or is coming for it |
| `blocked` | it is waiting on YOU |
| `good` | measured and it passed |
| `bad` | it failed, or you cannot go on until you look |
| `warn` | degraded, unverified, offline or stale |

**There is no seventh hue.** A label that is not a state (origin, account) is
`idle`.

**Nothing on any screen picks its own colour.** A word not listed here is
`idle`; a screen that draws a new word adds its row.

| word | role |
|---|---|
| session `starting`, `running` | `running` |
| session `needs_input` | `blocked` |
| session `idle`, `ended` | `idle` |
| session `unknown - machine offline` | `warn` |
| machine `online` | `good` |
| machine `offline` | `warn` |
| report or command `done` | `good` |
| report or command `failed` | `bad` |
| `Age` past `warnAfterMin` | `warn` |
| CopyLine "not copyable" | `warn` |
| every refusal from core | `bad` |
| "asked for" confirmations | `idle` |
| Banner `unreachable` / `misconfigured` | `bad` |
| Banner `stale` | `warn` |
| keyboard `You have the keyboard` | `good` |
| keyboard `Another viewer took the keyboard` (also a refused claim) | `warn` |
| socket disconnected / `Reconnecting…` | `bad` |
| `Mac offline` | `warn` |
| Controls notes `Not sent - press again`, `Not confirmed ...`, a dialog refusal | `warn` |
| Controls note `the question is gone` | `bad` |
| usage meter < 70% / 70-89% / >= 90% | ink (`bg-foreground/70`) / `warn` / `bad` |

### 2.5 `src/lib/tone.ts` - the only place a status colour class is written

| export | draws |
|---|---|
| `toneText` | text in the tone |
| `toneRail` | `border-l-[3px]` in the tone; `idle` draws NOTHING (`border-l-0`) |
| `toneTint` | `bg-st-<t>/15`, for a block whose whole subject is the state; `idle` none |
| `toneChip` | the state pill: `bg-st-<t>/15 text-st-<t>`; `idle` = `bg-well text-st-idle` |
| `toneFill` | `bg-st-<t>` - the lamp's dot |
| `toneHalo` | `bg-st-<t>/35` - the lamp's halo |
| `statusTone(word)` | the mapping in 2.4 for session, report and command words |
| `statusLabel(word)` | the chip word: `needs_input` -> `needs input`, `unknown - machine offline` -> `machine offline`, everything else verbatim |

A tint never stands alone - it always has a rail, a chip or a word with it. The
raw state value stays on the element as `data-state`.

### 2.6 The magenta rule

`--st-blocked` (signal magenta) is spent ONLY on "waiting on you":

- the lamp of a `needs_input` session,
- the `needs input` chip,
- the attention card's rail and tint, and a needs-input row's rail and
  question line,
- the "Needs you" group heading count.

Never on buttons, links, focus rings, syntax colours, the wordmark's text or
emphasis of any other kind. A screen that wants emphasis for anything else
uses weight or size. No row tint in magenta: a tint on several rows turns the
list magenta. The brand mark's lamp on the rail is the only magenta without
that meaning - it is literally the lamp. The agent mark in the chat gutter is
the tile and chevron WITHOUT the lamp: it repeats on every turn, and magenta
in the conversation means only "waiting on you".

### 2.7 No raw palette class

No app file names a raw Tailwind palette colour (`zinc-`, `rose-`, `amber-`,
`sky-`, `violet-`, `emerald-`, `red-`) and there are no `dark:` colour
overrides. Copied code converts by this table and nothing else:

| raw | becomes |
|---|---|
| `text-zinc-100` `text-zinc-200` `text-zinc-300` | `text-foreground` |
| `text-zinc-400` `text-zinc-500` | `text-muted-foreground` |
| `text-zinc-600` | `text-subtle`, UNLESS it carries a fact - then `text-muted-foreground` |
| `border-zinc-700` `border-zinc-800` `border-zinc-900` `border-zinc-300` | `border-border` |
| `border-zinc-500` `border-zinc-600` | `border-border-strong` |
| `bg-zinc-100` | `bg-primary` |
| `bg-zinc-950` | `bg-surface` |
| `text-zinc-900` | `text-primary-foreground` |
| any status-looking hue | look the word up in 2.4; if it is not there, it is `idle` |

**The check: `grep -rnE 'zinc-|rose-|amber-|sky-|violet-|emerald-|red-'
src/routes src/components --include='*.tsx' | grep -v components/ui/` prints
nothing.**

---

## 3. Type

Two self-hosted variable fonts, imported in `src/main.tsx` from their
`@fontsource-variable` packages (5.3.0, OFL-1.1, notices in `THIRD_PARTY.md`)
and bundled by Vite into `dist/assets`. No CDN at runtime. The system stacks
stay behind them in `tailwind.config.js`, so a failed load still renders;
`font-display: swap` comes with the packages.

- **Instrument Sans Variable** (`font-sans`, the body default): every sentence,
  label, title and number. Weights 400 / 500 / 600 / 700 (650 for `title`).
- **JetBrains Mono Variable** (`font-mono`, the `.machine` class): paths,
  session ids (`cs-412`), shas, tool names and arguments, code, diffs, the
  terminal.

**The split.** `.machine` (mono + tabular-nums) is for mono values only. Machine
NAMES, durations, counts, percentages and versions are sans with the `num`
utility (tabular-nums). Every `.machine` value carries `translate="no"`.

**The scale** (`fontSize`, rem at a 16px root; 12px is the floor):

| key | size / line | weight | tracking | use |
|---|---|---|---|---|
| `caption` | 0.75 / 1rem | 500 | +0.01em | tab bar labels, timestamps, counts in chips |
| `meta` | 0.8125 / 1.125rem | 400-500 | | row second line, field hints, tool args |
| `body` | 0.9375 / 1.375rem | 400 | | default UI text (15px) |
| `prose` | 0.9375 / 1.5rem | 400 | | assistant markdown, report |
| `lead` | 1.0625 / 1.5rem | 600 | | row title, card title |
| `title` | 1.375 / 1.75rem | 650 | -0.01em | Session title, sheet title, desktop page title |
| `display` | 1.75 / 2.125rem | 700 | -0.02em | phone large title on root screens |

Weights are baked into the keys that name one; 400 is left to inherit so a
size class never undoes a `font-semibold` parent. `text-lg`, `text-2xl` and up are not on the scale and are not used.

Rules:

- **Dynamic Type**: on iOS / iPadOS `html { font: -apple-system-body }` (inside
  `@supports (font: -apple-system-body) and (-webkit-touch-callout: default)`)
  sets the root from the owner's text-size setting - 17px at the default - and
  every rem follows. The touch-callout test keeps macOS Safari, which resolves
  `-apple-system-body` to 13px, on the 16px root. All sizes are rem; no text
  container has a fixed height.
- `text-wrap: balance` on titles, `pretty` on prose.
- Inputs are at least 1rem (16px) so iOS does not zoom on focus.
- No all-caps eyebrows. Sentence case everywhere.
- One `h1` per screen.

---

## 4. Space, radius, elevation, motion

### 4.1 Space

Tailwind's 4px scale. Page gutter `px-4` (< 768), `px-6` (768+), `px-8`
(1280+). Card padding `p-4`; row padding `px-4 py-3`; between sections `gap-6`
(phone) / `gap-8` (desktop). New stacks are `flex flex-col gap-*`. `gap-*`
needs a flex or grid parent - on a block parent it silently produces 0px, so a
block parent uses `space-y-*`. No component owns an outer margin; the gap
belongs to the screen's stack.

### 4.2 Radius and elevation

| radius | value | for |
|---|---|---|
| `rounded-sm` | 6px | chips' inner tokens, keys, inline code |
| `rounded-md` | 10px | buttons, inputs, tool rows, code blocks |
| `rounded-lg` | 14px | cards, panes, terminal frame, attention card |
| `rounded-xl` | 20px | sheets, dialogs, bubbles, composer |
| `rounded-full` | - | lamps, avatars, state pills |

- **Cards are flat**: `bg-surface border border-border`. No card shadow, ever.
- **Only floating layers cast a shadow** (`shadow-float`): sheet, popover,
  dialog, dock, tab bar, the jump-to-latest button. They sit on `bg-raised`.
- The tab bar and the phone dock are `bg-raised/90 backdrop-blur-xl` plus a
  top hairline.
- A well never contains a well. A third level is a second card.

### 4.3 Motion

| token | value |
|---|---|
| `duration-fast` / `duration-base` / `duration-slow` | 120 / 180 / 260ms |
| `ease-out` | cubic-bezier(0.22, 1, 0.36, 1) - replaces Tailwind's own `ease-out` |
| `ease-sheet` | cubic-bezier(0.32, 0.72, 0, 1) |
| `animate-lamp-breathe` | 2.4s ease-in-out infinite; halo opacity .55 -> 0, scale 1 -> 1.9 |
| `animate-lamp-ping` | 0.9s once, when a session enters `needs_input` |
| `animate-sheet-in` / `animate-sheet-out` | translateY 100% <-> 0, 260ms sheet |
| `animate-fade-in` | 120ms |

- Animate transform and opacity only.
- Button press `active:scale-[0.98]`, 80ms. Expand / collapse
  `grid-template-rows 0fr -> 1fr`, 180ms out.
- No route transitions, no scroll-linked motion, no hover lifts on rows.
- The global `*` rule animates colour and opacity at 120ms and names its
  property list on purpose: the initial `all` would animate every re-layout on
  screens that repoll.
- **Reduced motion**: every animation and transition is cut (the block at the
  end of `index.css`), and any element whose class contains `animate-lamp-`
  (and its `::before` / `::after`) gets `animation: none` - the lamp is a still
  dot with a still halo.

### 4.4 Variants and safe areas

- `coarse:` = `@media (pointer: coarse)` - a finger, not a width. 44pt targets
  key off it.
- `standalone:` = `@media (display-mode: standalone)`.
- `pt-safe` = `max(env(safe-area-inset-top), 0px)`, `pb-safe` =
  `max(env(safe-area-inset-bottom), 8px)`, `pl-safe` / `pr-safe` for landscape.
  They need `viewport-fit=cover` (in `index.html`). iOS 26.1 standalone PWAs
  can read the top inset as 0, so every bar keeps its own 52px minimum: a 0
  inset degrades to "bar under the status bar", never to overlapping text.
- `num` = tabular-nums; `scrollbar-none` hides a horizontal scroller's bar
  (filter pills, key row).
- `body`: `touch-action: manipulation`, tap highlight transparent (each
  control has a visible `:active`), and `overscroll-behavior: none` on `html`
  only under `(pointer: fine)`. Scrollers and sheets carry
  `overscroll-contain` themselves.

---

## 5. Icons and the brand mark

lucide-react only, stroke 1.75, `size-4` in text, `size-5` in the tab bar and
rail, always `aria-hidden` beside a word. **No emoji in the UI.**

| meaning | icon |
|---|---|
| Sessions / Machines / Health / Settings / New session | `MessagesSquare` / `Server` / `HeartPulse` / `Settings2` / `Plus` |
| origin platform / local / external | `Cloud` / `SquareTerminal` / `ExternalLink` |
| machine, folder, model, account | `Monitor`, `Folder`, `Cpu`, `UserRound` |
| offline / stale | `WifiOff` / `History` |
| report done / failed | `CircleCheck` / `CircleX` |
| warn | `TriangleAlert` |
| tools: Bash, Read, Edit/Write/MultiEdit, Grep/Glob, Task/Agent, TodoWrite, WebFetch/WebSearch, mcp__*, AskUserQuestion, other | `SquareTerminal`, `FileText`, `FilePen`, `Search`, `Bot`, `ListChecks`, `Globe`, `Plug`, `MessageCircleQuestion`, `Wrench` |
| thinking | `Brain` |
| claim / release keyboard | `Keyboard` / `KeyboardOff` |
| send / jump to latest | `ArrowUp` / `ArrowDown` |

**The mark**: a rounded-square tile with a prompt chevron `>` and a magenta
lamp at its lower right - "the agent is waiting on you" as a glyph. Wordmark
"workflow" in Instrument Sans 650 beside it on the rail / sidebar only.

Icon files live in `public/assets/icons/` (the panel server serves only
`/assets/*`, the manifest and the SPA routes, `wm_panel/main.py`):

- `icon.svg` is the source for `icon-32.png`, `icon-192.png`, `icon-512.png`
  (purpose `any`): the tile on a transparent canvas.
- `icon-maskable-512.png` and `apple-touch-icon.png` (180) are full-bleed
  `#0d0f17` with the chevron and lamp, no tile, inside the 80% safe zone. Their
  source:

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><rect width="512" height="512" fill="#0d0f17"/><g transform="translate(256 256) scale(1.2) translate(-256 -256)"><path d="M168 192 L240 256 L168 320" fill="none" stroke="#f2f3f8" stroke-width="36" stroke-linecap="round" stroke-linejoin="round"/><circle cx="332" cy="308" r="30" fill="#f76eb3"/><circle cx="332" cy="308" r="54" fill="none" stroke="#f76eb3" stroke-opacity=".35" stroke-width="10"/></g></svg>
```

- Rasterise on macOS with `sips -s format png -z <n> <n> <file>.svg --out <file>.png`.

**PWA**: `manifest.webmanifest` - name `workflow-murygin`, short name `Agents`,
standalone, `start_url` and `scope` `/`, background and theme `#0D0F17`, icons
192 + 512 (`any`) and 512 (`maskable`). `index.html` carries
`viewport-fit=cover`, `apple-mobile-web-app-title` "Agents", the icon links and
status bar style `black-translucent`. `theme-color` is `--ground` in both
themes (`#0d0f17` / `#f2f4f7`), in `THEME_COLOR` and in the inline script.

---

## 6. Layout

Breakpoints are Tailwind's: `md` 768, `lg` 1024, `xl` 1280.

```
iPhone  <768              iPad portrait 768-1023      >=1024                     >=1280 Session
+------------------+     +----+-------------+        +----+-------+--------+    +----+------+--------+------+
| title / app bar  |     |rail| one pane    |        |rail| list  | detail |    |rail| list | chat   | insp |
| content          |     | 72 | list OR     |        | 72 | 340   |        |    | 72 | 360  |        | 320  |
|                  |     |    | detail      |        |    |       |        |    |    |      | dock   |      |
+------------------+     +----+-------------+        +----+-------+--------+    +----+------+--------+------+
| tab bar 56 + safe|
+------------------+
```

- **One `<nav aria-label="Primary">`**, restyled by breakpoint, so the DOM has
  one copy of each link. `< md`: fixed bottom tab bar `h-14 pb-safe`, five
  equal items (icon over `caption` label), New session as a 44px ink circle in
  the middle; hidden on `/sessions/:id` and `/new`, which show a back chevron.
  `md+`: a 72px left rail, mark at the top, New session under it, Settings at
  the bottom; active tile `bg-well rounded-lg`.
- **Skip link** "Skip to content" first in the DOM, visible on focus.
- **Split view (lg+)** on `/` and `/sessions/:id`: list pane 340px (360 at xl),
  own scroll, right hairline; the selected row has `aria-current="page"` and
  `bg-well`. `/` at lg+ shows "Pick a session" in the detail pane.
- **Inspector (xl+)** on `/sessions/:id`: a 320px right column - the same
  element that is the collapsible "Session details" block below xl. One
  element, two placements, never two copies.
- **Page widths** for non-split screens: forms and reading `max-w-2xl`, grids
  `max-w-6xl`. Left-aligned inside the frame on md+.
- **No horizontal page scroll** at 320 and up: `break-words` on prose and free
  text, `overflow-x-auto` on tables, code and scrollable rows.
- **The Session frame** is `h-dvh` flex with the dock as the last flex child,
  so the dock rides above the iOS keyboard; the chat scrolls in its own
  `flex-1 min-h-0` region (no fixed heights, no double scroll).

---

## 7. Components

| component | file | look |
|---|---|---|
| `Lamp` | `components/Lamp.tsx` | `size-2` / `size-2.5` dot, `toneFill`, halo pseudo-element in `toneHalo`; `breathe` for starting/running, still halo for needs_input (+ `ping` on arrival), hollow ring for ended and machine offline; `aria-hidden` |
| `StatusChip` | `components/StatusChip.tsx` | `rounded-full px-2 h-6 text-caption font-medium`, `toneChip`, Lamp sm + `statusLabel` word, raw value in `data-state` |
| `StateChip` | `components/StateChip.tsx` | the same pill; an optional lucide icon instead of the lamp |
| `Button` | `ui/button.tsx` | radius md, `font-medium`; `sm` h-8, `default` h-10, `lg` h-12, `icon` size-10, and h-11 / size-11 on `coarse:`; variants `default` (ink), `outline`, `ghost`, `soft` (`bg-well`), `destructive` (outline in bad); focus `ring-2 ring-ring ring-offset-2` |
| `Segmented` | `components/Segmented.tsx` | `bg-well rounded-md p-1` track of `aria-pressed` buttons |
| `Tabs` | `ui/tabs.tsx` | the segmented look for Radix Tabs |
| `Sheet` | `ui/sheet.tsx` | bottom sheet `< md` (`rounded-t-xl`, grabber, `max-h-[85dvh]`, `pb-safe`), right drawer 420px `md+`; always a title |
| `Dialog` / `Confirm` | `ui/dialog.tsx`, `components/Confirm.tsx` | `bg-raised rounded-xl shadow-float`, docks to the bottom `< md`; the destructive confirm is the one filled red button in the app |
| `Section` | `components/Section.tsx` | sentence-case heading `text-lead font-semibold`, optional right action, then a card |
| `PanelCard` / `Well` | `components/Surface.tsx` | radius lg / md; toned cards keep the 3px rail, tints only on wells (never over `bg-well`) |
| `Notice` | `components/Notice.tsx` | toned well with a leading icon; `role=alert` vs `status` split kept |
| `Banner` | `components/Banner.tsx` | slim full-width bar, `rounded-lg`, tint + 3px rail + icon; never looks like an empty list |
| `EmptyState` | `components/EmptyState.tsx` | centred, icon in a 40px `bg-well rounded-lg` tile, one sentence, optional action; never toned |
| `Loading` | `components/Loading.tsx`, `ui/skeleton.tsx` | known-shape lists show static skeleton rows (`bg-well`, no shimmer) with `role=status`; everything else one line `Loading…` |
| `Field` | `components/Field.tsx` | label `text-meta font-medium text-muted-foreground` above, control, hint below |

Every component keeps its doc comment: it records why the component draws what
it draws.

**The button axis.** `default` = the primary next step (decided by the state:
the decision a screen waits on goes first and is drawn `default`, except a
destructive action, which keeps its outline); `outline` = reversible secondary;
`soft` = quiet secondary; `ghost` = dismissal; `destructive` = irreversible,
drawn as an outline because it must not be pressed by accident. No coloured
warning variant.

**Primitives not used**: `tooltip` (unreachable on touch and on a disabled
control - render the sentence), `collapsible` (unmounts closed content -
`Disclosure` / native `details` keep it mounted), `empty` (draws no border),
`badge` (StateChip draws the shell), `card` (PanelCard), `scroll-area` (native
overflow is right on a phone), `item`, `field`, `button-group`, `progress`,
`dropdown-menu`, `checkbox`.

Global states every screen handles: loading, core unreachable / misconfigured /
stale (`Banner`), empty (`EmptyState`), a refusal (`Notice`), an offline Mac
(warn lamp + "machine offline" wherever that Mac's data shows).

### 7.1 Session state language

| display state | lamp | motion | chip word | list group |
|---|---|---|---|---|
| `starting` | running, hollow | breathe | starting | Running |
| `running` | running, solid | breathe | running | Running |
| `needs_input` | signal, solid + halo | ping once on arrival | needs input | Needs you (rail + question line) |
| `idle` | idle, solid | none | idle | Other |
| `ended` | idle, hollow | none | ended | Other (title muted) |
| `unknown - machine offline` | warn, hollow | none | machine offline (+ `WifiOff`) | stays in its group |
| report `done` / `failed` | good / bad | none | done / failed (+ icon) | Session only |

Grouping is presentation only: the list is exactly what core returned, split in
place with core's order kept inside each group. An empty group is not drawn.

---

## 8. Accessibility

- WCAG 2.2 AA: text pairs measured in 2.2; non-text boundaries and the focus
  ring >= 3:1; magenta is never the only carrier (always a word).
- Targets >= 44x44 on `coarse:` for every control outside running text, >= 8px
  apart.
- Focus `focus-visible:ring-2 ring-ring ring-offset-2`, never removed; sticky
  bars never cover the focused element (`scroll-padding-bottom` on the
  scroller - on a phone that is the document, `html` in index.css).
- Landmarks: one `nav[aria-label=Primary]`, `main#main` (focus on route
  change), the inspector `aside[aria-label="Session details"]`, the dock a
  `section[aria-labelledby]`.
- The attention card's heading and question are `aria-live="polite"`; its
  answer buttons sit outside the region, because their notes are `Notice`s
  with their own role and would be announced twice inside it.
- Zoom: no `maximum-scale`. `lang="en"`.

---

## 9. Copy

1. **Sentence case** for every label the app owns.
2. **A control says what pressing it does**, in the words of the outcome:
   `Stop session`, not `Send stop command`.
3. **One helper line per control at most**, only where the effect is
   genuinely surprising.
4. **No shouted words.**
5. **Mono values are `<span className="machine">`**, never backticks.
6. **One noun per thing**: a session, a machine (or "the Mac"), core, the
   panel, Telegram.
7. **An empty state names its own emptiness**, and points at the fix only when
   the fix is not already on screen.
8. **Never paraphrase core.** Every refusal is read back verbatim.
9. Visible copy changes from the redesign are limited to: `needs input`,
   `machine offline`, "Session details", "Pick a session", "Jump to latest",
   "Skip to content", "Reconnecting…", "Show all" / "Show more", "Browse
   folders…", "Starting…".

---

## 10. Components that carry behaviour

The look of these follows sections 6-7; their behaviour does not move.

- **`Confirm`** - the one confirmation shape. `typed` keeps the confirm button
  disabled until the exact string is typed (a misclick guard, not a security
  control); `destructive` is stated per call site; the typed field is a form
  so Enter works; Cancel is `ghost`.
- **`Terminal` / `TerminalKeys`** - one tmux pane over the Session screen's one
  socket. A drop shows `disconnected` until a retry opens; a reconnect holds no
  writer claim. Keys and resizes are claim-gated. The container div is never
  conditionally unmounted or wrapped in a collapsing primitive (xterm attaches
  on mount). Each key keeps its `aria-label`.
- **`ControlStrip` / `AnswerButtons`** - the message box sends text and Enter
  as one acked frame with `guard: "prompt"` and is off while a dialog or menu
  is open; quick keys stay. core's "Answer in the panel" shows as "Answer in
  the terminal". An answer press claims first; a refused claim consumes
  nothing; a press whose keys did not arrive reopens the question.
- **`ChatView`** - the transcript over the same socket, each line once by file
  and offset, re-attach on a gap at most once per 2s. Virtualized, follows the
  end while the reader is at the end. Chat opens first on a phone; the last
  tab is kept in `wm.session.tab`; Debug is kept in `wm.chat.debug`.
- **`HistoryTab`** - asked for once when opened, never polled; 503 / 504 read
  as warn Notices with Try again.

---

## 11. What not to change

### 11.1 Frozen

- **The doc comments.** Keep every comment whose subject survives a change;
  where a change makes a claim false, update the claim.
- **Everything is rendered as text**: no `dangerouslySetInnerHTML`.
- **`aria-pressed` on every toggle** - tests read it, and colour alone must not
  carry state.
- **Accessible names and label text that tests read.** Change the label and the
  test in the same commit, or neither.
- **The SPA enumeration.** Every route in `App.tsx` has its entry in
  `wm_panel/main.py`; `panel/tests/test_main.py` compares the two.
- **No Prettier**, ever. Short dash `-` only.

### 11.2 The traps

1. **Disabled submits stay disabled**, with an always-rendered
   `aria-describedby` reason.
2. **A closed `ui/collapsible` removes its children from the DOM**; use
   `Disclosure` or `details`.
3. **Radix `Select` does not answer `fireEvent.change`**; a test that changes a
   select by label needs a native `<select>`.
4. **`Terminal`'s container div must stay mounted.**
5. **Opacity modifiers**: a tint rendering SOLID lost its `<alpha-value>`; a
   tint rendering as NOTHING is off the by-five scale.
6. **`ease-out` is the panel's curve**, not Tailwind's default.
7. **`text-lg` is not on the scale**, and nor is anything under 12px.
8. **`getAllByRole('link')` counts every link in the document**; a loading
   branch returns `<Loading />` alone.
9. **`-apple-system-body` is iOS-only by its `@supports` guard**; dropping the
   touch-callout test shrinks the panel to 13px on macOS Safari.
