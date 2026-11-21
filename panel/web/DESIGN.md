# Panel design system

The design rules for `panel/web`. The values themselves live in three files -
`src/index.css` (the tokens), `tailwind.config.js` (the scale and the colour
names) and `src/lib/tone.ts` (every status colour class) - and this document
says why they are what they are and what a screen may do with them. Where it
states a rule, the rule is the answer: a screen does not re-decide it.

---

## 1. The direction

This is an INSTRUMENT PANEL for Claude Code sessions that run on a set of Macs.
Its world is session ids, machine names, state words, paths and a terminal. Its
audience is one person checking between other work, usually on a phone. The
page has one job: **is anything waiting on me, and is anything wrong.**

Nine decisions follow from that, and they are settled:

1. **Elevation is the structure.** Three named steps - `ground` (the page),
   `surface` (a card on the page), `well` (a block inset inside a card). When a
   card's fill equals the page's, a card is invisible and the only filled boxes
   are error tints - so "this box has a background" reads as "something is
   wrong". The ladder fixes both.
2. **One status scale, six roles**: `idle`, `running`, `blocked`, `good`,
   `bad`, `warn`. Defined once as theme variables. No app file names a raw
   Tailwind palette colour.
3. **Typography is the personality and it is not a webfont.** The panel is
   served from its own container with no CDN. Human sentences are the system UI
   stack; every machine value - session id, machine name, pid, sha, path,
   count, duration - is mono with `tabular-nums`. That split is the whole type
   treatment. One `h1` per screen. Scale is 12 / 13 / 14 / 16 / 20.
4. **Layout**: one column, two frame widths - `max-w-3xl` for what is read,
   `max-w-6xl` for what is scanned across - a 4px spacing scale, the card is the
   unit.
5. **The signature is a STATUS RAIL** - a 3px coloured gutter down the left
   edge of any card or row that carries state, drawn from the status scale. A
   calm row draws NO left edge at all, so a coloured rail is the only vertical
   accent anywhere in the panel and a quiet page is genuinely bare. One glance
   down a page says where the trouble is. Everything else stays quiet so this
   can be loud - in particular a card carries state on its EDGE and never on
   its fill. Spend the boldness here and nowhere else.
6. **Glyphs are decoration.** A glyph sits in a chip shell with a semantic
   colour, marked `aria-hidden`, and the word beside it carries the meaning.
   One glyph never carries two readings on one page.
7. **Motion: almost none.** Colour and opacity at 120ms. `prefers-reduced-motion`
   honoured globally.
8. **Light theme.** Three states - light, dark, system - default system,
   persisted in `localStorage`, applied before first paint, with `color-scheme`
   and the `theme-color` meta kept in agreement. The control lives on Settings.
9. **Copy**: one helper line at most per control, and only where the effect is
   genuinely surprising. Sentence case. A control says what pressing it does.

---

## 2. Tokens

### 2.1 Contrast targets, and what the chosen values measure

Every figure below is the WORST of the three elevation planes - `--ground`,
`--surface`, `--well` - not the best one. `--well` is a first-class text
background (agent prose, nested forms, every `Notice`) and is measured like the
other two.

| what | target | worst of ground / surface / well |
|---|---|---|
| body text (`--foreground`) | >= 7:1 | 12.67:1 light, 15.20:1 dark |
| secondary text (`--muted-foreground`) | >= 4.5:1 | 4.91:1 light, 6.21:1 dark |
| every status colour as text | >= 4.5:1 | 4.91:1 light, 5.34:1 dark |
| a status colour as text on its own `/15` tint | >= 4.5:1 | 4.54:1 light, 4.84:1 dark |
| `--foreground` on a `/15` tint | >= 7:1 | 13.17:1 light, 12.38:1 dark |
| `--muted-foreground` on a `/15` tint | >= 4.5:1 | 5.11:1 light, 5.06:1 dark |
| a `toneChip` border (`/70`) against what it sits on | >= 3:1 | 3.30:1 light, 3.53:1 dark |
| `--subtle-foreground` | >= 3:1 only | 3.66:1 light, 4.04:1 dark |
| one elevation step (ground->surface, surface->well) | 1.11 - 1.35:1 | 1.189 / 1.345 light, 1.122 / 1.116 dark |
| ground -> well, the two planes that can touch | >= 1.13:1 | 1.131 light, 1.252 dark |

`--subtle-foreground` is the ONLY token below 4.5:1. It may be used only for
text that is redundant - a `-` placeholder, a unit suffix beside a number that
is already stated, a path echoed under a value. It may never carry a fact on
its own, which is why `Field`'s `hint` is `--muted-foreground` and not this: a
form hint is the rule for the control beside it, and a rule is a fact. If you
are reaching for `--subtle-foreground` to make something quieter, use
`--muted-foreground` and a smaller size instead.

**Two rules that fall out of the arithmetic, and both are load-bearing.**

1. A tinted block is drawn on `--surface` or on `--ground`, never on top of
   `--well`. A tint composited over the well fill drops tone text to 3.7-4.1:1
   in light. So a toned `Well` DROPS `bg-well` and lets the tint be its fill -
   see 2.5. That is also why 4.3 says a well always sits inside a card.
2. `bad` and `warn` are 2.2 dE2000 apart under deuteranopia in LIGHT, which is
   the same colour. There is no triplet that separates them while keeping both
   above 4.5:1 and keeping warn recognisably amber. So **no `bad` / `warn`
   distinction may rest on colour alone, anywhere.** Every one of them carries
   its own glyph and its own word: `StateChip` has a `glyph` prop and puts the
   label in a plain span, and a list of `✓ / ✗` rows gives each row an `sr-only`
   word. If you are drawing a `bad` or a `warn` and there is no word beside it,
   the drawing is wrong.

### 2.2 The elevation ladder (`src/index.css`)

shadcn's variables are HSL triplets, because `tailwind.config.js` wraps each one
in `hsl()`; an `oklch()` literal there renders every primitive colourless.

`ground` / `surface` / `well` are the real names, plus `--border` and
`--border-strong`; the shadcn variables (`--background`, `--card`, `--popover`,
`--secondary`, `--muted`, `--accent`) are aliases onto them, so the primitives
inherit the ladder for free. `--destructive` is `--st-bad` and `--ring` is
`--st-running`.

The ladder does not point the same way in both themes, deliberately. In DARK it
climbs: ground L* 2.6 -> surface 8.4 -> well 13.3, each step about 1.12:1. In
LIGHT the card is the brightest plane and the well is DARKER than the page:
93.2 -> 100.0 -> 88.5. That is what a light interface looks like, and the
alternative - a well brighter than a white card - does not exist. What is held
equal across the themes is that all three planes are separable, including the
two that can touch: ground -> well is 1.131:1 in light and 1.252:1 in dark. At
about 1.05:1 a well sitting on the page vanishes in light while staying obvious
in dark.

The six status colours are each dark enough (light) or light enough (dark) to
clear 4.5:1 as text on their OWN `/15` tint over `--ground`, the thinnest
combination the panel draws. In dark, `running` and `blocked` are split by
LIGHTNESS and not only by hue (56% and 84%): at 62% and 72% they were 1.3
dE2000 apart under deuteranopia, the same colour, and a session's rail is the
only thing that says "this one is waiting on YOU". `good` sits at 58% against
`bad` for the same reason.

`--input` is the boundary of every transparent control (Input, Textarea, the
`outline` button, Toggle), so it is the "visual boundary of a user interface
component" WCAG 1.4.11 wants at 3:1, on the worst plane. `--border-strong` is
decoration beside a fill and a word and owes no 3:1.

Two global rules also live there: `* { transition-duration: 120ms }`, and a
`prefers-reduced-motion` block that cuts every animation and transition to
0.01ms (the dialogs fade, zoom and slide, and they open often).

`.machine` is the type split as one class - `font-mono tabular-nums` - for every
machine value and nothing else. `tabular-nums` is half the point: a column of
counts that jitters row to row is a column nobody scans.

### 2.3 `tailwind.config.js` - the scale and the colour names

- **Font families are named explicitly** - the system UI stack for `sans`, the
  system mono stack for `mono` - rather than left to Tailwind's default, because
  the panel is served with no CDN and leaving it implicit invites a webfont.
- **Five font sizes, each with its line height**: `eyebrow` 12, `meta` 13,
  `body` 14, `lead` 16, `title` 20. `text-lg` and `text-2xl` and up are not on
  the scale and are not used; 12px is the floor, so no `text-[11px]`.
- **Every colour entry carries `/ <alpha-value>`.** Without it an opacity
  modifier on a theme colour has nothing to inject alpha into and a tint
  renders SOLID.
- **Opacity modifiers are multiples of five.** Tailwind's own scale is 0-100 in
  steps of five, and `/12` compiles to nothing: no rule is emitted and the tint
  silently vanishes. Two symptoms, two causes: a tint rendering solid means
  `<alpha-value>` is missing; a tint rendering as nothing means the opacity is
  off the scale.

### 2.4 What each status role means, and the mapping

A role is chosen by **what the reader must do**, never by the word's mood.

| role | means | rail / text | tint |
|---|---|---|---|
| `idle` | nothing is happening and nothing is wrong | `--st-idle` | none, and no rail either |
| `running` | the machine has it, or is coming for it | `--st-running` | `/15` |
| `blocked` | it is waiting on YOU | `--st-blocked` | `/15` |
| `good` | measured and it passed | `--st-good` | `/15` |
| `bad` | it failed, or you cannot go on until you look | `--st-bad` | `/15` |
| `warn` | degraded, unverified, or not everything was checked | `--st-warn` | `/15` |

One alpha for all five tints, and it is `/15`.

**There is no seventh hue.** A label that is not a state - where something came
from, which account a session runs on - is `idle`, and its text in mono is the
whole signal. A seventh colour beside six status colours reads as a seventh
status.

**The mapping. Nothing on any screen picks its own colour.** A screen that draws
a word not listed here adds its row; a word with no row is `idle`.

| word | role | why |
|---|---|---|
| session `starting`, `running` | `running` | the machine has it |
| session `needs_input` | `blocked` | it is waiting on you - the one state the page exists to surface |
| session `idle` | `idle` | nothing is happening and nothing is wrong |
| session `ended` | `idle` | over; a failure says so in its own word beside it |
| session `unknown - machine offline` | `warn` | core has not heard from the machine, so the state is not known |
| machine `online` | `good` | its agent is heard from |
| machine `offline` | `warn` | its sessions cannot be reached until it is back |
| report or command `done` | `good` | it finished and said so |
| report `failed` | `bad` | the session said it did not get there |
| command `failed` | `bad` | the request did not happen |
| `Age` past `warnAfterMin` | `warn` | a "running" that has not moved is not progress |
| `Age` null | `idle` | |
| CopyLine "not copyable" | `warn` | |
| every refusal from core | `bad` | see `Notice`, 3.2 |
| "asked for" confirmations | `idle` | nothing went wrong and nothing waits on you |
| Banner `unreachable` / `misconfigured` | `bad` | |
| Banner `stale` | `warn` | |
| Terminal `you have the keyboard` | `good` | |
| Terminal `another viewer took the keyboard` | `warn` | also when this tab's claim was refused: someone else has it |
| Terminal `disconnected` | `bad` | |
| Controls `Mac offline` | `warn` | the agent's socket is down; nothing can be typed |
| Controls notes `Not sent - press again`, `Not confirmed ...`, a dialog refusal | `warn` | it can still be done, here or in the terminal |
| Controls note `the question is gone` | `bad` | this press cannot be repeated; the owner must look at the terminal |
| `EnabledMark` on / off | none | a switch that is on has not passed anything |

### 2.5 `src/lib/tone.ts` - the only place a colour class is written

Four maps from `Tone` to a class string, and every screen and component takes
its colour from one of them:

- **`toneText`** - text in a status colour.
- **`toneRail`** - THE SIGNATURE: `border-l-[3px]` in the tone. `idle` draws
  NOTHING (`border-l-0`) - not a grey rail, not the plain border. A 2px grey
  edge against 1px on the other three sides of every calm card is an asymmetry
  with no meaning, and a rail on every row is a rail on nothing. At 3px it
  reads as an edge of the object rather than a stripe drawn near it.
- **`toneTint`** - `bg-st-<tone>/15`, for a block whose whole subject is the
  state. Never on its own: a tint always has a rail, a chip or a word with it.
  A tint is composited over what is BEHIND it, so it is never put on top of
  `bg-well`; `Well` drops `bg-well` when it is toned.
- **`toneChip`** - an outline chip: border in the tone at `/70`, text in the
  tone. `/70` and not `/50`: a chip outline is a non-text indicator and WCAG
  1.4.11 wants 3:1 against what surrounds it, and `/70` is the first step where
  every tone clears that on `--surface` and `--well` in both themes.

Word-to-tone functions live beside the maps, one per vocabulary, so every screen
that shows the same word paints it the same.

### 2.6 No raw palette class

No app file names a raw Tailwind palette colour (`zinc-`, `rose-`, `amber-`,
`sky-`, `violet-`, `emerald-`, `red-`). Copied code converts by this table and
by nothing else - choosing between `text-muted-foreground` and `text-subtle` by
feel is how two screens end up with two designs, and a `text-zinc-400` is
unreadable on a white card.

| raw | becomes |
|---|---|
| `text-zinc-100` `text-zinc-200` `text-zinc-300` | `text-foreground` |
| `text-zinc-400` `text-zinc-500` | `text-muted-foreground` |
| `text-zinc-600` | `text-subtle`, UNLESS it carries a fact - then `text-muted-foreground` (2.1) |
| `border-zinc-700` `border-zinc-800` `border-zinc-900` `border-zinc-300` | `border-border` |
| `border-zinc-500` `border-zinc-600` | `border-border-strong` |
| `bg-zinc-100` | `bg-primary` |
| `bg-zinc-950` | `bg-surface` |
| `text-zinc-900` | `text-primary-foreground` |
| any status-looking hue | look the word up in 2.4; if it is not there, it is `toneText.idle` |

**The check: `grep -rnE 'zinc-|rose-|amber-|sky-|violet-|emerald-|red-'
src/routes src/components --include='*.tsx' | grep -v components/ui/` prints
nothing.**

---

## 3. Component inventory

### 3.1 The shadcn primitives

`src/components/ui/` holds the generated primitives. A screen uses the panel's
own component where 3.2 has one, and the primitive only where it does not.

| file | used | for |
|---|---|---|
| `button.tsx` | YES | every action |
| `input.tsx` | YES | every single-line field |
| `textarea.tsx` | YES | every multi-line field (a prompt, an answer) |
| `select.tsx` | YES | a choice from a known list (a model, a machine) |
| `switch.tsx` | YES | a state toggle that is not a form checkbox |
| `checkbox.tsx` | NO | `switch` covers the booleans |
| `label.tsx` | YES | inside `Field` |
| `table.tsx` | YES | every table |
| `dialog.tsx` | YES | `Confirm` |
| `alert.tsx` | YES | `Banner` |
| `badge.tsx` | NO | `StateChip` draws the chip shell itself (see 3.2) |
| `card.tsx` | NO | `PanelCard` replaces it - shadcn's `p-6` and `rounded-xl` are wrong for this density |
| `separator.tsx` | YES | a rule inside a card |
| `tooltip.tsx` | NO | a tooltip cannot be reached on touch or on a disabled control, which is every case the panel would want one for. Render the sentence |
| `collapsible.tsx` | NO | it unmounts closed content; `Disclosure` keeps it mounted (3.2) |
| `popover.tsx` | YES | `Field`'s `help` |
| `skeleton.tsx` | NO | a loading state is one honest line of text; a shimmer implies a shape that is not known yet |
| `spinner.tsx` | NO | for the same reason, and it would be the only continuous motion in the app, on a polling screen, decorating the least important moment. `Loading` renders the word |
| `empty.tsx` | NO | `EmptyState` replaces it - shadcn's `Empty` sets `border-dashed` with no border width, so it draws no border at all, and its `md:p-12` is a landing page |
| `progress.tsx` | NO | nothing measures a percentage |
| `tabs.tsx` | YES | the Session screen's Chat and Terminal tabs (`routes/Session.tsx`), both `forceMount`ed: xterm attaches to its container on mount, and the chat's stream lives in its view; and the machine card's Details and History tabs (`routes/Machines.tsx`) |
| `dropdown-menu.tsx` | NO | nothing has a menu |
| `scroll-area.tsx` | NO | native overflow is correct on a phone |
| `item.tsx` | NO | v4-authored; `PanelCard` plus the key/value grid in 4.6 cover its cases |
| `field.tsx` | NO | v4-authored and container-query driven; `Field` in 3.2 matches the forms |
| `button-group.tsx` | NO | action rows wrap, they do not group |
| `toggle.tsx` / `toggle-group.tsx` | NO | `Toggle` in 3.2 is an `aria-pressed` button |

**The button axis, and it is the only one.** No coloured `warning` variant: a
filled coloured button is the loudest control in the panel, and decision 5
spends the boldness on the rail.

| variant | means | for example |
|---|---|---|
| `default` | the primary next step | Start session, Save |
| `outline` | reversible secondary | Resume, Claim keyboard, Release keyboard, Turn on / Turn off, Edit |
| `destructive` | irreversible, or destroys work | Stop session, Remove machine |
| `ghost` | dismissal only | Cancel |
| `link` | a text-only control | copy, load more, show all N lines |

**The variant column is a button's draw when it is not the primary decision.**
A screen whose state is waiting on one decision puts that decision FIRST and
draws it `default` whatever the table says - "the primary next step", decided
by the state rather than written per button. The one exception is a
`destructive` action, which keeps its outline draw when it is first too,
because `destructive` means "do not press this by accident" and being first is
emphasis enough.

`destructive` is drawn as an OUTLINE and not a fill:
`border-destructive/70 text-destructive hover:bg-destructive/10` in place of
`ui/button`'s `bg-destructive`. Those are the buttons you must not press by
ACCIDENT, not the ones you are steered towards, and a filled coloured button
outshouts the rail. `Confirm`'s own confirm button stays FILLED - by then
pressing it IS the intent.

Sizes: `default` (h-9) for a screen's action row and every form submit; `sm`
(h-8) everywhere else; a smaller size only inside a table row or a list row.

**`badge.tsx`, if it is ever used.** Its generated `variant` axis defaults to a
SOLID pill (`bg-primary text-primary-foreground`), and a second `cva` axis does
NOT unset the first - so a `tone` axis added beside it still renders a solid
near-black or near-white pill with coloured text. The axis to give it is
`tone`, with `toneChip`'s six strings spelled out (a `ui/` file does not import
`src/lib/tone.ts`), `text-eyebrow font-medium`, and the `variant` axis DELETED,
not defaulted away. That is the shell `StateChip` draws today.

**`alert.tsx`**: `Banner` colours it with `toneChip` and `toneTint` and keeps
`text-foreground` for the body rather than the tone, which is what holds the
body above 12:1 on its own tint. A `Banner` renders on `--ground` and its tint
is measured there.

### 3.2 The panel's own components

Every one lives in `src/components/` unless stated. The doc comment in each
file is part of the design: it records why the component draws what it draws.

#### `PageShell` and `PageHeader` (`PageShell.tsx`)

```tsx
export function PageShell({ width = 'narrow', children }: {
  width?: 'narrow' | 'wide'
  children: React.ReactNode
}): JSX.Element

export function PageHeader({ title, titleHidden, meta, back, nav, children }: {
  title: string
  titleHidden?: boolean       // sr-only h1, see 4.4
  meta?: React.ReactNode      // the mono strip: session id, machine, model
  back?: { to: string; label: string }
  nav?: React.ReactNode       // sibling-screen links
  children?: React.ReactNode  // chips
}): JSX.Element
```

`mx-auto w-full px-4 py-4`, and TWO widths - the only prop, and there is no
third value:

    narrow  max-w-3xl   prose, forms, a session's detail - a measure that
                        stays readable. The default.
    wide    max-w-6xl   a grid compared across, such as one column per
                        machine.

The rule is by SHAPE, not by route: content that is READ runs narrow, content
that is SCANNED ACROSS runs wide. One width for every route keeps the frame
still between screens, but 768px on a grid whose whole job is being scanned
across makes it unusable. What stops the drift is that the choice is made once
here, out of two named values, rather than as a `max-w` typed at each call
site.

`PageShell` owns NO vertical rhythm - it is a block container and its children
are spaced by the screen with `space-y-6` (`space-y-8` on a screen that composes
other screens). See 4.1. It is emitted exactly once per ROUTE and never by a
screen composed inside another one: a shell in both places nests the padding
inside itself for a visibly narrower, double-padded body.

`PageHeader` emits the one `<h1 className="text-title">` for the screen.
Nothing else on a screen may be an `h1`. Its `back` link carries a chevron,
because a bare underlined `#42` is the drawing every link to a session uses to
go DEEPER.

```tsx
<PageShell>
  <PageHeader
    title="Session"
    back={{ to: '/', label: 'Sessions' }}
    meta={<span className="machine text-meta text-muted-foreground">{machine}</span>}
  />
  …
</PageShell>
```

#### `Section` and `SectionLabel` (`Section.tsx`)

```tsx
export function Section({ title, as = 'h2', tone, boxed = true, action, children }: {
  title: string
  as?: 'h2' | 'h3'
  tone?: Tone               // draws the status rail on the surface
  boxed?: boolean           // false = eyebrow over loose content, no surface
  action?: React.ReactNode  // right-aligned control on the eyebrow line
  children: React.ReactNode
}): JSX.Element

export function SectionLabel({ children, as = 'h2' }: {
  children: React.ReactNode
  as?: 'h2' | 'h3' | 'legend' | 'span'
}): JSX.Element
```

`SectionLabel` is `text-eyebrow font-medium uppercase tracking-wide
text-muted-foreground` - the eyebrow carries meaning, so it is not
`--subtle-foreground`. `Section` renders `SectionLabel` + `<PanelCard
tone={tone}>` when `boxed`; `boxed={false}` is an eyebrow over a list of cards,
where a container around them would nest two identical drawings at the same
rung of the ladder.

**`Section` owns no margin, and neither does `PanelCard`.** Section-to-section
spacing is `space-y-6` on the parent, always. A component carrying its own
`mb-6` doubles up wherever a parent already spaces its children.

```tsx
<Section title="Terminal">…</Section>
<Section title="History" action={<Button variant="link" size="sm">Show all</Button>}>…</Section>
<Section title="Needs your answer" tone="blocked">…</Section>
```

#### `Disclosure` (`Disclosure.tsx`)

A `Section` that can be folded shut. A screen that RANKS its blocks needs a way
to say "second" that is not "further down the page".

```tsx
export function Disclosure({ title, as = 'h2', summary, tone, boxed = true,
                             defaultOpen = false, action, children }: {
  title: string
  as?: 'h2' | 'h3'
  summary?: React.ReactNode   // "History (24)" - what is inside, said outside
  tone?: Tone
  boxed?: boolean
  defaultOpen?: boolean       // latches open on a rising edge, see the file
  action?: React.ReactNode    // a control on the heading line, OUTSIDE the trigger
  children: React.ReactNode
}): JSX.Element
```

It is the SAME DRAWING as `Section`, one step folded - same `<section>`, same
`space-y-2`, same eyebrow, same `PanelCard` under it - so a page that mixes the
two does not read as two design languages. The heading wraps a real `<button>`
with `aria-expanded` and `aria-controls`, and the button fills the heading row,
because a chevron alone is a 16px target on a phone. `action` sits outside that
trigger: a button inside a button is not a thing the DOM has.

- **The panel stays MOUNTED when closed**, hidden by the `hidden` attribute -
  out of the accessibility tree and the tab order, still in the DOM. That is
  why `ui/collapsible` is not used: it unmounts, and a folded section whose
  children poll would stop fetching the moment it folded, a behaviour change
  dressed as a hierarchy change. The known cost is that the browser's own find
  does not reach a closed panel.
- **A `summary` is drawn OPEN as well as closed.** It is a fact about the
  section either way, and hiding it on open would shift the title sideways.
- **Collapsing is a LAYOUT decision and never a data one** - folded content is
  still fetched and still rendered.

Motion is the chevron and nothing else; there is no height animation.

#### `PanelCard` and `Well` (`Surface.tsx`)

```tsx
export function PanelCard({ tone, as = 'div', className, children, ...rest }: {
  tone?: Tone
  as?: 'div' | 'li' | 'section' | 'form'
  className?: string
  children: React.ReactNode
} & React.HTMLAttributes<HTMLElement>): JSX.Element

export function Well({ tone, className, children }: {
  tone?: Tone
  className?: string
  children: React.ReactNode
}): JSX.Element
```

- `PanelCard`: `rounded-lg border border-border bg-surface p-3` plus
  `toneRail[tone]`, and **no tint, ever**.
- `Well`: `rounded-md border border-border p-2` plus `toneRail[tone]`, with
  `bg-well` when there is NO tone and `toneTint[tone]` INSTEAD of `bg-well`
  when there is one. A well never contains another well.

Two rules in one sentence: **a card carries state on its edge, a well carries
it on its fill.** A list where every card carries a tone would otherwise be a
page of filled colour blocks with a hairline beside each one, and a 3px edge
next to a filled panel of the same hue is not a signature. The `bg-well` / tint
swap is measured, not a style choice: a tint over the well fill drops tone text
to 3.7-4.1:1 in light; the same tint on the card's `--surface` measures
5.4-5.7:1.

#### `EmptyState` (`EmptyState.tsx`)

```tsx
export function EmptyState({ children }: { children: React.ReactNode }): JSX.Element
```

`rounded-md border border-border bg-well px-3 py-6 text-center text-meta
text-muted-foreground`. No dash, no `action`, and it never takes a tone: an
empty result must never look like a failure - "nothing waiting on you" is the
panel's most dangerous screen if a refusal can produce the same drawing. The
border is measured, not decoration: `bg-well` over `--ground` is a 1.13:1 step
in light, so without the border the block is not there in light.

```tsx
<EmptyState>Nothing waiting on you.</EmptyState>
```

#### `Field` (`Field.tsx`)

```tsx
export function Field({ label, hint, help, htmlFor, children }: {
  label: string
  hint?: string                 // one short line under the control
  help?: React.ReactNode        // popover content beside the label, for rules
  htmlFor?: string
  children: React.ReactNode
}): JSX.Element
```

The label is `text-body text-muted-foreground`, the hint `text-meta
text-muted-foreground` under the control - NOT `text-subtle`, because a hint is
a fact (2.1). `help` renders a small `?` trigger beside the label that opens
`ui/popover`: that is where a rule goes (which roots a session's folder must
sit under), as opposed to a consequence, which is the hint. The trigger is a
SIBLING of the label: a button inside a label is also a click on the labelled
control. A label's text is what `getByLabelText` reads, so it is a contract,
not copy.

#### `Loading` (`Loading.tsx`)

```tsx
export function Loading({ what = 'Loading', level = 'page' }: {
  what?: string
  level?: 'page' | 'block'
}): JSX.Element
```

`role="status"` + `aria-live="polite"` and the word, alone. `page` is
`text-body text-muted-foreground p-4`; `block` is `text-meta
text-muted-foreground`. No spinner and no skeleton (3.1).

#### The status rail

There is no `<Rail>` element. A rail is always an edge of something that already
exists, so it is the `tone` prop on `PanelCard`, `Section` and `Disclosure`,
implemented by `toneRail`.

A rail goes on a card or row whose subject IS a state - a session in a list, a
block that needs an answer, a refusal - and nowhere else. A rail on every block
is a rail on nothing. A container is not a state and has no rail, and neither
does anything whose state is a switch: an `EnabledMark` row that is on has not
passed anything and one that is off has not failed.

**A rail is never the only carrier of something the words do not say.** If a
session's rail is `blocked` because it needs input, a `blocked` `StateChip`
reading `needs input` sits beside it. Both, not either.

#### `StateChip` (`StateChip.tsx`)

```tsx
export function StateChip({ label, tone, glyph }: {
  label: string
  tone: Tone
  glyph?: string              // rendered aria-hidden; the label carries meaning
}): JSX.Element
```

One concept, one drawing: a short state word in its status colour, outlined
rather than filled. The label is a VALUE the machine reported - a session
state, a machine's `online` / `offline`, a command's `failed` - and never a
sentence the panel wrote. A clause goes in a plain toned span beside the chip
(`<span className={toneText.warn}>no heartbeat for 3 min</span>`), so the
panel's commentary and core's value stay distinguishable, and only one of the
two is a string the reader can search a log for.

#### `Notice` (`Notice.tsx`)

```tsx
export function Notice({ tone = 'bad', children }: {
  tone?: 'bad' | 'warn' | 'idle'
  children: React.ReactNode
}): JSX.Element
```

core's own refusal, read back to the owner. `bad` and `warn` render
`role="alert"`; `idle` (a confirmation such as "stop asked for") renders
`role="status" aria-live="polite"`. The drawing is `Well tone={tone}` +
`text-body whitespace-pre-wrap break-words`: core writes multi-line refusals and
they are rendered verbatim, never paraphrased. A state that is `running` is not
a Notice - `Notice`'s tones cannot express it; it is an inline line in
`toneText.running`.

#### `EnabledMark` (`EnabledMark.tsx`)

```tsx
export function EnabledMark({ enabled, name }: {
  enabled: boolean
  name: string
}): JSX.Element
```

Whether a named switch is on: `<span aria-hidden="true">{enabled ? '🟢' : '⚪'}</span>`
+ `<span className="sr-only">{enabled ? 'on' : 'off'}</span>` +
`<span className="machine">{name}</span>`. The word is `on` / `off` because the
control that changes it reads Turn on / Turn off - a second vocabulary for one
state reads as a second state. No rail and no tone (see the status rail).

#### `Toggle` (`Toggle.tsx`)

```tsx
export function Toggle({ pressed, onToggle, children, size = 'default' }: {
  pressed: boolean
  onToggle: () => void
  children: React.ReactNode
  size?: 'default' | 'sm'
}): JSX.Element
```

`<Button variant="outline" aria-pressed={pressed}>`, pressed drawn with
`aria-pressed:` variants filling `primary` with a `border-primary`. It must be
`aria-pressed:` and not `data-[pressed]:`: Tailwind compiles the latter to a
`[data-pressed]` selector that this component never sets, so the pressed state
would draw identically to the unpressed one. The fill is `primary` and not
`well`, because ground -> well is at the just-noticeable difference. The
accessible name keeps its identifying words in both states: a caller APPENDS a
tick rather than substituting one.

#### `theme.ts` + `ThemeToggle` (`src/lib/theme.ts`, `ThemeToggle.tsx`)

Decision 8 is the owner's requirement: three states, defaulting to system,
persisted, applied before first paint, with the control on Settings. A
media-query-only palette cannot express "I want light right now on a dark-set
phone", which is the case the control exists for.

```ts
export type ThemeChoice = 'light' | 'dark' | 'system'
export function readTheme(): ThemeChoice
export function applyTheme(choice: ThemeChoice): void   // sets .dark, color-scheme, theme-color
```

`applyTheme` writes the `wm-theme` key, toggles `.dark` on the root and sets
the `theme-color` meta to `#ffffff` or `#0a0a0b`. The inline script in
`index.html` applies the same choice before first paint, with the same key, the
same query and the same two values. `ThemeToggle` is a three-pill `Toggle`
group (Light / Dark / System) that keeps exactly one pressed, and lives in a
`Section title="Panel"` at the bottom of Settings.

### 3.3 The atoms

#### `StatusChip.tsx`

```tsx
export function StatusChip({ status }: { status: string }): JSX.Element
// <StateChip label={status} tone={statusTone(status)} glyph={GLYPH[status] ?? '❔'} />
```

A status word with its glyph and its colour. In one grey, with the whole signal
offloaded onto an emoji, `failed` and `done` are typographically identical - and
an emoji is the one part of a page a reader can be blind to.

#### `Age.tsx`

```tsx
export function Age({ iso, warnAfterMin }: {
  iso: string | null
  warnAfterMin?: number
}): JSX.Element
```

Time since a value last changed - a session's last activity, a machine's last
heartbeat.

- null renders `<span className="text-subtle">-</span>` (a redundant
  placeholder, which is exactly what `--subtle-foreground` is for).
- past the threshold: `toneText.warn`; otherwise `text-muted-foreground`.
- a `<time dateTime={iso}>`, so the exact instant is in the DOM.
- **No `title` attribute.** A title is unreachable on touch, and the stated
  reader is on a phone. Where correlating with a log line matters, the screen
  renders the absolute `HH:mm` in `text-subtle` after the duration, visibly.
  **No `title` attribute carries a fact anywhere in the panel.**
- `machine`, so durations line up in a column.

The "Xh Ym" shape is deliberate - not `Intl.RelativeTimeFormat`, which says
"2 hours ago" where the reader is counting minutes against a threshold. It
lives in `src/lib/age.ts` as `durationLabel`.

#### `CopyLine.tsx`

```tsx
export function CopyLine({ value, label }: {
  value: string | null
  label?: string
}): JSX.Element
```

- `aria-label={label ? \`copy ${label}\` : 'copy'}`: a column of a dozen
  "copy, button" names none of them.
- the clipboard promise is awaited: on success the button says `Copied` for
  1.5s; on rejection a `role="alert"` line in `toneText.warn` says the browser
  refused. A refused write that looks like a success is how the previous value
  ends up pasted into a shell.
- a value with a line break is not copyable, and says so in `toneText.warn`.

#### `Banner.tsx`

Fail visibly rather than serve stale data quietly: `unreachable` and
`misconfigured` are `bad`, `stale` is `warn`, each unmistakable for an empty
list. It owns no outer margin (4.1).

---

## 4. Layout and spacing

### 4.1 The scale

4px, and every gap is one of these. Nothing arbitrary, no `gap-5`, no `p-2.5`.

| step | class | used for |
|---|---|---|
| 4px | `gap-1` `p-1` | glyph to word, chip internals |
| 8px | `gap-2` `p-2` | inside a well; row to row in a list |
| 12px | `gap-3` `p-3` | inside a card; button to button |
| 16px | `gap-4` `p-4` | card to card; page padding |
| 24px | `gap-6` `space-y-6` | section to section |
| 32px | `gap-8` `space-y-8` | composed screen to composed screen |

The last step is why a screen that composes two others reads as two: the gap
between the composed screens is 32px, the gap between sections inside one of
them 24px.

**`gap-*` needs a flex or grid parent. Most lists are block containers, and
`PageShell` is one - so on a block parent the class is `space-y-*`, and `gap-8`
there silently produces 0px.** Both spellings are in the table for that reason.

No component owns an outer margin - not `Section`, `PanelCard`, `PageShell` or
`Banner`. The gap belongs to the screen's `space-y-*`.

### 4.2 The page shell

```
<nav>                         flex flex-wrap, full width, one rule under it
<main id="main">
  <PageShell>                 mx-auto w-full px-4 py-4, max-w-3xl or max-w-6xl
    <div className="space-y-6">   space-y-8 on a screen that composes others
      <PageHeader>            h1 text-title, then meta, then nav links
      <Section>…</Section>
```

Two widths, chosen by shape and not by route (3.2): 3xl for what is read, 6xl
for what is scanned across. On a route change `<main>` takes focus, so a
keyboard reader lands at the top of the new content.

### 4.3 What a card is, and what goes in a well

A **card** (`PanelCard`) is an object on the page: `bg-surface`,
`border border-border`, `rounded-lg`, `p-3`. A session in a list, a machine, a
block that needs an answer, a section's contents.

A **well** (`Well`) is a block inset INSIDE a card: `bg-well`,
`border border-border`, `rounded-md`, `p-2` - and when it carries a tone, the
tint replaces `bg-well` so the tone text is measured against the card it sits
on. "Inside a card" is a hard requirement, not a description: it is what holds a
toned well above 4.5:1. Use it for exactly these:

1. agent-authored prose (a session's report, a question it asked)
2. a nested form that appears inside a row
3. a refusal or confirmation message (`Notice`)

A well never contains a well. If you want a third level, you want a second card.

### 4.4 Heading levels

One `h1` per screen, emitted by `PageHeader`. A screen composed inside another
keeps its `h2` title and its inner sections drop to `h3`, so the outline does
not read as a row of sibling sections.

`PageHeader`'s `titleHidden` renders the `h1` `sr-only` for a screen whose name
the nav already prints 40px above with `aria-current="page"`: a visible one
would say it twice, but the screen still cannot start its outline at h2.

### 4.5 375px

- The page body never scrolls sideways. `break-words` on every prose block and
  every free-text table cell; `overflow-x-auto` on every table wrapper; a code
  block or raw JSON scrolls inside its own box.
- The nav wraps: `flex flex-wrap gap-x-4 gap-y-1`.
- An action row wraps to two rows of `size="default"` buttons rather than
  shrinking. 36px is the floor for anything a thumb presses; a smaller button
  is for a control inside a table row, and only there.
- Inputs stay `text-base` below `md` - `ui/input.tsx` already does this:
  anything under 16px makes iOS Safari zoom the page on focus.
- A multi-column grid becomes one card per row below `md`, with its column
  labels repeated inline as `SectionLabel`s - a header row that is
  `hidden md:block` leaves a phone with unlabelled blocks.

### 4.6 The key/value grid - a pattern, not a component

```tsx
<dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2 text-body">
  <dt className="text-muted-foreground">cwd</dt>
  <dd className="min-w-0 break-words">…</dd>
</dl>
```

Each screen writes it once. A label column sized to its content, not to half
the frame, keeps a value next to its label. Two users do not pay for a file, an
import, a doc comment and a test to save one grid class string.

---

## 5. Copy

1. **Sentence case for every label the app owns.** Buttons, headings, column
   heads, placeholders: `Turn off`, not `turn off`.
2. **A control says what pressing it does**, in the words of the outcome, not
   the mechanism it touches: `Stop session`, not `Send stop command`.
3. **One helper line per control, at most**, and only where the effect is
   genuinely surprising. Everything that is a rule rather than a consequence
   goes in a `Field help` popover.
4. **No shouted words.** Capitals are a source-comment habit. The comments keep
   them; the screen does not.
5. **Machine values are `<span className="machine">`, never backticks.** JSX
   renders a literal backtick.
6. **One noun per thing.** a session, a machine (or "the Mac"), core, the
   panel, Telegram - one word each, everywhere.
7. **An empty state names its own emptiness, and points at the fix only when
   the fix is not already on screen.** "No sessions yet" under a visible New
   session button needs nothing more.
8. **Never paraphrase core.** Every refusal is read back verbatim; only the
   fallback for "no answer at all" is ours.

---

## 6. Components that carry behaviour

### `Confirm.tsx`

The one confirmation shape in the panel. `typed` makes it the stronger kind -
the confirm button stays disabled until the owner types that exact string - and
it is not a second pattern, because two confirmation dialogs in one panel is how
a reader stops reading either. A typed confirmation catches a misclick; it is
not a security control. `destructive` is the OTHER question ("this cannot be
taken back") and each call site states it. The typed field is a `<form>` whose
confirm button is `type="submit"`, so Enter works, and a digits-only challenge
raises the numeric keyboard. Cancel is `ghost`.

### `Terminal.tsx` and `TerminalKeys.tsx`

One tmux pane, live, over the Session screen's one socket
(`lib/sessionSocket.ts`), which the screen opens on mount and closes on unmount.
The socket reconnects with backoff, and never silently: from the first drop
until a retry opens, the Terminal shows `disconnected`, because a dead channel
must never look like a quiet session. A reconnect holds no writer claim until
the owner claims again.

- The header is a `Section` eyebrow with a right-aligned status cluster:
  `you have the keyboard` in `toneText.good`, `another viewer took the
  keyboard` in `toneText.warn`, read-only in `text-muted-foreground`;
  `connecting` is `<Loading level="block">` and `disconnected` is
  `<Notice tone="bad">`. A blank black rectangle looks the same whether the
  session is quiet or the socket is gone, so that difference stays on screen.
- `Claim keyboard` / `Release keyboard` read as a pair. Keys and resizes are
  claim-gated: the pane is SHARED, and a resize reflows every viewer's screen.
- The box is `h-64 rounded-md border border-border bg-black p-1` - black,
  because a terminal is black, but a rung of the ladder rather than the only
  filled block on the screen.
- The container div is never conditionally unmounted and never wrapped in a
  collapsing primitive: xterm attaches to it on mount.
- `TerminalKeys` is a row of `Button size="sm" variant="outline"` with an
  `aria-label` each, through the same claim check as typed keys.

### `ControlStrip.tsx` and `AnswerButtons.tsx`

The controls under every tab of a platform or local session, on the same socket
and the same writer claim as the Terminal.

- The message box sends the text and Enter as ONE acked frame with
  `guard: "prompt"`: the agent refuses it while a dialog is open, because Enter
  would confirm the dialog's highlighted default. The box is off, with its
  reason under it, while core says the session waits on a dialog or a menu
  (`permission`, `question`, `elicitation`, `notify`, `startup`, `quota` - the
  kinds a Telegram reply is refused for); the quick keys stay, since they answer
  the startup and usage-limit menus. An agent refusal is shown as a note and the
  text stays in the box.
- core's "Answer in the panel" is shown as "Answer in the terminal": inside the
  panel, the panel points nowhere.
- An answer press takes the writer claim first when it is free, so a press that
  cannot type never consumes the question. While another tab holds the claim
  "Another tab is typing" shows under the buttons, and they stay on: the relay
  never says when the other tab lets go, so the flag can be stale, and a press
  whose claim is refused consumes nothing. A press whose keys did not
  arrive reopens the question ("press again"); when core could not reopen it,
  the note says the question is gone and points to the terminal.

### `ChatView.tsx`

The session's conversation, read from its transcript (spec 11.2), over the
Session screen's one socket. The Session screen shows a Chat tab for every
session and a Terminal tab only while a platform or local session is live; on a
phone (`max-width: 767px`) Chat opens first, and the last tab chosen is kept in
`wm.session.tab`. An external session gets Chat only, the read-only note and no
`ControlStrip`.

- `lib/chatStream.ts` takes each transcript line once, by file and byte
  offset, and asks the relay to attach again (`chat-resume` with what it has)
  when a line went missing - at most once per 2 s while the gap lasts.
- The list is virtualized (`useVirtualizer` with `measureElement`: rows are
  measured as drawn) and scrolls in its own `h-[70dvh]` box; it follows the end
  while the reader is at the end and stays put once they scroll up.
- The header is the item count, or `Mac offline` in `toneText.warn`, and a
  `Debug` `Toggle` (kept in `wm.chat.debug`) that shows the entries hidden by
  default: Claude Code's attachments, `isMeta` entries and the bookkeeping
  types such as `queue-operation`.
- `disconnected` is the same `<Notice tone="bad">` as the Terminal's. A resume
  the relay refused shows `<Notice tone="bad">` asking for a reload, because
  nothing is attached until then.
- A slash command's prompt (a message of nothing but Claude Code's tag
  envelope) and its output are one divider each, as the TUI draws them; a
  prompt that only quotes such a tag stays a prompt.

### `HistoryTab.tsx`

The machine card's History tab: the Mac's recent conversations (title, folder,
last activity), asked for once when the tab opens and never polled, since each
ask makes the Mac read its newest transcripts. A 503 reads `Machine offline`, a
504 `Machine did not answer - try again`, each a `Notice tone="warn"` with
Try again. Continue opens New session with the machine and folder fixed and the
conversation to resume.

---

## 7. What not to change

### 7.1 Frozen

- **The doc comments.** They are load-bearing and deliberate. Keep every
  comment whose subject survives a change; where a change makes a claim false,
  UPDATE the claim - do not delete the comment and do not leave it lying.
- **Everything is rendered as TEXT**: no `dangerouslySetInnerHTML` anywhere.
- **`aria-pressed` on every toggle** - the tests read it, and colour alone must
  not carry state.
- **Accessible names and label text that tests read.** Change the label and the
  test in the same commit, or neither.
- **The SPA enumeration.** Every route in `App.tsx` has its own entry in
  `wm_panel/main.py`; `panel/tests/test_main.py` compares the two.

### 7.2 The traps

1. **Disabled submits stay disabled.** A disabled button needs a reason a
   screen reader reaches: answer it with an always-rendered `aria-describedby`
   line, not by enabling the button.
2. **A closed `ui/collapsible` removes its children from the DOM**, so a test
   that fills a form without opening anything breaks. `Disclosure` keeps them.
3. **Radix `Select` does not answer `fireEvent.change`.** A test that changes a
   select by label needs a native `<select>` given the primitive's class string.
4. **`Terminal`'s container div must stay mounted** - xterm attaches to the ref
   on mount and `Terminal.test.tsx` drives real frames through it.
5. **Opacity modifiers**: a tint rendering SOLID means a colour lost its
   `<alpha-value>`; a tint rendering as NOTHING means the opacity is not a
   multiple of five (2.3).
6. **`empty.tsx` draws no border** - `border-dashed` with no border width.
7. **`text-lg` is not on the scale**, and nor is anything under 12px.
8. **`getAllByRole('link')` counts every link in the document**, including ones
   a route component renders, so a screen that hoists its header above its
   loading early-return changes a link count a test may read. A loading branch
   returns `<Loading />` alone.
