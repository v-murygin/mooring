# Panel design system - Happy-derived

The design rules for `panel/web`. The values themselves live in three files -
`src/index.css` (the tokens), `tailwind.config.js` (the scales and the colour
names) and `src/lib/tone.ts` (every status colour class) - and this document
says what they are and what a screen may do with them. Where it states a rule,
the rule is the answer: a screen does not re-decide it.

The layout, flows, controls and look are adapted from Happy
(`slopus/happy`, MIT, the React Native / web app at `b5acacff`); the features,
data, brand and copy are ours. Every adapted file carries an `Adapted from`
header and a row in `THIRD_PARTY.md`.

Behaviour is not this document's: API calls, socket frames, guards, refusals
and test-pinned copy are the code's and do not move for a look.

---

## 1. Direction

A remote control for Claude Code agents on the owner's Macs, drawn the way
Happy draws its sessions. One owner, mostly on an iPhone between other things,
sometimes an iPad, a desktop with a terminal open. The primary job: **see what
is waiting on me, answer it, keep typing to an agent.**

Settled decisions:

1. **Grayscale, and the only colour is a state.** No brand hue. White (light)
   or black (dark) ground, grey grouped cards, hairlines; iOS system blue for
   working, green for ok, red for failed, yellow for degraded.
2. **Orange means "waiting on you" and nothing else** (2.6). One glance at any
   screen answers "is anything waiting on me": an orange dot.
3. **Happy's shape**: a sidebar shell from 768 (sessions list always beside
   the screen), a floating bottom bar on the phone, sessions as grouped rows
   with a project avatar, a session screen that is a centred 800px column with
   the composer at the bottom, settings and machines as grouped lists.
4. **Planes are the structure**: ground / sidebar / card / surface / well,
   plus raised for floating layers (2.1).
5. **One status scale, six roles**, chosen by what the reader must do (2.4).
6. **Type**: the system UI face (SF on Apple devices) for every sentence,
   label and number; JetBrains Mono only for paths, ids, code and Bash
   output (3).
7. **Radius has a hierarchy** - 6 / 10 / 16 / 24 - and cards cast no shadow
   (4).
8. **Motion is small and purposeful**: a pulsing dot, a shimmering working
   title, sheets, a press. No route transitions, no scroll-linked motion, no
   hover lifts (4.3).
9. **Light and dark**, default system, persisted, applied before first paint
   (`src/lib/theme.ts` + the inline script in `index.html`, which must agree on
   key, query and theme-color values). The dark palette is the `.dark` class
   on `<html>`, set by those two.

What was avoided on purpose: an accent used for everything (the one hue that
is not a plain state is reserved for one meaning); the SaaS card kit (no card
shadows, a radius hierarchy instead); mono on every label; all-caps section
titles (Happy uses them; we keep sentence case).

---

## 2. Colour

All colour tokens are HSL triplets in `src/index.css`, wrapped by
`tailwind.config.js` as `hsl(var(--x) / <alpha-value>)`. Each triplet
round-trips exactly to the hex in 2.1.

### 2.1 Tokens

| token | light | dark | use |
|---|---|---|---|
| `--ground` | #FFFFFF | #000000 | main panel, phone page |
| `--sidebar` | #F7F7F8 | #0F0F10 | sidebar column, sheet ground on the phone |
| `--card` | #F2F2F4 | #1C1C1E | grouped cards (`ItemGroup`, list groups); chips and badges inside the dock's raised cards |
| `--surface` | #FFFFFF | #1C1C1E | inputs, popover content |
| `--well` | #EBEBED | #2C2C2E | inset: code, tool detail, chips, keys, the selected row |
| `--raised` | #FFFFFF | #2C2C2E | floating: bottom bar, popover, sheet, dialog (with `shadow-float`); the dock's answer card and composer |
| `--border` | #E5E5EA | #38383A | hairlines (`border-hairline`, 4.4) |
| `--border-strong` | #D1D1D6 | #48484A | hover and pressed edges |
| `--foreground` | #111111 | #FFFFFF | text |
| `--muted-foreground` | #636366 | #98989F | secondary text |
| `--subtle-foreground` | #85858A | #6C6C70 | decoration only, never text (a row's chevron, the empty-panel mark) |
| `--input` | #7C7C80 | #7C7C80 | boundary of every transparent control |
| `--primary` / `-foreground` | #111111 / #FFFFFF | #FFFFFF / #000000 | the ink pill (New session, Start, Resume), the primary button |
| `--bubble` / `-foreground` | #F0EEE6 / #111111 | #2C2C2E / #FFFFFF | owner's chat bubble (Happy's values) |
| `--terminal` | #0B0B0C | #0B0B0C | Bash output, both themes |
| `--focus` | #0062CC | #0A84FF | focus ring only |
| `--st-idle` | #636366 | #98989F | idle, ended, labels that are not states |
| `--st-running` / `-dot` | #0062CC / #1F7AE0 | #0A84FF / #0A84FF | working |
| `--st-blocked` / `-dot` | #A04F00 / #D46A00 | #FF9F0A / #FF9F0A | waiting on you - the only orange |
| `--st-good` / `-dot` | #1A7030 / #2D9A47 | #30D158 / #30D158 | ok |
| `--st-bad` | #C8000F | #FF453A | failed |
| `--st-warn` | #7A5D00 | #FFD60A | degraded, offline, stale (always with glyph + word) |
| `--syn-keyword` | #1D4ED8 | #569CD6 | code: keywords |
| `--syn-string` | #047857 | #CE9178 | code: strings |
| `--syn-comment` | #5F6672 | #73A15E | code: comments |
| `--syn-number` | #0B7285 | #B5CEA8 | code: numbers, constants |
| `--syn-function` | #9333EA | #DCDCAA | code: function names |
| `--syn-default` | = `--foreground` | #D4D4D4 | code: everything else |
| `--syn-inserted` | #1A7030 | #30D158 | a diff fence's added lines |
| `--syn-deleted` | #C8000F | #FF6961 | a diff fence's removed lines (the bad red is 4.09:1 on the dark well) |

The `-dot` variants are a filled dot's colour: a non-text mark owes 3:1, so in
light it may be brighter than the text colour; in dark the two are one value.
Tones without a `-dot` variant draw their dot in the text colour.

The syntax colours are Happy's (`theme.ts` `syntax*`), except light string,
number and comment and dark comment, which are moved along their own hue until
each clears 4.5:1 on `--well`, where code blocks sit.

`--shadow-float`: light `0 8px 24px -8px rgb(0 0 0 / 0.18)`, dark
`0 8px 24px -8px rgb(0 0 0 / 0.6)`.

shadcn aliases point at the planes: `--background: var(--ground)`,
`--popover: var(--raised)`, `--secondary` / `--muted` / `--accent: var(--well)`,
`--destructive: var(--st-bad)`, `--ring: var(--focus)`. `--card` is a plane of
its own, not an alias, so shadcn's `bg-card` is the grouped-card grey. Every
literal in `:root` is restated under `.dark`; an alias re-resolves for free and
is not repeated.

The planes do not point the same way in both themes, deliberately: in dark
they climb from a black ground (sidebar, card = surface, well = raised, each
lighter); in light the ground and every input are white and the card and well
are greys below it.

### 2.2 Measured contrast

WCAG 2.x relative luminance, computed from the hex values in 2.1. Every figure
is the WORST of `--ground`, `--sidebar` and `--card` unless the row says
otherwise.

| pair | light | dark | target |
|---|---|---|---|
| `--foreground` | 16.89 | 17.01 | >= 7 |
| `--muted-foreground` (and `--st-idle`) | 5.36 | 5.94 | >= 4.5 |
| every status colour as text | >= 5.19 (running) | >= 4.66 (running) | >= 4.5 |
| status text on `--well` (forbidden, 2.3) | >= 4.87 | 3.82 (running), 4.09 (bad) | - |
| status text on `--raised` | >= 5.80 | 3.82 (running), 4.09 (bad); `st-blocked` 6.78 | - |
| status dots (`-dot`, or the text colour) | >= 3.20 (blocked dot) | >= 4.66 (running) | >= 3 |
| `--st-blocked` on its own `/10` tint | 4.54 (card), 5.03 (ground) | 6.93 (card), 5.60 (raised) | >= 4.5 |
| other status text on its own `/10` tint, over card | >= 4.51 | 4.20 (running) | - |
| status text on its own `/15` tint, over card | 4.14 (bad) - 4.51 | 3.90 (running) | - |
| `--foreground` on any status `/10` or `/15` tint | >= 12.88 | >= 11.76 | >= 7 |
| `--input` boundary | 3.72; 3.49 on well | 4.09; 3.35 on well and raised | >= 3 |
| `--focus` ring, worst of all six planes | 4.87 (well) | 3.82 (raised) | >= 3 |
| `--subtle-foreground` (a mark, not text), worst of every plane it sits on | 3.08 (well) | 3.25 (card) | >= 3 |
| bubble text | 16.26 | 13.94 | >= 7 |
| primary pill text | 18.88 | 21.00 | >= 7 |
| destructive fill text | 6.06 | 6.16 | >= 4.5 |
| syntax colours on `--well`, diff lines included | >= 4.52 (function) | >= 4.64 (comment) | >= 4.5 |
| `--muted-foreground` on `--card` inside a raised dock card | 5.36 | 5.94 | >= 4.5 |
| plane steps ground->sidebar / ground->card / card->well | 1.071 / 1.118 / 1.065 | 1.096 / 1.234 / 1.221 | separable; hairlines carry the rest |

The rows that miss their target are why the rules in 2.3 exist: status text
never sits on the well or a floating layer, and the only status text on a tint
is the blocked orange at `/10`.

### 2.3 Rules for colour

- **Every colour entry carries `/ <alpha-value>`.** Without it an opacity
  modifier has nothing to inject alpha into and a tint renders SOLID.
- **Opacity modifiers are multiples of five.** Tailwind's scale is 0-100 in
  steps of five; `/12` emits no rule and the tint silently vanishes.
- **Status text sits on ground, sidebar, card or surface only** - never on
  `--well`, and never on `--raised` (in dark, raised is the well's value). A
  state inside a popover or sheet sits on a `--surface` element in it, or is a
  dot plus `--foreground` text. One measured exception: the answer card is on
  `--raised` (so in dark it stands a step above the card grey), and its
  "Needs your answer" is `st-blocked`, 6.78:1 there; no other status colour
  goes on it.
- **The dock's two cards** (the answer card and the composer) are `--raised`:
  white in light, #2C2C2E in dark, one step above the card grey, so each reads
  as a lit plane over the black ground and not only as a hairline. A fill
  inside them (a chip, a number badge, the picked answer) is `--card`, the
  plane below, never `--well` (the same value as raised in dark).
- **Tints: `/10` and `/15` only, and the only status text on a tint is
  `st-blocked` on its own `/10`** (the answer card's word). Any other tint is a
  ground under `--foreground` text, or decoration with no text on it. A tint is
  never composited over `--well`.
- **`bad` and `warn` are never told apart by colour alone** - glyph + word.
- **`--subtle-foreground` is decoration, never text.** A mark that repeats
  what is already on screen - a row's chevron, the large mark on the empty
  main panel - held to 3:1 on every plane. Every word, a `-` placeholder and a
  line number included, is `--muted-foreground`. The answer to "I want this
  quieter" is `--muted-foreground` one size down, not a fourth grey.
- **`--input` is the boundary of every transparent control** (Input, Textarea,
  Select trigger, `outline` and `quiet` buttons, Toggle, the Switch's
  unchecked track) - WCAG 1.4.11 wants 3:1. `--border-strong` is decoration
  and owes nothing.
- **`--primary` is ink**, never a hue: no brand colour competes with the status
  scale.
- **`--terminal` is dark in both themes.**
- **Avatars never use orange or red** (`ProjectAvatar`'s palette, 7).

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
| session `unknown - machine asleep` | `idle` |
| machine `online` | `good` |
| machine `offline` | `warn` |
| machine `asleep` | `idle`, hollow lamp |
| report or command `done` | `good` |
| report or command `failed` | `bad` |
| `Age` past `warnAfterMin` | `warn` |
| CopyLine "not copyable" | `warn` |
| every refusal from core | `bad` |
| "asked for" confirmations | `idle` |
| Banner `unreachable` / `misconfigured` | `bad` |
| Banner `stale` | `warn` |
| socket disconnected / `Reconnecting…` | `bad` |
| `Mac offline` | `warn` |
| Controls notes `Not sent - the Mac is offline`, `Not confirmed ...`, a turn-running, too-long, Claude-stopped or `/model` refusal; an answer that was not taken (`The agent no longer waits for this answer`) | `warn` |
| Controls note `the question is gone` | `bad` |
| usage meter < 70% / 70-89% / >= 90% | ink (`bg-foreground/70`) / `warn` / `bad` |

### 2.5 `src/lib/tone.ts` - the only place a status colour class is written

| export | draws |
|---|---|
| `toneText` | text in the tone |
| `toneDot` | `bg-st-<t>-dot` where the tone has one, else `bg-st-<t>` - a status dot |
| `toneRail` | `border-l-[3px]` in the tone; `idle` draws NOTHING (`border-l-0`) |
| `toneTint` | `bg-st-<t>/15`, for a block whose whole subject is the state; `idle` none |
| `toneChip` | the state pill: `bg-st-<t>/15 text-st-<t>`; `idle` = `bg-well text-st-idle` |
| `toneFill` | `bg-st-<t>` - the lamp's dot |
| `toneHalo` | `bg-st-<t>/35` - the lamp's halo |
| `statusTone(word)` | the mapping in 2.4 for session, report and command words |
| `statusLabel(word)` | the chip word: `needs_input` -> `needs input`, `unknown - machine offline` -> `machine offline`, `unknown - machine asleep` -> `machine asleep`, everything else verbatim |

`toneChip` and `toneTint` put
status text on a `/15` tint, which 2.2 measures under 4.5:1 over a card; the
`StatusChip` / `StateChip` are a dot plus a word with no fill (7), and
no new screen uses a filled status pill.

A tint never stands alone - it always has a rail, a dot or a word with it. The
raw state value stays on the element as `data-state`.

### 2.6 The orange rule

`--st-blocked` (and `--st-blocked-dot`) is spent ONLY on "waiting on you":

- a `needs_input` row's dot (it replaces the row's time),
- the "Needs you" group count,
- the answer card's border, icon and "Needs your answer" word,
- the status row's "waiting for you",
- the dotted favicon (`public/assets/icons/icon-attention.svg`, `#FF9F0A`).

Never on buttons, links, focus rings, syntax colours, avatars, the wordmark or
emphasis of any other kind. A screen that wants emphasis for anything else
uses weight or size. No row tint in orange: a tint on several rows turns the
list orange. Orange is never alone: the dot carries an `sr-only` "needs
input", the card carries the h2 word.

### 2.7 No raw palette class

No app file names a raw Tailwind palette colour (`zinc-`, `rose-`, `amber-`,
`sky-`, `violet-`, `emerald-`, `red-`) and there are no `dark:` colour
overrides. Copied code converts by this table and nothing else:

| raw | becomes |
|---|---|
| `text-zinc-100` `text-zinc-200` `text-zinc-300` | `text-foreground` |
| `text-zinc-400` `text-zinc-500` | `text-muted-foreground` |
| `text-zinc-600` | `text-muted-foreground` (text); `text-subtle` only for a decorative mark |
| `border-zinc-700` `border-zinc-800` `border-zinc-900` `border-zinc-300` | `border-border` |
| `border-zinc-500` `border-zinc-600` | `border-border-strong` |
| `bg-zinc-100` | `bg-primary` |
| `bg-zinc-950` | `bg-surface` |
| `text-zinc-900` | `text-primary-foreground` |
| any status-looking hue | look the word up in 2.4; if it is not there, it is `idle` |
| a Happy colour constant | the token in 2.1 it maps to; never the literal |

**The check: `grep -rnE 'zinc-|rose-|amber-|sky-|violet-|emerald-|red-'
src/routes src/components --include='*.tsx' | grep -v components/ui/` prints
nothing.**

---

## 3. Type

- **Sans = the system UI stack** (`font-sans`, the body default):
  `-apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", Roboto,
  "Helvetica Neue", sans-serif` - what Happy's current clients draw with, SF on
  every Apple device, zero bytes. Every sentence, label, title and number.
  Weights 400 / 500 / 600 / 700 (650 for `title`).
- **Mono = JetBrains Mono Variable** (`font-mono`, the `.machine` class):
  self-hosted, imported in `src/main.tsx` from `@fontsource-variable/jetbrains-mono`
  (5.3.0, OFL-1.1, notice in `THIRD_PARTY.md`) and bundled by Vite into
  `dist/assets`. No CDN at runtime; the system mono stack stays behind it and
  `font-display: swap` comes with the package. Paths, session ids (`cs-412`),
  shas, tool names and arguments, code, diffs, Bash output.

**The split.** `.machine` (mono + tabular-nums) is for mono values only. Machine
NAMES, durations, counts, percentages and versions are sans with the `num`
utility (tabular-nums). Every `.machine` value carries `translate="no"`.

**The scale** (`fontSize`, rem at a 16px root; 12px is the floor):

| key | size / line | weight | tracking | use |
|---|---|---|---|---|
| `caption` | 0.75 / 1rem | 500 | +0.01em | status row, timestamps, bottom bar labels |
| `meta` | 0.8125 / 1.125rem | 400-500 | | row second line, tool args, section titles in grouped lists |
| `body` | 0.9375 / 1.375rem | 400 | | default UI text, sidebar rows (15px) |
| `prose` | 1 / 1.5rem | 400 | | chat markdown (Happy 16) |
| `lead` | 1.0625 / 1.375rem | 600 | | phone row title, header title (Happy 17) |
| `title` | 1.375 / 1.75rem | 650 | -0.01em | screen title md+ |
| `display` | 1.75 / 2.125rem | 700 | -0.02em | phone large title, empty states |

Weights are baked into the keys that name one; 400 is left to inherit so a
size class never undoes a `font-semibold` parent. `text-lg`, `text-2xl` and up
are not on the scale and are not used.

Rules:

- **Dynamic Type**: on iOS / iPadOS `html { font: -apple-system-body }` (inside
  `@supports (font: -apple-system-body) and (-webkit-touch-callout: default)`)
  sets the root from the owner's text-size setting - 17px at the default - and
  every rem follows. The touch-callout test keeps macOS Safari, which resolves
  `-apple-system-body` to 13px, on the 16px root. All sizes are rem; no text
  container has a fixed height.
- Section titles in grouped lists are `meta` 500 muted, sentence case (Happy
  uppercases them; we do not).
- `text-wrap: balance` on titles, `pretty` on prose.
- Inputs are at least 1rem (16px) so iOS does not zoom on focus.
- No all-caps. Sentence case everywhere.
- One `h1` per screen.

---

## 4. Space, radius, elevation, motion

### 4.1 Space

Tailwind's 4px scale. Page gutter `px-4` (< 768), `px-6` (768+). Readable
column (chat, dock, grouped lists, forms) `max-w-[800px] mx-auto` inside the
main panel (Happy `layout.maxWidth`). Grouped card rows `px-4 py-2.5`; between
groups `gap-6`. New stacks are `flex flex-col gap-*`. `gap-*` needs a flex or
grid parent - on a block parent it silently produces 0px, so a block parent
uses `space-y-*`. No component owns an outer margin; the gap belongs to the
screen's stack.

### 4.2 Radius and elevation

| radius | value | for |
|---|---|---|
| `rounded-sm` | 6px | chips' inner tokens, keys, inline code |
| `rounded-md` | 10px | buttons, inputs, a row's press highlight, tool rows, code blocks |
| `rounded-lg` | 16px | cards, the composer, the answer card |
| `rounded-xl` | 24px | sheets, popovers, dialogs, bubbles |
| `rounded-full` | - | pills, dots, the bottom bar capsule |
| `rounded-[28%]` | - | avatars (squircles) |

- **Cards are flat** on `--card`, no border needed against the ground; a card
  on a card-coloured plane takes a hairline. No card shadow, ever.
- **Only floating layers cast a shadow** (`shadow-float`): bottom bar, sheet,
  popover, dialog, the jump-to-latest button. They sit on `bg-raised`.
- The phone bottom bar and sticky headers are `bg-raised/80 backdrop-blur-xl`
  (headers `bg-ground/80`) plus a hairline.
- A well never contains a well. A third level is a second card.

### 4.3 Motion

| token | value |
|---|---|
| `duration-fast` / `duration-base` / `duration-slow` | 120 / 180 / 260ms |
| `ease-out` | cubic-bezier(0.22, 1, 0.36, 1) - replaces Tailwind's own `ease-out` |
| `ease-sheet` | cubic-bezier(0.32, 0.72, 0, 1) |
| `animate-pulse-dot` | opacity 1 -> 0.3, 1s ease-in-out, infinite, alternate (Happy `StatusDot`) - a working dot |
| `animate-shimmer` | background-position 100% -> 0% over the first 72% of 2350ms, then a pause, linear, infinite (Happy `theme.css`) - a working title's 300%-wide gradient |
| `animate-lamp-breathe` / `animate-lamp-ping` | the lamp's halo |
| `animate-sheet-in` / `animate-sheet-out` | translateY 100% <-> 0, 260ms sheet |
| `animate-fade-in` | 120ms |

- Animate transform, opacity and (shimmer only) background-position.
- Press = `active:opacity-70`, 80ms (Happy `BubblePressable`). Expand /
  collapse `grid-template-rows 0fr -> 1fr`, 180ms out. Popovers fade and scale
  .96 -> 1, 120ms.
- No route transitions, no scroll-linked motion, no hover lifts on rows.
- The global `*` rule animates colour and opacity at 120ms and names its
  property list on purpose: the initial `all` would animate every re-layout on
  screens that repoll.
- **Reduced motion**: every animation and transition is cut (the block at the
  end of `index.css`); any element whose class contains `animate-lamp-` (and
  its `::before` / `::after`) or `animate-pulse-dot` gets `animation: none` - a
  still dot; and `animate-shimmer` loses its animation and gradient and reads as
  plain `--muted-foreground` text.

### 4.4 Variants, utilities and safe areas

- `coarse:` = `@media (pointer: coarse)` - a finger, not a width. 44pt targets
  key off it.
- `standalone:` = `@media (display-mode: standalone)`.
- `pt-safe` = `max(env(safe-area-inset-top), 0px)`, `pb-safe` =
  `max(env(safe-area-inset-bottom), 8px)`, `pl-safe` / `pr-safe` for landscape.
  They need `viewport-fit=cover` (in `index.html`). iOS 26.1 standalone PWAs
  can read the top inset as 0, so every bar keeps its own 52px minimum: a 0
  inset degrades to "bar under the status bar", never to overlapping text.
- `border-hairline` = border width 1px, 0.5px on a 2x or 3x screen. Width only,
  all four sides; one edge is `border-t-hairline` / `-r-` / `-b-` / `-l-`.
  Never `border-b border-hairline` (that widens all four).
- `num` = tabular-nums; `scrollbar-none` hides a horizontal scroller's bar
  (filter pills, key row).
- `body`: `touch-action: manipulation`, tap highlight transparent (each
  control has a visible `:active`), and `overscroll-behavior: none` on `html`
  only under `(pointer: fine)`. Scrollers and sheets carry
  `overscroll-contain` themselves.

---

## 5. Icons and the brand mark

lucide-react only, stroke 1.75, `size-4` inline, `size-5` in bars, always
`aria-hidden` beside a word. **No emoji in the UI.** Happy's Ionicons map onto:

| meaning | icon |
|---|---|
| New session / Settings / Machines / Health | `SquarePen` / `Settings` / `Monitor` / `HeartPulse` |
| sidebar toggle / search / filter / info | `PanelLeft` / `Search` / `SlidersHorizontal` / `Info` |
| folder, permission mode, model, account | `Folder`, `Shield`, `Cpu`, `UserRound` |
| origin platform / external | `Cloud` / `ExternalLink` |
| offline / stale | `WifiOff` / `History` |
| asleep | `Moon` |
| question / permission | `CircleHelp` / `ShieldQuestion` |
| report done / failed | `CircleCheck` / `CircleX` |
| warn | `TriangleAlert` |
| send / stop / jump to latest | `ArrowUp` / `Square` / `ArrowDown` |
| chevrons, check, copy | `ChevronRight` / `ChevronDown` / `ChevronLeft`, `Check`, `Copy` |
| tools by `tool_kind`: command, read, edit, search, fetch, mcp, other (`ToolIcon.tsx`); a subagent, a todo list, a plan | `SquareTerminal`, `FileText`, `FilePen`, `Search`, `Globe`, `Plug`, `Wrench`; `Bot`, `ListChecks`, `ClipboardList` |
| thinking | `Brain` |

**The mark**: a rounded-square tile with a prompt chevron `>` and a lamp at its
lower right. The mark's lamp is the mark's own pink (`#F76EB3` in
`icon.svg`), not a token and not a state; in the app it is never the blocked
orange (2.6). Wordmark "Mooring" in the sans face
600 beside it in the sidebar's brand row only. In the main panel's empty
placeholder the mark is drawn in `--subtle-foreground`.

Icon files live in `public/assets/icons/` (the panel server serves only
`/assets/*`, the manifest and the SPA routes, `wm_panel/main.py`):

- `icon.svg` is the source for `icon-32.png`, `icon-192.png`, `icon-512.png`
  (purpose `any`): the tile on a transparent canvas.
- `icon-attention.svg` is the favicon while a listed session waits on the
  owner (`lib/attention.ts`): the same tile and chevron, the lamp dropped, and
  an orange `#FF9F0A` dot with a near-black ring at the top-right - one dot, so
  it still reads at 16px.
- `icon-maskable-512.png` and `apple-touch-icon.png` (180) are full-bleed
  `#0d0f17` with the chevron and lamp, no tile, inside the 80% safe zone. Their
  source:

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><rect width="512" height="512" fill="#0d0f17"/><g transform="translate(256 256) scale(1.2) translate(-256 -256)"><path d="M168 192 L240 256 L168 320" fill="none" stroke="#f2f3f8" stroke-width="36" stroke-linecap="round" stroke-linejoin="round"/><circle cx="332" cy="308" r="30" fill="#f76eb3"/><circle cx="332" cy="308" r="54" fill="none" stroke="#f76eb3" stroke-opacity=".35" stroke-width="10"/></g></svg>
```

- Rasterise on macOS with `sips -s format png -z <n> <n> <file>.svg --out <file>.png`.

**PWA**: `manifest.webmanifest` - name `Mooring Panel`, short name `Mooring`,
standalone, `start_url` and `scope` `/`, background and theme `#000000`, icons
192 + 512 (`any`) and 512 (`maskable`). `index.html` carries
`viewport-fit=cover`, `apple-mobile-web-app-title` "Mooring", the icon links and
status bar style `black-translucent`. `theme-color` is `--ground` in both
themes (`#ffffff` / `#000000`), in `THEME_COLOR` and in the inline script.

---

## 6. Layout

Breakpoints are Tailwind's: `md` 768, `lg` 1024, `xl` 1280. `lg` no longer
changes the shell.

```
phone <768                     tablet 768-1279                          desktop >=1280 (session)
+------------------------+     +-----------+-------------------+        +-----------+-------------------+----------+
| header (52 + safe)     |     | sidebar   | main panel        |        | sidebar   | main panel        | info     |
|                        |     | clamp(250,|  screen or        |        | 360       |  chat column 800  | 320      |
| content                |     | 30vw,360) |  placeholder      |        |           |  centred          | (toggle) |
|                        |     |           |                   |        |           |                   |          |
| ( tabs pill )  ( + )   |     | footer    |  dock (session)   |        | footer    |  dock             |          |
+------------------------+     +-----------+-------------------+        +-----------+-------------------+----------+
```

- **`< 768`**: one stack. Root screens (`/`, `/machines`, `/health`,
  `/settings`) show the floating bottom bar; detail screens (`/sessions/:id`,
  `/new`, `/machines?machine=<id>`) hide it and carry a back chevron.
- **`768+`**: the sidebar (`aside aria-label="Sidebar"`, `bg-sidebar`, a right
  hairline) is mounted on every route unless hidden by its toggle; its width
  is `clamp(250px, 30vw, 360px)`. The main panel and the sidebar list scroll
  on their own. Hidden, a 36px `PanelLeft` button ("Show sidebar") floats at
  the main panel's top-left. The sidebar state lives in memory only
  (`ShellContext`).
- **`1280+` on a session**: the Session info column (320) is open by default,
  toggled by the header's info button; below 1280 Session info is a Sheet
  (bottom sheet `< 768`, right drawer 420 from 768). One element, two
  placements, never two copies.
- **One `<nav aria-label="Primary">`**, six links in this DOM order: Sessions,
  Machines, Schedules, Health, Settings, New session. `< 768` on root routes it
  is the floating bottom bar: a capsule (`bg-raised/80 backdrop-blur-xl
  rounded-full shadow-float h-14`) with Sessions / Machines / Settings
  (Schedules and Health are in Settings > System on the phone), and a separate
  56px round ink New session button. `768+` it is the sidebar footer:
  Machines / Schedules / Health / Settings as icon buttons (28px with no gap
  for a mouse, 44px under a coarse pointer), New session as the `pill`, worded
  only where the footer has room (`AppNav.tsx`).
- **Skip link** "Skip to content" first in the DOM, visible on focus.
- **Readable widths**: chat, dock, grouped lists and forms
  `max-w-[800px] mx-auto` inside the main panel.
- **No horizontal page scroll** at 320 and up: `break-words` on prose and free
  text, `overflow-x-auto` on tables, code and scrollable rows.
- **The Session frame** is `h-dvh` flex with the dock as the last flex child,
  so the dock rides above the iOS keyboard; the chat scrolls in its own
  `flex-1 min-h-0` region (no fixed heights, no double scroll).

---

## 7. Components

"From" is the Happy file whose structure or logic a component adapts
(`packages/happy-app/sources/...` at `b5acacff`); such a file starts with the
`Adapted from` line and has a row in `THIRD_PARTY.md`. Every component
in the app follows this table.

| component | file | from | look |
|---|---|---|---|
| `ItemGroup`, `Item` | `components/ItemGroup.tsx` | `ItemGroup.tsx`, `Item.tsx` | a `section` with an optional title (`meta` 500 muted) over a `ul` card (`bg-card rounded-lg overflow-hidden`), rows split by hairlines inset to the text column, optional footer. `Item`: min-h-11 (coarse 12) `px-4 py-2.5`, optional 28px icon tile, title `body`, subtitle `meta` muted, `detail`, `chevron`, `destructive`, `selected` (`Check`), `copy`; a `Link` (`to`), a `button` (`onClick`) or plain; press `active:bg-well` |
| `ProjectAvatar` | `components/ProjectAvatar.tsx` | `entityColor.ts` | `rounded-[28%]` squircle, colour from a hash of `machine_id + ':' + cwd` over Happy's palette minus orange/brown/red (`#955cdb #40a920 #309eba #368ad1 #c7508b #2d8659 #6366f1 #a855f7 #0891b2 #059669 #7c3aed #0284c7`), white initial 600; sizes 28 / 40 / 56; `aria-hidden`; faded = `grayscale opacity-50` |
| `ShimmerText` | `components/ShimmerText.tsx` | `ShimmerText.web.tsx` | gradient-clipped text muted -> foreground -> muted, `animate-shimmer`; reduced motion = plain muted text; text content unchanged |
| `Lamp` | `components/Lamp.tsx` | `StatusDot.tsx` | props kept; a dot `size-1.5` (sm) / `size-2.5` (md) / `size-3` (lg, list rows) in `toneDot`; working = `animate-pulse-dot`; `ping` = one 600ms scale pulse; hollow = ring only; `aria-hidden` |
| `StatusChip`, `StateChip` | as now | `ChatHeaderView` subtitle | no fill: dot (or icon) + word in the tone colour (`meta`); words unchanged; raw value in `data-state` |
| `Button` | `ui/button.tsx` | `RoundButton.tsx`, `PermissionFooter` | radius md, `font-medium`; `sm` h-8, `default` h-10, `lg` h-12, `icon` size-10, `icon-sm` size-8 (coarse size-11); variants `default` (ink), `outline`, `ghost`, `soft` (`bg-well`), `destructive` (outline in bad), `pill` (ink, `rounded-full h-10 px-4`), `quiet` (transparent, `border-input`, `rounded-md min-h-9`); press `active:opacity-70`; focus `ring-2 ring-ring ring-offset-2` |
| `Segmented`, `Tabs` | `components/Segmented.tsx`, `ui/tabs.tsx` | the native pill switcher | `bg-well rounded-full p-0.5` track, `bg-surface shadow-sm rounded-full` thumb, `h-8` (coarse `h-10`); `aria-pressed` kept |
| `Sheet` | `ui/sheet.tsx` | `AgentQuestionModal.tsx`, `PickerSheet.tsx` | bottom sheet `< 768` (`rounded-t-[24px]`, grabber, `pb-safe`), right drawer 420 from 768, `bg-sidebar`; always a title |
| `Popover` | `ui/popover.tsx` | web popovers | `rounded-xl bg-raised shadow-float p-1.5` |
| `Dialog` / `Confirm` | `ui/dialog.tsx`, `components/Confirm.tsx` | | `bg-raised rounded-xl shadow-float`, docks to the bottom `< 768`; the destructive confirm is the one filled red button in the app |
| `Banner` | `components/Banner.tsx` | `homeConnectionStatus.ts` | a slim line: dot + text in `warn` / `bad`, `rounded-md bg-card px-3 py-2`; kinds, roles and copy unchanged; never looks like an empty list |
| `EmptyState` | `components/EmptyState.tsx` | `EmptySessionsTablet.tsx` | centred 48px muted icon, `lead` sentence, optional `pill` action; never toned |
| `Notice` | `components/Notice.tsx` | | toned line with a leading icon on a plain plane; `role=alert` vs `status` split kept |
| `Loading` | `components/Loading.tsx`, `ui/skeleton.tsx` | | known-shape lists show static skeleton rows (`bg-well`) with `role=status`; everything else one line `Loading…` |
| `Field` | `components/Field.tsx` | | label `meta` 500 muted above, control, hint below |
| `UsageMeter` | `components/UsageMeter.tsx` | | 4px `rounded-full bg-well` track; fill per 2.4; `%` as text |
| `ShellContext` | `components/ShellContext.tsx` | `SidebarNavigator` | `{ sidebarOpen, setSidebarOpen }`, default open, memory only |
| `Sidebar` | `components/Sidebar.tsx` | `SidebarView.tsx`, `SidebarNavigator.tsx` | brand row (link "Sessions home", Hide sidebar), machine switcher (native select), search, Segmented + filter popover, the grouped list, the Primary nav footer |
| `AppNav` | `components/AppNav.tsx` | `TabBar.tsx`, `SidebarView.tsx` | the one Primary nav (6) |
| `SessionRow` | `components/SessionRow.tsx` | `FlatSessionRow.tsx`, `flatSessionRowPresentation.ts` | avatar, title (`ShimmerText` while working), one `meta` line, `listTime` top-right swapped for the orange dot on `needs_input`; faded when ended or its Mac is offline or asleep; current row `bg-well rounded-md`, `aria-current="page"` |
| `SessionHeader` | `components/SessionHeader.tsx` | `ChatHeaderView.tsx` | sticky `bg-ground/80 backdrop-blur-xl` + hairline; back chevron `< 768`; the title button opens Session info; under it state, agent and machine (`cs-N` only beside a title of its own); the tabs on the title's row (under it below 420px); `Info` button |
| `SessionInfo` | `components/SessionInfo.tsx` | `session/[id]/info.tsx` | `ItemGroup`s: Actions (Stop session), Account, Report, Session, Dates, Timeline; `aside aria-label="Session details"` at 1280+, a Sheet titled "Session info" below |
| `SessionName` | `components/SessionName.tsx` | - | Session info's name: the shown name (owner's, agent's, `cs-N`) with a ghost pencil Rename; inline form as `MachineName`: Save, "Use the agent's name" while the owner's is set, Cancel; refusal under the field |
| `ControlStrip`, `AnswerButtons` | as now | `AgentInput.tsx`, `AgentQuestionBanner.tsx`, `PermissionFooter.tsx` | the dock: answer card (`rounded-lg border-st-blocked/40`, with a details block above its buttons: the command on a `bg-card` fill, an edit's diff, a plan's Markdown with `--well` remapped to the card plane, or the tool's title), status row, key chips, the composer card with the morphing round primary button (`lib/composerAction.ts`) |
| Composer slots: `ComposerChips`, `ComposerTools`, `ComposerAttachments`, `ComposerAutocomplete`, `ComposerAbove` | `components/composer/` | `AgentInput.tsx` | the parts `ControlStrip` mounts, each reading `ComposerContext` (session, socket, offline, `features` = agent 0.4.0+, caret helpers, the outcome note). Action row, left to right: the mode chip and the model chip (`ModeModelChips`: `h-8 rounded-full bg-card px-2.5 caption muted`, coarse `h-11`, a Radix menu each, a spinner while it works), the `ContextGauge`, then Attach (`ComposerTools`). Above the box: the upload chips, and the autocomplete listbox inside the composer card (`role="combobox"` on the textarea, rows `role="option"`, max 8 visible). Above the dock's status row: the `TodoBar` |
| `ContextGauge` | `components/composer/ContextGauge.tsx` | `ContextGaugeIcon` | a 16px SVG ring, the percentage as `caption num` from md; muted below 70 %, `st-warn` from 70 %, `st-bad` from 90 %, never orange; the whole sentence in `sr-only` and the title; nothing when the tokens are unknown, and below md nothing under 70 % (a short arc there reads as a spinner) |
| `TodoBar` | `components/composer/TodoBar.tsx` | `AgentGoalBar` | one `min-h-9` (coarse 11) row in a `rounded-lg border bg-raised` card: `ListChecks`, "3 of 7" (`caption num`), the item in progress truncated, a chevron; opens the list inside `max-h-[40vh]`; absent when nothing is left to do |
| `CommandPalette`, `ShortcutsSheet` | `components/CommandPalette.tsx`, `components/ShortcutsSheet.tsx` | | a `cmdk` list in the `Dialog`: a 48px input, groups Sessions and Actions, `max-h-[50dvh]`; fine pointers only; focus returns to the opener. `lib/shortcuts.ts` is the one list of keys (the `?` sheet and the tooltips read it). The palette and the schedule screens (the time-zone picker) are the only `cmdk` users and load as their own chunks (`App.tsx`), so the main chunk leaves `cmdk` out. A schedule screen whose chunk fails to load shows the `Notice` "Could not load this screen." and a Reload button; a palette that fails is left out and the screen stays |
| `ChangesView`, `DiffView` | `components/ChangesView.tsx`, `components/DiffView.tsx` | | the Changes tab: repo and branch (mono), "4 files, +120 -33", one row per file (status letter in a 20px mono cell, path with the folder muted, counts in `--st-good` / `--st-bad` text only); a tap opens the file's unified diff with the chat's diff tints; its empty and failure states are `EmptyState` and `Notice` |
| `Fold`, `FoldStore` | `chat/render/RawJson.tsx`, `chat/folds.ts` | | a chat row that opens into a card (a native `details`, body mounted only while open); in the chat its open state lives in the `FoldStore` `ChatView` holds per socket, keyed by tool call id or item key |
| Tool row status | `chat/render/AssistantConversationContent.tsx`, `chat/clock.ts` | `tools/ToolView.tsx` | at the row's right: the call's time as `caption num` muted (a done or error row from 1 s up, entry to result timestamp; a running row counts whole seconds on one shared 1 s tick, only while the session is `running`), then the `st-running` ring and the word `sr-only`, the error alert, the cut-result size |
| `RunSummary`, `RunSheet` | `chat/render/RunSummary.tsx`, `chat/render/RunSheet.tsx` | `tools/views/TaskView.tsx` | under a subagent row, indented to its text column: the subagent's last 3 steps (its tools and subagents) as `meta` muted lines with a status at the right (`st-running` ring, `st-good` tick, `st-bad` alert, the word `sr-only`), then "+N more steps" and a ghost "Show full run"; the run opens in a `Sheet` (640 wide from 768) with its own virtualized list, and a subagent inside it opens its run in the same sheet. A run's steps are the items whose `parent` is the subagent's id |
| `MermaidBlock` | `components/MermaidBlock.tsx` | | a diagram card `rounded-lg bg-surface p-3`, scrolls sideways, `role="img" aria-label="Diagram"`, with a "Show source" toggle; the libraries load on the first diagram, in their own chunk; the SVG is sanitized and never raw HTML |
| `OfflineHelp` | `components/OfflineHelp.tsx` | | the numbered steps of `lib/offlineHelp.ts` in a warn `Well` (inline) or a `Sheet` ("What to check"), the commands as `CopyLine`s, the watchdog's Restart / Start behind the same `Confirm` words as the Watchdog section |
| `PushSettings` | `components/PushSettings.tsx` | | Settings > "Push notifications": one `ItemGroup` with the switch row, "Send a test" while on and a row per device with a Remove `IconAction`; the unsupported, install-first, denied and not-configured states are `Notice` lines |
| `CopyMessage`, `WorktreeSwitch`, `ForkDialog` | `chat/render/CopyMessage.tsx`, `components/WorktreeSwitch.tsx`, `components/ForkDialog.tsx` | | a Copy key on a message or command (hover or focus with a mouse, a 500 ms press on touch; "Copied" with a tick, "Not copied" when the browser refuses), and on an owner's prompt of the session's conversation a "Fork from here" key (`GitFork`) to its left, the same round 28px key (coarse 44px, 8px apart) revealed the same way; the "New worktree" switch row (the whole row is the switch); the fork dialog (message, model, effort, mode, worktree), titled "Fork cs-<id> from this message" when it comes from a prompt |
| `listTime`, `primaryAction`, `setAttention` | `lib/listTime.ts`, `lib/composerAction.ts`, `lib/attention.ts` | `sessionListTimestamp.ts`, `agentInputPrimaryAction.ts`, `FaviconPermissionIndicator.tsx` + `faviconGenerator.ts` | logic only |

Every component keeps its doc comment: it records why the component draws what
it draws.

**The button axis.** `default` / `pill` = the primary next step (decided by the
state: the decision a screen waits on goes first and is drawn `default`, except
a destructive action, which keeps its outline); `outline` = reversible
secondary; `soft` = quiet secondary; `quiet` = an answer choice (Happy's
permission buttons); `ghost` = dismissal; `destructive` = irreversible, drawn
as an outline because it must not be pressed by accident. No coloured warning
variant.

**Primitives not used**: `tooltip` on touch or on a disabled control (render
the sentence; the sidebar footer's icon buttons carry one beside their
`sr-only` label), `collapsible` (unmounts closed content - `Disclosure` /
native `details` keep it mounted), `empty` (draws no border), `badge`
(StateChip draws the shell), `card` (`ItemGroup`), `scroll-area` (native
overflow is right on a phone), `item`, `field`, `button-group`, `progress`,
`checkbox`. `dropdown-menu` is used only for the row context menu.

Global states every screen handles: loading, core unreachable / misconfigured /
stale (`Banner`), empty (`EmptyState`), a refusal (`Notice`), an offline Mac
(warn dot + "machine offline" / "offline" wherever that Mac's data shows), an asleep Mac
(idle hollow dot + `Moon` "asleep", muted).

### 7.1 Session state language

| display state | dot | motion | word | list |
|---|---|---|---|---|
| `starting` | running, hollow | pulse | starting | title shimmers; `sr-only` "running" |
| `running` | running, solid | pulse | running / "working" in the status row | title shimmers; `sr-only` "running" |
| `needs_input` | blocked, solid | ping once on arrival | needs input / "waiting for you" | "Needs you" group; the orange dot replaces the time; question line in `st-blocked` |
| `idle` | idle, solid | none | idle | plain |
| `ended` | idle, hollow | none | ended | faded |
| `unknown - machine offline` | warn, hollow, faded (Happy's disconnected dot) | none | machine offline; the dock's status row says "Mac offline" with `WifiOff` | faded, `WifiOff` + "offline" in `st-warn` |
| `unknown - machine asleep` | idle, hollow, faded | none | machine asleep | faded, `Moon` + "asleep" muted |
| report `done` / `failed` | good / bad | none | done / failed (+ icon) | Session only |

Grouping is presentation only: the list is exactly what core returned, split in
place with core's order kept inside each group - "Needs you" first, then one
group per machine in order of first appearance under a thin machine header. An
empty group is not drawn.

A machine header is a button (`aria-expanded`, `aria-controls`, a chevron) that
folds its group's list. A folded header shows the group's row count. The folded
machine ids are kept per browser in `localStorage` (`wm.sessions.collapsed`); a stored
value that is not a list of ids folds nothing. "Needs you" never folds. A group opens
when it comes to hold the open session, and the reader can fold it again.

---

## 8. Accessibility

- WCAG 2.2 AA: text pairs measured in 2.2; non-text boundaries, status dots
  and the focus ring >= 3:1; orange is never the only carrier (always a word,
  `sr-only` where the dot stands alone). Working is a word for the reader
  (`sr-only` "running"), not only a shimmer.
- Targets >= 44x44 on `coarse:` for every control outside running text (rows,
  chips, icon buttons, footer buttons, the bottom bar), >= 8px apart.
- Focus `focus-visible:ring-2 ring-ring ring-offset-2`, never removed; sticky
  bars never cover the focused element (`scroll-padding-bottom` on the
  scroller - on a phone that is the document, `html` in index.css). Opening
  Session info moves focus into it and closing returns it to the info button;
  the sidebar toggle keeps focus on itself.
- Landmarks: one `nav[aria-label=Primary]`, `aside[aria-label=Sidebar]`,
  `main#main` (focus on route change), Session info
  `aside[aria-label="Session details"]` at 1280+ and a Sheet titled "Session
  info" below, the dock a `section[aria-labelledby]`.
- Live regions: Loading, Notice, and the answer card's heading and question
  (`aria-live="polite"`); its answer buttons sit outside the region, because
  their notes are `Notice`s with their own role and would be announced twice
  inside it.
- Reduced motion: pulse, ping, shimmer and sheet slides off (4.3).
- Dynamic Type: rem everywhere; rows grow; the bottom bar labels may drop to
  icons (`sr-only` labels) at the largest sizes.
- Zoom: no `maximum-scale`. `lang="en"`; `translate="no"` on mono values.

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
9. **No Happy string** is used. Visible copy the redesigns added is limited
   to: `needs input`, `machine offline`, "Session details", "Pick a session",
   "Jump to latest", "Skip to content", "Reconnecting…", "Show all" / "Show
   more", "Browse folders…", "Starting…", and "Session info",
   "Hide sidebar" / "Show sidebar", "Search sessions", "working", "waiting for
   you", "Interrupt", "Show past conversations", "Copy session id", "Copy
   folder path", "Open in new tab", "Agents on your Macs", "+N more steps" (Happy-derived).

---

## 10. Components that carry behaviour

The look of these follows sections 6-7; their behaviour does not move.

- **`Confirm`** - the one confirmation shape. `typed` keeps the confirm button
  disabled until the exact string is typed (a misclick guard, not a security
  control); `destructive` is stated per call site; the typed field is a form
  so Enter works; Cancel is `ghost`.
- **`ControlStrip` / `AnswerButtons`** - the Session screen has no terminal:
  the browser sends a prompt, a decision or an interrupt over the Session
  screen's one socket, each as an acked frame, and shows a refusal (`stale`,
  `busy`, `too_long`, `bad_decision`, `not_mapped`, `offline`) as a note. The
  message box is there at once; Stop sends an interrupt. An
  answer press posts to core, which returns the agent's request id and the
  decision, then sends `decide` with that value; an ack that is not ok reopens
  the question. The answer card shows what the request is about, from the chat's
  item that carries the marker's `request_id` (`LiveFacts.requests`): a command,
  an edit's diff, a plan or a tool's title, clamped, keyed by the marker; with
  no chat open it shows the tool name alone. `QuestionForm` answers a dialog of several questions or a
  multi-select one step by step and submits through the same flow
  (`lib/decideAnswer`). The mode chip shows Mooring's mode names (Ask, Auto
  edit, Plan, Auto, Allowed only, Full access) and is read-only.
- **`ChatView`** - the chat items over the same socket
  ([chat items](../../docs/reference/chat-items.md)), merged by id, so an item
  sent live and again in a replay is one row. Virtualized, one row per item
  without a parent, follows the end while the reader is at the end; opening or
  closing a fold in a list longer than the screen lets go of the end ("Jump to
  latest" shows), so the row stays put as it grows. "Loading conversation" shows
  until the frame that ends the replay (`replay_done`) is drawn, and only then
  "No conversation yet". Fold state is one `FoldStore` per socket, so a fold
  survives its row's remount; "Collapse all" (disabled while nothing is open)
  closes them. A subagent run is never drawn inline: it opens in the run sheet.
  Debug adds each item's JSON under its row and shows attachment notices, in the
  run sheet too. Chat opens first on a phone; the last tab is kept in
  `wm.session.tab`; Debug is kept in `wm.chat.debug`.
- **`HistoryTab`** - asked for once when opened, never polled; 503 / 504 read
  as warn Notices with Try again.
- **Browser storage.** Every key goes through `lib/storage.ts` (a blocked or
  full storage is swallowed, so a screen never fails over a convenience) and
  is per browser: `wm.session.tab` (chat or changes), `wm.chat.debug`,
  `wm.seen` (unread marker: `{v, since, ids}`, 500 newest ids),
  `wm.draft.<session id>` and `wm.draft.new` (drafts, pruned after 30 days),
  `wm.push` (this device's push subscription: `{id, endpoint}`, to find "this
  device" in core's list).
- **The model and effort chips** never type `/model` or `/effort` (Claude Code
  would save them as the Mac's default): a pick asks, then restarts the session
  (stop, resume with the new values), only while it is idle or waiting;
  `lib/modelRestart.ts` holds the restart because the chip unmounts when the
  row ends.
- **The mode chip** is read-only: a session keeps its mode for its generation.
  It shows the transcript's mode written since the row's `start_result_at` (10 s
  past it, for a Mac clock ahead of core's), else the row's mode.
- **Attachments, the `/` and `@` lists, Changes and the mode chip** are hidden
  for a session whose machine's agent is below 0.4.0 (`lib/agentVersion.ts`).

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
4. **A socket call on a socket that is not open is refused at once** (`not_connected`), and an unanswered one settles to `not_confirmed` after 10 s; nothing is queued.
5. **Opacity modifiers**: a tint rendering SOLID lost its `<alpha-value>`; a
   tint rendering as NOTHING is off the by-five scale.
6. **`ease-out` is the panel's curve**, not Tailwind's default.
7. **`text-lg` is not on the scale**, and nor is anything under 12px.
8. **`getAllByRole('link')` counts every link in the document**; a loading
   branch returns `<Loading />` alone.
9. **`-apple-system-body` is iOS-only by its `@supports` guard**; dropping the
   touch-callout test shrinks the panel to 13px on macOS Safari.
