# Panel design system

Working spec. Thirteen agents build from this without talking to each other, so
where it says a value, that value is the answer.

Verified against the source on 2026-08-31. Every finding quoted from the five
audits was re-checked in the file; the ones that did not survive are listed in
section 7.4. Revision 2 answers three critics: every colour value below was
recomputed for WCAG contrast against all three elevation planes and for
dichromatic separation, every class string was compiled through the installed
Tailwind 3.4.19 before it was written down, and eight components that had fewer
than three call sites were cut. What each critic asked for and what was refused
is at the end of 7.4.

---

## 1. The direction

This is an INSTRUMENT PANEL for sessions that run on a set of machines. Its
world is session ids, machine names, state words, paths and a terminal. Its audience is one person checking
between other work, usually on a phone. The page has one job: **is anything
waiting on me, and is anything wrong.**

Eight decisions follow from that, and they are settled:

1. **Elevation is the structure.** Three named steps - `ground` (the page),
   `surface` (a card on the page), `well` (a block inset inside a card). Today
   `--card` equals `--background` in dark, so a card is invisible and the only
   filled boxes in the app are error tints - which means "this box has a
   background" currently reads as "something is wrong". The ladder fixes both.
2. **One status scale, six roles**: `idle`, `running`, `blocked`, `good`,
   `bad`, `warn`. Defined once as theme variables. Five files currently each
   pick their own rose/amber/sky/violet and two of them already disagree.
   After this, no app file names a raw Tailwind palette colour again.
3. **Typography is the personality and it is not a webfont.** The panel is
   served from the owner's own container with no CDN. Human sentences are the
   system UI stack; every machine value - id, cron, stage, sha, path, kind,
   count - is mono with `tabular-nums`. That split is the whole type treatment.
   One `h1` per screen. Scale is 12 / 13 / 14 / 16 / 20.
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
6. **The emoji glyphs stay.** StatusChip's eight glyphs are copied from the
   bot's `telegram.py` on purpose, so chat and panel say the same thing about
   the same task. Keep the glyph, give it a chip shell with a semantic colour,
   mark it `aria-hidden` and let the word beside it carry the meaning.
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
`--surface`, `--well` - not the best one. Measuring a token against `--surface`
alone was the single mistake in revision 1: `--well` is a first-class text
background (agent prose, nested forms, every `Notice`, every measurement group)
and nothing had ever been measured on it.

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
   above 4.5:1 and keeping warn recognisably amber - I searched. So **no
   `bad` / `warn` distinction may rest on colour alone, anywhere.** Every one
   of them carries its own glyph and its own word: `StateChip` has a `glyph`
   prop and puts the label in a plain span, and the gate checklist's
   `✓ / ✗ / ·` rows each get an `sr-only` word (6.4.6). If you are drawing a
   `bad` or a `warn` and there is no word beside it, the drawing is wrong.

### 2.2 `src/index.css` - paste this in place of the current `@layer base` block

```css
@tailwind base;
@tailwind components;
@tailwind utilities;

/* The theme is applied to <html> before first paint by the inline script in
   index.html, so there is no flash. `color-scheme` moved off :root and onto the
   two states: it used to be pinned to dark, which is what made the light
   palette below unreachable. */
:root { color-scheme: light; }
:root.dark { color-scheme: dark; }

body { @apply bg-ground text-foreground antialiased; }

/* shadcn's variables as HSL triplets, because tailwind.config.js wraps each one
   in hsl(). The generator emitted oklch() literals, which hsl() cannot parse -
   every primitive would have rendered colourless.

   THE THREE-STEP LADDER is the addition. `--card` used to equal `--background`
   in dark, so a card was a 1px hairline on its own colour and nesting depth was
   unreadable. ground / surface / well are the real names; the shadcn variables
   are aliases onto them so the primitives inherit the ladder for free.

   The ladder does not point the same way in both themes, and that is deliberate
   rather than an oversight. In DARK it climbs: ground L* 2.6 -> surface 8.4 ->
   well 13.3, each step about 1.12:1. In LIGHT the card is the brightest plane
   and the well is DARKER than the page: 93.2 -> 100.0 -> 88.5. That is what a
   light interface actually looks like, and the alternative - a well brighter
   than a white card - does not exist. What is held equal across the themes is
   that all three planes are separable, including the two that can touch:
   ground -> well is 1.131:1 in light and 1.252:1 in dark. Revision 1 had light
   ground -> well at 1.049:1, which is below the just-noticeable difference, so
   a well sitting on the page vanished in light and was obvious in dark. */
@layer base {
  :root {
    /* elevation */
    --ground: 240 12% 93%;
    --surface: 0 0% 100%;
    --well: 240 9% 88%;
    --border: 240 6% 84%;
    --border-strong: 240 6% 72%;

    /* text */
    --foreground: 240 10% 12%;
    --muted-foreground: 240 5% 38%;
    --subtle-foreground: 240 5% 46%;

    /* The six status roles - see 2.4 for what each one means. Every one of
       these is dark enough to clear 4.5:1 as text on its OWN /15 tint over
       `--ground`, which is the thinnest combination the panel ships; the
       lighter values revision 1 used cleared it only on `--surface`. */
    --st-idle: 240 5% 38%;
    --st-running: 205 85% 31%;
    --st-blocked: 265 62% 48%;
    --st-good: 150 78% 22%;
    --st-bad: 358 70% 40%;
    --st-warn: 35 90% 27%;

    /* shadcn aliases onto the ladder */
    --background: var(--ground);
    --card: var(--surface);
    --card-foreground: var(--foreground);
    --popover: var(--surface);
    --popover-foreground: var(--foreground);
    --primary: 240 10% 12%;
    --primary-foreground: 0 0% 100%;
    --secondary: var(--well);
    --secondary-foreground: var(--foreground);
    --muted: var(--well);
    --accent: var(--well);
    --accent-foreground: var(--foreground);
    --destructive: var(--st-bad);
    --destructive-foreground: 0 0% 100%;
    --input: var(--border-strong);
    --ring: var(--st-running);
    --radius: 0.5rem;
  }

  .dark {
    --ground: 240 10% 4%;
    --surface: 240 6% 10%;
    --well: 240 5% 14%;
    --border: 240 5% 20%;
    --border-strong: 240 5% 28%;

    --foreground: 0 0% 98%;
    --muted-foreground: 240 5% 65%;
    --subtle-foreground: 240 4% 52%;

    /* running and blocked are split by LIGHTNESS, not only by hue. At 62% and
       72% they were 1.3 dE2000 apart under deuteranopia - the same colour - and
       the Board's rail is the only thing that says "this one is waiting on
       YOU". At 56% and 84% they are 15.5 dE apart under deuteranopia and 9.6
       under protanopia. good moves 52% -> 58% for the same reason against bad. */
    --st-idle: 240 5% 65%;
    --st-running: 205 85% 56%;
    --st-blocked: 265 82% 84%;
    --st-good: 150 62% 58%;
    --st-bad: 358 78% 68%;
    --st-warn: 40 92% 60%;

    --primary: 0 0% 98%;
    --primary-foreground: 240 6% 10%;
    --destructive: var(--st-bad);
    --destructive-foreground: 240 10% 4%;
    --ring: var(--st-running);
  }
}

@layer base {
  * { @apply border-border; }
  /* The panel is a tool. Colour and opacity, nothing else, and only this fast. */
  * { transition-duration: 120ms; }
}

@layer components {
  /* THE TYPE SPLIT, as one class. Every machine value in this panel - task id,
     cron, stage, sha, path, kind, count, byte figure, duration - gets this and
     nothing else does. tabular-nums is half the point: a column of counts that
     jitters row to row is a column nobody scans. */
  .machine { @apply font-mono tabular-nums; }
}

@media (prefers-reduced-motion: reduce) {
  /* Covers the tailwindcss-animate utilities globally rather than editing each
     primitive: ui/dialog.tsx fades, zooms and slides, and its dialogs are the
     confirmation step for the destructive actions, so they open often. */
  *, *::before, *::after {
    animation-duration: 0.01ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0.01ms !important;
    scroll-behavior: auto !important;
  }
}
```

### 2.3 `tailwind.config.js` - the additions

```js
/** @type {import('tailwindcss').Config} */
export default {
  darkMode: ['class'],
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      borderRadius: {
        lg: 'var(--radius)',
        md: 'calc(var(--radius) - 2px)',
        sm: 'calc(var(--radius) - 4px)',
      },
      fontFamily: {
        // Named explicitly rather than left to Tailwind's default, because the
        // panel is served with no CDN and the whole type decision is "system UI
        // for sentences, mono for machine values". Leaving it implicit invites
        // somebody to add a webfont.
        sans: ['ui-sans-serif', 'system-ui', '-apple-system', 'BlinkMacSystemFont',
               'Segoe UI', 'Roboto', 'Helvetica Neue', 'Arial', 'sans-serif'],
        mono: ['ui-monospace', 'SFMono-Regular', 'SF Mono', 'Menlo', 'Consolas',
               'Liberation Mono', 'monospace'],
      },
      fontSize: {
        // The whole scale. Five sizes, each with its line height. text-lg and
        // text-2xl and up are deliberately not redefined - do not use them.
        eyebrow: ['0.75rem', { lineHeight: '1rem', letterSpacing: '0.06em' }], // 12
        meta: ['0.8125rem', { lineHeight: '1.125rem' }],                       // 13
        body: ['0.875rem', { lineHeight: '1.25rem' }],                         // 14
        lead: ['1rem', { lineHeight: '1.5rem' }],                              // 16
        title: ['1.25rem', { lineHeight: '1.75rem' }],                         // 20
      },
      colors: {
        // EVERY entry carries `/ <alpha-value>`. The current file does not, so
        // an opacity modifier on a theme colour (button.tsx's `hover:bg-primary/90`,
        // for one) has nothing to inject alpha into. The tints in 2.4 depend on
        // this working.
        //
        // Opacity modifiers are also limited to Tailwind's own scale, which is
        // 0-100 in steps of FIVE. `/12` compiles to nothing at all - no rule is
        // emitted and the tint silently vanishes. Every alpha in this document
        // is a multiple of 5 for that reason; I compiled them through the
        // installed 3.4.19 rather than trusting the number.
        ground: 'hsl(var(--ground) / <alpha-value>)',
        surface: 'hsl(var(--surface) / <alpha-value>)',
        well: 'hsl(var(--well) / <alpha-value>)',
        'border-strong': 'hsl(var(--border-strong) / <alpha-value>)',
        subtle: 'hsl(var(--subtle-foreground) / <alpha-value>)',
        st: {
          idle: 'hsl(var(--st-idle) / <alpha-value>)',
          running: 'hsl(var(--st-running) / <alpha-value>)',
          blocked: 'hsl(var(--st-blocked) / <alpha-value>)',
          good: 'hsl(var(--st-good) / <alpha-value>)',
          bad: 'hsl(var(--st-bad) / <alpha-value>)',
          warn: 'hsl(var(--st-warn) / <alpha-value>)',
        },
        background: 'hsl(var(--background) / <alpha-value>)',
        foreground: 'hsl(var(--foreground) / <alpha-value>)',
        border: 'hsl(var(--border) / <alpha-value>)',
        input: 'hsl(var(--input) / <alpha-value>)',
        ring: 'hsl(var(--ring) / <alpha-value>)',
        card: {
          DEFAULT: 'hsl(var(--card) / <alpha-value>)',
          foreground: 'hsl(var(--card-foreground) / <alpha-value>)',
        },
        popover: {
          DEFAULT: 'hsl(var(--popover) / <alpha-value>)',
          foreground: 'hsl(var(--popover-foreground) / <alpha-value>)',
        },
        primary: {
          DEFAULT: 'hsl(var(--primary) / <alpha-value>)',
          foreground: 'hsl(var(--primary-foreground) / <alpha-value>)',
        },
        secondary: {
          DEFAULT: 'hsl(var(--secondary) / <alpha-value>)',
          foreground: 'hsl(var(--secondary-foreground) / <alpha-value>)',
        },
        muted: {
          DEFAULT: 'hsl(var(--muted) / <alpha-value>)',
          foreground: 'hsl(var(--muted-foreground) / <alpha-value>)',
        },
        accent: {
          DEFAULT: 'hsl(var(--accent) / <alpha-value>)',
          foreground: 'hsl(var(--accent-foreground) / <alpha-value>)',
        },
        destructive: {
          DEFAULT: 'hsl(var(--destructive) / <alpha-value>)',
          foreground: 'hsl(var(--destructive-foreground) / <alpha-value>)',
        },
      },
    },
  },
  // container-queries is here for src/components/ui/field.tsx, which is written
  // against Tailwind v4 and uses `@container/field-group` with `@md/field-group:`
  // variants for its responsive orientation. This project is on v3, where those
  // classes compile to nothing without the plugin - so the responsive Field would
  // have silently stayed one column forever, which is the worst kind of broken.
  plugins: [require('tailwindcss-animate'), require('@tailwindcss/container-queries')],
}
```

### 2.4 What each status role means, and the whole mapping

A role is chosen by **what the reader must do**, never by the word's mood.

| role | means | rail / text | tint |
|---|---|---|---|
| `idle` | nothing is happening and nothing is wrong | `--st-idle` | none, and no rail either |
| `running` | the machine has it, or is coming for it | `--st-running` | `/15` |
| `blocked` | it is waiting on YOU | `--st-blocked` | `/15` |
| `good` | measured and it passed | `--st-good` | `/15` |
| `bad` | it failed, or you cannot go on until you look | `--st-bad` | `/15` |
| `warn` | degraded, unverified, or not everything was checked | `--st-warn` | `/15` |

One alpha for all five tints, and it is `/15`. `/12` is not on Tailwind's
opacity scale and compiles to nothing - see the comment in 2.3.

**There is no seventh hue.** Revision 1 carried `--accent-provenance` for
`ScoutBadge` and the Board's scouts-only toggle. The toggle became a `<Toggle>`
in 6.2 and stopped using it, which left the hue with exactly one consumer; it
also measured 5.3 dE2000 from `--st-blocked` under NORMAL vision, so a scout
badge beside a blocked chip read as a second blocked signal. `ScoutBadge` is
`<Badge tone="idle">` and the `scout:` prefix, in mono, is the whole signal - it
is the only chip on a task card that is not a status word, so nothing else can
be confused with it.

**The complete mapping. Nothing on any screen picks its own colour.**

| today | role | where |
|---|---|---|
| `queued` `prepared` `skipped` glyph rows | `idle` | StatusChip |
| `approved` `in_progress` | `running` | StatusChip |
| `paused_quota` | `warn` | StatusChip |
| `done` | `good` | StatusChip |
| `failed` | `bad` | StatusChip |
| `parked` (`text-zinc-500`) | `idle` | Board.tsx:48 - nothing is coming for it |
| `cloud` (`text-sky-400`) | `running` | Board.tsx:50, Task.tsx:158 |
| `waiting: <resource>` (`text-amber-400`) | `running` | Board.tsx:59 - a lock holder IS the machine working |
| `waiting on #N` (`text-amber-400`) | `running` | Board.tsx:66 |
| `merge failed` (`text-amber-400`) | `bad` | Board.tsx:51 |
| `gate refused` (`text-rose-400`) | `blocked` | Board.tsx:55 |
| obligation `open` | `running` | Run.tsx:21 - the check has not been taken and the machine still owes it. Same answer as dispatch `open`, which is why one `stateTone` serves both vocabularies |
| obligation `passed` | `good` | Run.tsx:22 |
| obligation `failed` | `bad` | Run.tsx:23 |
| obligation `unverified` | `warn` | Run.tsx:24 |
| obligation `superseded` | `idle` | Run.tsx:25 |
| obligation `overridden` | `blocked` | Run.tsx:26 AND Evidence.tsx:19 - the two disagreed; the owner's word made it pass, so it is neither good nor warn |
| dispatch `open` | `running` | Run.tsx:31 |
| dispatch `reported` | `good` | Run.tsx:32 |
| dispatch `superseded` | `idle` | Run.tsx:33 |
| `not in the manifest`, `not dispatched`, `stale - graded nothing`, `same tree as the previous attempt` | `warn` | Run.tsx:99,105,497,553 |
| gate item `ok===true` / `false` / `null` | `good` / `bad` / `idle` | Run.tsx:390-401 - and each row carries its own word, per 2.1 rule 2 |
| `never opened` | `bad` | Run.tsx:157 - it is a refusal, not a warning: the role was asked for and never ran |
| dispatch `lens` | `idle` | Run.tsx:118 - a lens is a label, not a state |
| dispatch id, `corrects <id>` | `idle` / `warn` | Run.tsx:125,129 - both are `text-eyebrow`, not `text-[11px]`; 12px is the floor |
| Evidence `unlinked` | `idle` | Evidence - an unlinked measurement is not a failure |
| severity `blocker` / `should-fix` / `nit` | `bad` / `warn` / `idle` | Findings.tsx:8-11 |
| `from a superseded attempt` | `idle` | Findings.tsx:56 |
| risk `SECURITY:` / `DB-APPLY:` / `CROSS-REPO:` | `bad` / `warn` / `running` | RiskBadge.tsx:7-9 |
| `scout:<name>` | `idle` | ScoutBadge.tsx:14 - provenance is not a state, and it does not get a colour |
| `Age` past `warnAfterMin` | `warn` | Age.tsx:12 |
| `Age` null | `idle` | Age.tsx:7 |
| CopyLine "not copyable" | `warn` | CopyLine.tsx:14 |
| every form refusal (17 sites) | `bad` | see Notice, 3.2 |
| "asked for" confirmations | `idle` | Health.tsx:212,280 |
| `ExpiresIn` overdue | `bad` | Health.tsx:35 |
| daemon `dispatching` | `good` | Health.tsx:103 |
| daemon `on hold` | `warn` | Health.tsx:107 |
| daemon `refusing` | `bad` | Health.tsx:107 |
| `terminal offline` | `bad` | Health.tsx:361 |
| Banner `unreachable` / `misconfigured` | `bad` | Banner.tsx:7-8 |
| Banner `stale` | `warn` | Banner.tsx:9 |
| Terminal `you have the keyboard` | `good` | Terminal.tsx:148 |
| Terminal `another viewer took it` | `warn` | Terminal.tsx:157 |
| Terminal `disconnected` | `bad` | Terminal.tsx:172 |
| `🟢 / ⚪` schedule enabled | `good` / `idle` | Schedules.tsx:46, Scouts.tsx:142, Automation.tsx:338 |

### 2.5 `src/lib/tone.ts` - the only place a colour class is written

```ts
export type Tone = 'idle' | 'running' | 'blocked' | 'good' | 'bad' | 'warn'

/** Text in a status colour. */
export const toneText: Record<Tone, string> = {
  idle: 'text-st-idle',
  running: 'text-st-running',
  blocked: 'text-st-blocked',
  good: 'text-st-good',
  bad: 'text-st-bad',
  warn: 'text-st-warn',
}

/** THE SIGNATURE. A 3px gutter down the left edge of anything carrying state.
 *  `idle` draws NOTHING - not a grey rail, not the plain border. Revision 1
 *  gave idle `border-l-2 border-l-border`, which put a 2px grey edge against
 *  1px on the other three sides of every calm card: an asymmetry with no
 *  meaning, and a page where nothing looks urgent because everything looks
 *  slightly wonky. A rail on every row is a rail on nothing. The coloured rail
 *  is the ONLY vertical accent in the panel, and at 3px it reads as an edge of
 *  the object rather than a stripe drawn near it. */
export const toneRail: Record<Tone, string> = {
  idle: 'border-l-0',
  running: 'border-l-[3px] border-l-st-running',
  blocked: 'border-l-[3px] border-l-st-blocked',
  good: 'border-l-[3px] border-l-st-good',
  bad: 'border-l-[3px] border-l-st-bad',
  warn: 'border-l-[3px] border-l-st-warn',
}

/** A tint, for a block whose whole subject is the state. Never on its own - a
 *  tint always has a rail, a chip or a word with it.
 *
 *  `/15`, not `/12`: Tailwind's opacity scale is 0-100 in steps of five and
 *  `bg-st-bad/12` emits no rule at all, so `blocked`, `bad` and `warn` - the
 *  three roles that mean "waiting on you", "it failed" and "degraded" - would
 *  have rendered with no tint while `running` and `good` at `/10` rendered
 *  with one. Exactly backwards, and silent.
 *
 *  A tint is composited over what is BEHIND it, so the caller must not put one
 *  on top of `bg-well`: tone text on a tint over the well fill measures
 *  3.7-4.1:1 in light. `Well` handles this by dropping `bg-well` when it is
 *  toned - see 3.2. */
export const toneTint: Record<Tone, string> = {
  idle: '',
  running: 'bg-st-running/15',
  blocked: 'bg-st-blocked/15',
  good: 'bg-st-good/15',
  bad: 'bg-st-bad/15',
  warn: 'bg-st-warn/15',
}

/** Outline chip: border in the tone, text in the tone.
 *
 *  `/70`, not `/50`. A chip outline is a non-text visual indicator and WCAG
 *  1.4.11 wants 3:1 against what surrounds it. At /50 the outlines measured
 *  2.0-2.4:1 in light - a border that looks like a printing error rather than
 *  a border. /70 is the first step where every tone clears 3:1 on both
 *  `--surface` and `--well`, in both themes. `idle` uses the full-strength
 *  `--st-idle` for the same reason: `border-border-strong` cannot reach 3:1 at
 *  any alpha without changing the token. */
export const toneChip: Record<Tone, string> = {
  idle: 'border-st-idle/70 text-st-idle',
  running: 'border-st-running/70 text-st-running',
  blocked: 'border-st-blocked/70 text-st-blocked',
  good: 'border-st-good/70 text-st-good',
  bad: 'border-st-bad/70 text-st-bad',
  warn: 'border-st-warn/70 text-st-warn',
}

/** The one shared vocabulary map. Run.tsx and Evidence.tsx both read obligation
 *  states and they used to disagree about `overridden` - amber on one screen,
 *  sky on the other, for the same obligation. One function, both screens. */
export function stateTone(state: string | null | undefined): Tone {
  switch (state) {
    case 'passed': case 'reported': return 'good'
    case 'failed': return 'bad'
    case 'unverified': return 'warn'
    case 'overridden': return 'blocked'
    case 'superseded': case 'open': return state === 'open' ? 'running' : 'idle'
    default: return 'idle'
  }
}

/** Task status -> tone. The eight of transitions.py plus the unknown. */
export function statusTone(status: string): Tone {
  switch (status) {
    case 'approved': case 'in_progress': return 'running'
    case 'paused_quota': return 'warn'
    case 'done': return 'good'
    case 'failed': return 'bad'
    default: return 'idle'
  }
}
```

Note `stateTone`: an obligation `open` is `running` (the check has not been
taken and the machine still owes it), a dispatch `open` is also `running` - and
the 2.4 table now says `running` for both, which is what makes one switch
correct for two vocabularies. A `superseded` anything is `idle`. Revision 1's
table said `idle` for an obligation `open` while the function said `running`,
so Run and Evidence would have painted the same chip grey and blue.

### 2.6 The mechanical conversion, so nobody chooses by taste

There are 319 raw palette classes across the app files (`text-zinc-500` x131,
`text-zinc-400` x70, `border-zinc-800` x38, `text-zinc-600` x22,
`text-zinc-300` x20, and the rest below). The per-screen briefs name perhaps
sixty of them by line. The other 259 are converted by this table and by nothing
else - thirteen agents each weighing `text-muted-foreground` against
`text-subtle` by feel is thirteen designs, and a `text-zinc-400` left behind is
unreadable on a white card.

| today | becomes |
|---|---|
| `text-zinc-100` `text-zinc-200` `text-zinc-300` | `text-foreground` |
| `text-zinc-400` `text-zinc-500` | `text-muted-foreground` |
| `text-zinc-600` | `text-subtle`, UNLESS it carries a fact - then `text-muted-foreground` (2.1) |
| `border-zinc-700` `border-zinc-800` `border-zinc-900` `border-zinc-300` | `border-border` |
| `border-zinc-500` `border-zinc-600` | `border-border-strong` |
| `bg-zinc-100` | `bg-primary` |
| `bg-zinc-950` | `bg-surface` |
| `text-zinc-900` | `text-primary-foreground` |
| any `text-rose-*` `text-amber-*` `text-sky-*` `text-violet-*` `text-emerald-*` | look it up in the 2.4 table; if it is not there, it is `toneText.idle` |

**The check: `grep -rn 'zinc-' src/routes/<your screen>.tsx` returns nothing
when you are done.** Same for `rose-`, `amber-`, `sky-`, `violet-`, `emerald-`
and `red-`.

---

## 3. Component inventory

### 3.1 The shadcn primitives - which of the 21 are used, and for what

| file | used | for |
|---|---|---|
| `button.tsx` | YES | every action. Add the `xs` size only - no new variant, see below |
| `input.tsx` | YES | every single-line field |
| `textarea.tsx` | YES | all 6 multiline fields (currently 0 importers) |
| `select.tsx` | YES | Schedules kind/repo (currently hand-copied classes) |
| `checkbox.tsx` | NO | superseded by `switch` for the two booleans |
| `switch.tsx` | YES | Schedules `enabled`, Scouts `enabled` - state toggles, not form checkboxes |
| `label.tsx` | YES | inside `Field` |
| `table.tsx` | YES | all 4 tables, via `EventTable` and directly |
| `dialog.tsx` | YES | Confirm, CreateTask, LedgerPeek |
| `alert.tsx` | YES | Banner. Add `warning` and `info` variants |
| `badge.tsx` | YES | inside `StateChip`, `RiskBadge`, `ScoutBadge`. Add a tone axis and change the default variant, see below |
| `card.tsx` | NO | `PanelCard` below replaces it - shadcn's `p-6` and `rounded-xl` are wrong for this density and its sub-parts are unused |
| `separator.tsx` | YES | the nav divider before `all workflows`; the rule inside `AttemptColumn` |
| `tooltip.tsx` | NO | a tooltip cannot be reached on touch or on a disabled control, which is every case the panel wanted one for. Render the sentence |
| `collapsible.tsx` | YES | Prose "show all N lines", Evidence file list. NOT the create forms - see 6.6 |
| `popover.tsx` | YES | the cron syntax help on the two cron labels; the task card's one info button (`ActionInfo`) |
| `skeleton.tsx` | NO | the panel's loading states are one line of text and honest; a shimmer would imply a shape that is not known yet |
| `spinner.tsx` | NO | for the same reason as `skeleton.tsx`, and because it would be the only continuous motion in the app, on a polling screen, decorating the least important moment. `Loading` renders the word |
| `empty.tsx` | NO | `EmptyState` below replaces it - shadcn's `Empty` sets `border-dashed` with no border width, so it draws no border at all, and its `md:p-12` is a landing page |
| `progress.tsx` | NO | nothing measures a percentage |
| `tabs.tsx` | NO | no screen has tabs |
| `dropdown-menu.tsx` | NO | nothing has a menu |
| `scroll-area.tsx` | NO | native overflow is correct on a phone |
| `item.tsx` | NO | v4-authored, and `PanelCard` plus the key/value grid in 4.6 cover its cases |
| `field.tsx` | NO | v4-authored and container-query driven; `Field` below is 20 lines and matches the forms that exist |
| `button-group.tsx` | NO | the action rows wrap, they do not group |
| `toggle.tsx` / `toggle-group.tsx` | NO | `Toggle` below is an `aria-pressed` button, which is what the tests read |

**`button.tsx` additions.** Add one SIZE. Add no variant; change nothing else.

```ts
// size
xs: 'h-7 rounded-md px-2 text-eyebrow',
```

Revision 1 added a `warning` variant - a tinted, coloured, filled button - for
exactly one call site, the task card's Hold. A filled coloured button is the
loudest control in the panel and decision 5 spends the boldness on the rail.
Pause queue is `outline` on both screens, and its queue-wide scope is said in
words - its `note` on Health, its line in the info popover on the task card.

The button axis, and it is the only one:

| variant | means | who |
|---|---|---|
| `default` | the primary next step | Start, Save, Create schedule, Create scout, Queue it, Queue a round, Confirm override/waive |
| `outline` | reversible secondary | Skip, Retry, Run in cloud, Run on Mac, Shell, Pause queue, Resume queue (both screens), Turn on/off, Edit, Claim keyboard, Release keyboard, Prune artifacts, Clean up worktree |
| `destructive` | irreversible, or destroys work | Accept, Stop |
| `ghost` | Cancel, and dismissal only | Cancel |
| `link` | a text-only control | copy, load more, show all N lines, clear filters, edit plan and risk, Show all |

**The variant column is the button's draw when it is not the primary
decision.** The task card's decisions row puts the one decision the status is
waiting on FIRST and draws it `default` whatever the table says: that is this
same table's own definition of `default`, "the primary next step", decided per
STATUS rather than written per button - so `Retry` draws filled on a failed
task. The one exception is a `destructive` action, which keeps its outline draw
when it is first too, because `destructive` means "do not press this by
accident" and being first is emphasis enough. `Task.test.tsx`'s "the decisions
row" block pins both.

`destructive` is drawn as an OUTLINE and not a fill, and `Action` is where that
happens: it swaps `ui/button`'s `bg-destructive` for
`border-destructive/70 text-destructive hover:bg-destructive/10`. Accept and Stop
are the buttons you must not press by ACCIDENT, not the ones you are being
steered towards, and a filled coloured button outshouts the status rail that
decision 5 spends the boldness on. `Task.tsx:687,706` is the only call site.
`Confirm`'s own button is untouched and stays FILLED - by then pressing it IS the
intent.

Sizes: `default` (h-9) for the task card's action row and every form submit;
`sm` (h-8) everywhere else; `xs` (h-7) only inside a table row or a list row.
The five `className="h-6 px-2 text-xs"` overrides go away.

**`badge.tsx` - the whole variants object, written out.** A second cva axis
does NOT unset the first, and the installed file has
`defaultVariants: { variant: 'default' }` where `default` is
`border-transparent bg-primary text-primary-foreground shadow`. So a
`<Badge tone="bad">` with the file as it stands renders a solid near-black
(light) or near-white (dark) pill with red text - every `StateChip`,
`RiskBadge` and `ScoutBadge` in the panel. Replace the whole `cva` call with
this, and nothing else in the file:

```ts
const badgeVariants = cva(
  // The base string. `text-xs` and `px-2.5` and `font-semibold` are gone:
  // `text-eyebrow` is the 12px of the scale, and a risk flag must not be the
  // heaviest thing on the Board while the task's own status beside it is
  // unstyled. Everything else here is kept verbatim from the installed file.
  'inline-flex items-center rounded-md border px-2 py-0.5 text-eyebrow font-medium transition-colors focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2',
  {
    variants: {
      tone: {
        idle: 'border-st-idle/70 text-st-idle',
        running: 'border-st-running/70 text-st-running',
        blocked: 'border-st-blocked/70 text-st-blocked',
        good: 'border-st-good/70 text-st-good',
        bad: 'border-st-bad/70 text-st-bad',
        warn: 'border-st-warn/70 text-st-warn',
      },
    },
    defaultVariants: { tone: 'idle' },
  },
)
```

The `variant` axis is DELETED, not defaulted away - nothing in the panel uses
`default`, `secondary`, `destructive` or `outline` on a badge, and leaving a
dead axis in place is how the solid-pill bug happens again. `BadgeProps` keeps
its `VariantProps<typeof badgeVariants>` shape, which now types `tone`. The six
strings are `toneChip` from 2.5 spelled out rather than imported, because
`badge.tsx` is a `src/components/ui/` file and those do not import from
`src/lib/tone.ts`.

**`alert.tsx` additions**:

```ts
warning: 'border-st-warn/70 bg-st-warn/15 text-foreground [&>svg]:text-st-warn',
info:    'border-st-running/70 bg-st-running/15 text-foreground [&>svg]:text-st-running',
```

Both keep `text-foreground` for the body rather than the tone, which is what
holds them above 12:1 on their own tint. A `Banner` renders on `--ground` and
its tint is measured there.

### 3.2 The panel's own components

Every one lives in `src/components/` unless stated. Every one is a new file
except the six rewrites at the end.

---

#### `src/components/PageShell.tsx`

The frame stops moving under the reader. Board and Events have no `max-w` at
all today, Run has `max-w-5xl`, everything else `max-w-3xl`, and the nav has
none - so Board -> Task -> Run rewraps and re-centres twice in two clicks.

```tsx
export function PageShell({ width = 'narrow', children }: {
  width?: 'narrow' | 'wide'
  children: React.ReactNode
}): JSX.Element

export function PageHeader({ title, titleHidden, meta, back, nav, children }: {
  title: string
  titleHidden?: boolean       // sr-only h1; Board is the only caller, see 4.4
  meta?: React.ReactNode      // the mono strip: run id, kind, executor
  back?: { to: string; label: string }
  nav?: React.ReactNode       // sibling-screen links
  children?: React.ReactNode  // chips, risk badges
}): JSX.Element
```

`mx-auto w-full px-4 py-4`, and TWO widths - the only prop, and there is no
third value:

    narrow  max-w-3xl   Task, Automation, Settings, Evidence - prose, forms, and
                        a measure that stays readable.
    wide    max-w-6xl   Board and Run - a lane grid and a stage grid, both of
                        them comparisons that need the room to be one.

The rule is by SHAPE, not by route: content that is READ runs narrow, content
that is SCANNED ACROSS runs wide. Revision 1 had one width and put every route
on `max-w-3xl`, and that is right about the annoyance - Board -> Task -> Run
rewrapped and re-centred twice in two clicks - and wrong about the cure. 768px
on a four-lane board whose entire job is being scanned across did not make the
panel consistent; it made the one screen looked at daily unusable, and the owner
said so in those words. What stops the drift is that the choice is made once
HERE, out of two named values, rather than as a `max-w` typed at each call site.
The nav follows the wide one for the reason in 6.1.2.

`PageShell` owns NO vertical rhythm - it is a block container and its children
are spaced by the screen with `space-y-6` (or `space-y-8` on the two screens
that compose other screens). See 4.1.

`PageHeader` emits the one `<h1 className="text-title">` for the screen.
Nothing else on a screen may be an `h1`.

```tsx
<PageShell>
  <PageHeader
    title="Run"
    back={{ to: `/t/${id}`, label: `#${id}` }}
    meta={<span className="machine text-meta text-muted-foreground">{run.run_id}</span>}
    nav={<Link to={`/t/${id}/evidence`}>Evidence - what each check measured</Link>}
  />
  …
</PageShell>
```

**`PageShell` is emitted exactly once per ROUTE, and never by a screen that is
composed inside another one.** The six routes emit it: Board, Task, Run,
Evidence, Automation, Settings. `Health`, `Schedules`, `Scouts`, `Reddit` and
`LedgerPeek` emit NONE - Automation renders `<Schedules /><Scouts />` at 452-453
and Settings renders `<LedgerPeek /><Health />` at 112-113, so a shell in both
places nests `max-w-3xl px-4 py-4` inside `max-w-3xl px-4 py-4` and two of the
four screens get a visibly narrower, double-padded body.

Replaces: `App.tsx:55` (the nav gets a container of its own, the wide one - see
6.1.2), `Board.tsx:93`,
`Task.tsx:399,404,406`, `Run.tsx:640,646,649,651`, `Evidence.tsx:167,170,176,178`,
`Events.tsx:81`, `Settings.tsx:109`, `Automation.tsx:443`. The `mx-auto max-w-3xl
p-4` wrappers at `Health.tsx:334,339`, `Automation.tsx:315`, `Schedules.tsx:190`
and `Scouts.tsx:255` are DELETED and not replaced - those five are composed.

---

#### `src/components/Section.tsx`

The eyebrow exists at 31 sites in three spellings and four elements, and on
exactly one screen (Health) it introduces a surface. This makes that the rule.

```tsx
export type SectionTone = Tone | undefined

export function Section({ title, as = 'h2', tone, boxed = true, action, children }: {
  title: string
  as?: 'h2' | 'h3'
  tone?: Tone            // draws the status rail on the surface
  boxed?: boolean        // false = eyebrow over loose content, no surface
  action?: React.ReactNode  // right-aligned control on the eyebrow line
  children: React.ReactNode
}): JSX.Element

export function SectionLabel({ children, as = 'h2' }: {
  children: React.ReactNode
  as?: 'h2' | 'h3' | 'legend' | 'span'
}): JSX.Element
```

`SectionLabel` is `text-eyebrow font-medium uppercase tracking-wide
text-muted-foreground` (was `text-zinc-500`, which is 3.63:1 and now
`--subtle-foreground` - the eyebrow carries meaning so it moves up a step).
`Section` renders `SectionLabel` + `<PanelCard tone={tone}>` when `boxed`.

**`Section` owns no margin, and neither does `PanelCard`.** Section-to-section
spacing is `space-y-6` on the parent, always. A component that carried its own
`mb-6` would double up wherever a parent already spaced its children, and each
of thirteen agents deciding between the two is a different vertical rhythm on
every screen - which is the first thing a reader flipping Board -> Task -> Run
notices.

```tsx
<Section title="Daemon">…</Section>
<Section title="Ledger" action={<Button variant="link" size="sm">Show all</Button>}>…</Section>
<Section title="Gate refused - answer it on the run screen" tone="blocked">…</Section>
```

Replaces all 31: `Task.tsx` 58, 82, 249, 475, 581; `Health.tsx` 202, 257, 345,
381, 399, 410; `Run.tsx` 181, 182, 183, 357, 409, 678, 685, 695;
`CreateTask.tsx` 55, 168, 192, 248; `Scouts.tsx` 271, 276; `Schedules.tsx` 209,
214; `Automation.tsx` 326, 349; `Settings.tsx` 42; `Terminal.tsx` 146.

---

#### `src/components/Disclosure.tsx`

A `Section` that can be folded shut. Task's card and Run's stage table both RANK
their blocks, and a ranking needs a way to say "second" that is not "further
down the page".

```tsx
export function Disclosure({ title, as = 'h2', summary, tone, boxed = true,
                             defaultOpen = false, action, children }: {
  title: string
  as?: 'h2' | 'h3'
  summary?: React.ReactNode   // "History (24)" - what is inside, said outside
  tone?: Tone
  boxed?: boolean
  defaultOpen?: boolean       // read once, on mount
  action?: React.ReactNode    // a control on the heading line, OUTSIDE the trigger
  children: React.ReactNode
}): JSX.Element
```

It is the SAME DRAWING as `Section`, one step folded - same `<section>`, same
`space-y-2`, same eyebrow from `SectionLabel`, same `PanelCard` under it - so a
page that mixes the two does not read as two design languages. The heading wraps
a real `<button>` with `aria-expanded` and `aria-controls`, and the button fills
the heading row, because a chevron alone is a 16px target on a screen the owner
reads on a phone. `action` sits outside that trigger: a button inside a button
is not a thing the DOM has.

Two decisions the signature does not show, and both are load-bearing:

- **The panel stays MOUNTED when closed**, hidden by the `hidden` attribute -
  out of the accessibility tree, out of the tab order, still in the DOM. This is
  exactly why `ui/collapsible` is NOT used: it unmounts, and a folded section
  whose children poll would stop fetching the moment it folded, which is a
  behaviour change dressed as a hierarchy change. Unmounting also drops closed
  content out of every existing `getByText`, and two screens' worth of tests
  read content this ranking folds shut. The known cost is that the browser's own
  Cmd+F does not reach a closed panel - `hidden` is `display: none` - which is
  the primitive's cost too, paid here for the two things the primitive cannot
  give back.
- **A `summary` is drawn OPEN as well as closed.** It is a fact about the
  section either way, and hiding it on open would shift the title sideways every
  time the section is pressed.

Motion is the chevron and nothing else. There is no height animation: "motion:
almost none" is the rule, and a sliding section on a screen that repolls every
few seconds is the exception nobody asked for.

Used by `Task.tsx` 117, 757, 793 and `Run.tsx` 295, 920, 945. **Collapsing is a
LAYOUT decision and never a data one** - a folded section is closed by default
and openable, its children are still fetched and still rendered, and every test
that reads them still finds them.

---

#### `src/components/Surface.tsx`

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
  when there is one. A well never contains another well. It is one level and
  one level only.

Two rules in one sentence: **a card carries state on its edge, a well carries
it on its fill.** Revision 1 put both a rail and a tint on `PanelCard`, and 6.2
gives every Board task card a tone - so a normal Board was a page of filled
colour blocks, running cards washed sky, blocked washed violet, failed washed
red, with a hairline drawn beside each one. A 3px edge next to a filled panel of
the same hue is not a signature. It also revives decision 1's own diagnosis,
that a filled box currently reads as "something is wrong".

The `bg-well`/tint swap is not a style choice either. A tint composited on top
of the well fill drops tone text to 3.7-4.1:1 in light; the same tint on the
card's `--surface` measures 5.4-5.7:1. Since 4.3 already says a well sits
inside a card, dropping `bg-well` puts the tint exactly where it was measured.

Replaces the 19 `rounded border border-zinc-800 p-3` sites: `Health.tsx` 203,
258, 346, 382, 400, 411; `Run.tsx` 115, 307, 359, 513; `Task.tsx` 59, 248;
`Scouts.tsx` 89, 208; `Schedules.tsx` 143; `Automation.tsx` 246, 336;
`Board.tsx` 33; `Evidence.tsx` 72.

---

#### `src/components/EmptyState.tsx`

Nine copies of one class string, and one of them (`Automation.tsx:183`) is a
FORM - so today the same drawing means both "nothing is here" and "do something
here". The DASH goes; an empty state is centred, quiet and visibly not a row,
and it keeps a plain 1px border for the reason measured below.

```tsx
export function EmptyState({ children }: { children: React.ReactNode }): JSX.Element
```

`rounded-md border border-border bg-well px-3 py-6 text-center text-meta
text-muted-foreground`. No dash. Never takes a tone - an empty result must
never look like a failure, which is the rule Board.tsx and Findings.tsx both
state in comments.

The border came back after measurement. `bg-well/60` over `--ground` is a
1.029:1 step in light: the fill was the only thing saying a block was there and
in light there was no block, across twelve call sites including all four empty
Board columns. Full `bg-well` plus `border-border` reads in both themes without
looking like the dashed drop-zone the spec rejected.

There is no `action` prop. Revision 1 had one and no brief in section 6 ever
passes it.

```tsx
<EmptyState>Nothing waiting on you.</EmptyState>
```

Replaces: `Board.tsx:158`, `Findings.tsx:124`, `CreateTask.tsx:199`,
`Run.tsx:174`, `Run.tsx:589`, `Evidence.tsx:195`, `Automation.tsx:356`,
`Schedules.tsx:216`, `Scouts.tsx:278`, `Health.tsx:127,343,384` (343 is a line or two off - the block starts at `{h && (`; you will find it).
`Run.tsx:193` (`not dispatched`, amber dashed) is NOT an empty state - it is a
`Well tone="warn"`. `Automation.tsx:183` is a form and becomes a `PanelCard`.

---

#### `src/components/Field.tsx`

18 label-over-input sites in two colours picked per file rather than per
meaning.

```tsx
export function Field({ label, hint, help, htmlFor, children }: {
  label: string
  hint?: string                 // one short line under the control
  help?: React.ReactNode        // Popover content on the label, for rules
  htmlFor?: string
  children: React.ReactNode
}): JSX.Element
```

Label is `<Label className="text-body text-muted-foreground">`, hint is
`text-meta text-muted-foreground` under the control - NOT `text-subtle`. A
hint is the short-form rule for the control it sits under, which is a fact, and
2.1 says `--subtle-foreground` may never carry one. `help`, when present, renders a small
`?` trigger beside the label that opens `ui/popover` - that is where the cron
syntax lesson goes.

The label text must stay EXACTLY as it is today (`name`, `cron`, `kind`,
`title`, `parameters`, `task id`, `type`, `run`, `stage`, `agent`, `actor`) -
those strings are what `getByLabelText` reads in five test files.

Replaces: `Schedules.tsx` 77, 89, 145, 149, 160, 164; `Scouts.tsx` 90, 94, 210,
215, 225; `Automation.tsx` 193, 197; `Events.tsx` 41, 85; `Task.tsx` 252, 257;
`Confirm.tsx` 42; `Run.tsx` 308.

---

#### `src/components/Loading.tsx`

```tsx
export function Loading({ what = 'loading', level = 'page' }: {
  what?: string
  level?: 'page' | 'block'
}): JSX.Element
```

`role="status"` + `aria-live="polite"` and the word, alone. `page` is
`text-body text-muted-foreground p-4`; `block` is
`text-meta text-muted-foreground`. There is no aria-live anywhere in the panel
today, so a screen-reader user gets silence between the request and the data,
and that is the whole finding.

**No spinner.** 3.1 rejects `skeleton.tsx` because the panel's loading states
are one line of text and honest, and decision 7 is "motion: almost none". A
spinner in all eight of those lines, on screens that poll, would be the only
continuous motion in the app.

Replaces: `Task.tsx:398`, `Run.tsx:646`, `Evidence.tsx:170`, `Health.tsx:341`,
`Automation.tsx:328`, `Automation.tsx:351`, `CreateTask.tsx:202`,
`Terminal.tsx:172` (connecting case only).

---

#### The status rail

There is no `<Rail>` element. A rail is always an edge of something that already
exists, so it is the `tone` prop on `PanelCard`, `Section` and `StateRow`,
implemented by `toneRail` in `src/lib/tone.ts`.

Where a rail is drawn, and nowhere else:

| screen | what gets a rail |
|---|---|
| Board | every task row, from `statusTone(task.status)`, overridden to `blocked` when `awaiting_owner`, `bad` when `has_merge_error` |
| Board | a column is not a card and has no rail - it is a container, not a state |
| Task | the merge-failure block (`bad`), the gate-refusal block (`blocked`), the failure-reason block (`bad`) |
| Run | the gate block (`good` / `bad`), each `DispatchCell` from `stateTone(dispatch.state)`, each `AttemptColumn` (`warn` when the tree is unchanged, else none) |
| Evidence | each measurement `Group` from `stateTone(head.state)` |
| Health | Daemon (`good` / `warn` / `bad`), Locks rows with an overdue lease (`bad`) |
| Automation | the last-round card from `statusTone` |
| Findings | each `Row` from the severity tone |

Nothing else. A rail on every block is a rail on nothing.

**Schedules, Scouts and Automation's schedule row get NO rail.** Revision 1
gave them `good` when merely enabled, but 2.4 defines `good` as "measured and
it passed" and forbids choosing a role by mood. An enabled cron has not passed
anything; a paused one has not failed. Both are `idle`, both draw nothing, and
`EnabledMark` carries the state in a glyph and a word. A page of enabled crons
rendering as a page of green rails is precisely what 2.5's comment says defeats
the signature.

**A rail is never the only carrier of something the words do not say.** The one
place revision 1 broke that: the Board's `awaiting_owner` override paints the
rail `blocked` while the `StatusChip` beside it still prints the un-overridden
status, so for a task that is `in_progress` AND awaiting the owner, the rail is
the only thing saying "this one is waiting on YOU" - and under deuteranopia the
old running/blocked pair were 1.3 dE2000 apart, the same colour. The triplets in
2.2 now separate them by lightness, and 6.2 adds a `blocked`-toned `StateChip`
reading `waiting on you` whenever `awaiting_owner`. Both, not either.

---

#### `src/components/StateChip.tsx`

One concept, five drawings today. This is the one.

```tsx
export function StateChip({ label, tone, glyph }: {
  label: string
  tone: Tone
  glyph?: string              // rendered aria-hidden; the label carries meaning
}): JSX.Element
```

`<Badge tone={tone}>` with the glyph in `<span aria-hidden="true">` and the
label in a plain span. There is no `bare` variant: revision 1 had one and no
brief in section 6 ever asks for it, and a second drawing of the one concept
this component exists to unify is the thing it is for.

Replaces `Run.tsx:53` `Chip` (used at 148, 157, 273, 492), `Findings.tsx:37`,
`Evidence.tsx:79`, and is what `StatusChip` is built on.

---

#### `src/components/Notice.tsx`

17 refusal sites in six spellings, rose in three files and amber in two, for the
same class of message - core's own refusal read back to the owner.

```tsx
export function Notice({ tone = 'bad', children }: {
  tone?: 'bad' | 'warn' | 'idle'
  children: React.ReactNode
}): JSX.Element
```

`bad` and `warn` render `role="alert"`; `idle` renders
`role="status" aria-live="polite"`. Drawing is
`Well tone={tone}` + `text-body whitespace-pre-wrap break-words`.

Replaces: `Schedules.tsx` 54, 177; `Scouts.tsx` 110, 156, 239; `Automation.tsx`
124, 224, 422; `Task.tsx` 262, 492, 494, 506; `Run.tsx` 320, 687, 699;
`CreateTask.tsx` 273; `Terminal.tsx` 172. The `idle` tone takes
`Health.tsx:212,280` ("hold asked for", "cleanup asked for").

`Task.tsx:432` - the `waiting: {resource} (held by #{n})` line - is NOT a
Notice. 2.4 maps it to `running` ("a lock holder IS the machine working") and
`Notice`'s tone union cannot express that; it stays the inline line it is today,
in `toneText.running`, matching the Board. Its comment at 428 explains why it is
a mark and not a status, and that stays too.

---

#### `src/components/ActionRow.tsx`

Today the explanatory sentence is INSIDE the button on the task card and BESIDE
it on Health, Automation and CreateTask - so a screen reader announces "Accept
merges to develop, button" on one screen and nothing at all on the other.

```tsx
export function ActionRow({ children, stacked = false }: {
  children: React.ReactNode
  stacked?: boolean       // a column of choices rather than a strip of controls
}): JSX.Element

export function Action({ label, note, variant = 'outline', size = 'default',
                         disabled, onClick, type = 'button' }: {
  label: string
  note?: string
  variant?: 'default' | 'outline' | 'destructive' | 'ghost' | 'link'
  size?: 'default' | 'sm' | 'xs'
  disabled?: boolean
  onClick?: () => void
  type?: 'button' | 'submit'
}): JSX.Element
```

`Action` renders `<Button aria-describedby={id}>{label}</Button>` and, when
`note` is given, `<span id={id} className="text-meta text-muted-foreground">`.
The note is never inside the button.

`ActionRow` draws TWO layouts and the default is the wrapped one,
`flex flex-wrap items-center gap-x-3 gap-y-2`. It wraps rather than shrinks -
36px is the floor for anything a thumb presses, so at 375px it becomes two rows
of full-size buttons instead of one row of small ones. That is the right drawing
where the row is a COMPACT STRIP of one or two controls mixed with a word or two
of text: a scout row's `last run … / Turn off / Edit`, a form's `Save / Cancel`.

`stacked` is `flex flex-col items-start gap-2`, and it is for a SET OF
CHOICES each carrying a sentence: one action per line with every button at the
same width (`min-w-32`), so the sentences all start at the same x and the eye
runs down a column. A set of two is not a set, which is why this is not the
default. `Action` reads the mode from context rather than taking a prop of its
own, so no call site repeats the choice once per button and none can get two of
them out of step; `size="xs"` keeps its own width either way, because it exists
for a control inside a table row. It has no caller today: the task card's
decisions are one wrapped row with no sentences.

```tsx
export function ActionInfo({ label, actions }: {
  label: string                                   // the trigger's accessible name
  actions: { key: string; label: string; note: string }[]
}): JSX.Element
```

`ActionInfo` is where the task card's sentences live instead of beside its
buttons: one 36px ghost icon button ("i") per card, opening a `ui/popover` that
lists the buttons the card currently draws, one line each - **label** - what
pressing it does. The caller passes the same list it renders, so the popover
never describes a button that is not on screen. A popover and not a tooltip,
for the reason 3.1 gives: a press opens it, on a phone and from the keyboard.

Replaces: `Task.tsx` 509, 518, 524, 532, 537, 550, 560, 586, 590;
`Health.tsx` 205, 206, 269, 276; `Automation.tsx` 111, 226, 412;
`CreateTask.tsx` 279.

---

#### `src/components/EventTable.tsx`

The same five columns are a real `<table>` in `Events.tsx:105` and
`Settings.tsx:52` and a `<li className="flex gap-2">` in `Task.tsx:476` - so
the worse drawing is on the screen the owner reads most, and neither table has
a `<thead>`.

```tsx
export function EventTable({ rows, dense = false }: {
  rows: TaskEvent[]
  dense?: boolean       // true = the 5-row peek, no task column
}): JSX.Element
```

Built on `ui/table`. Required header row, `<th scope="col">` on each:
`When` / `Task` / `Event` / `Actor` / `Note` (sentence case, per 5.1 rule 1;
`dense` drops the `Task` column). Declared widths so `note` is the
only column that flexes: `w-16 / w-16 / w-40 / w-24 / auto`, the `note` cell
`break-words`, and the whole thing wrapped in `overflow-x-auto`.

Replaces `Events.tsx:105-122`, `Settings.tsx:52-68`, `Task.tsx:476-486`.

---

#### `src/components/TaskLink.tsx`

Six sites, four spellings; three of them unstyled and inheriting whatever cell
they sit in, so a task id is a different colour in the ledger, the locks table
and the quota list on one screen.

```tsx
export function TaskLink({ id, size = 'body' }: {
  id: number
  size?: 'meta' | 'body'
}): JSX.Element
```

`machine underline underline-offset-2 hover:decoration-2`, in the inherited
`text-foreground`, rendering `#{id}`.

No status hue. Revision 1 set it `text-st-running`, which puts the colour that
means "the machine has it" on every task id in the Board holder line, the
ledger, the locks table, the quota list and the Automation card - seven sites,
none of them a state, on the screens that have the most ids. It dilutes the one
scale and competes with the rail for the reader's colour attention. An
underlined mono `#7` is unmistakably a link and unmistakably not a state.
`--ring` keeps the running hue: a focus ring is transient and never sits on
screen beside a rail.

Replaces: `Settings.tsx:58`, `Events.tsx:110`, `Health.tsx:146`,
`Health.tsx:389`, `Automation.tsx:248`, `Run.tsx:652`, `Task.tsx` header id.

---

#### `src/components/EnabledMark.tsx`

The on/off state of a cron is conveyed by an emoji with no text alternative at
three sites.

```tsx
export function EnabledMark({ enabled, name }: {
  enabled: boolean
  name: string
}): JSX.Element
```

Renders `<span aria-hidden="true">{enabled ? '🟢' : '⚪'}</span>` +
`<span className="sr-only">{enabled ? 'enabled' : 'paused'}</span>` +
`<span className="machine">{name}</span>`.

Replaces `Schedules.tsx:46`, `Scouts.tsx:142`, `Automation.tsx:338`.

---

#### `src/components/Toggle.tsx`

Four `aria-pressed` pills, three class strings, and `Board.tsx:132` carries its
state in text colour alone with no border - which the comment at
`CreateTask.tsx:44` argues against by name.

```tsx
export function Toggle({ pressed, onToggle, children, size = 'default' }: {
  pressed: boolean
  onToggle: () => void
  children: React.ReactNode
  size?: 'default' | 'sm'
}): JSX.Element
```

`<Button variant="outline" aria-pressed={pressed}>` with
`aria-pressed:bg-well aria-pressed:border-border-strong aria-pressed:text-foreground`.

It must be the `aria-pressed:` variant, not `data-[pressed]:`. Tailwind compiles
`data-[pressed]:` to a `[data-pressed]` attribute selector and this component
never sets that attribute, so all four toggles would draw their pressed state
identically to their unpressed one - strictly worse than today, where Board at
least carries the state in a colour, and a silent re-creation of the failure the
comment at `CreateTask.tsx:44` is about. `aria-pressed:bg-well` compiles to
`[aria-pressed="true"]`, which the component does set. I compiled both through
the installed Tailwind to be sure.

The accessible name must keep its identifying words in both states - the tests
read `/scouts only/` and `/cloud/` by name. Board's appended `✓` is the one
thing that legitimately differs between states: two load-bearing comments at
`Board.tsx:125-131` and an assertion at `Board.test.tsx:209-210` record that the
tick is APPENDED rather than substituted, precisely so the name never stops
saying "scouts only". Keep it; pass it in `children`.

Replaces `CreateTask.tsx:60`, `CreateTask.tsx:209`, `Board.tsx:132`,
`Evidence.tsx:140`.

---

#### `src/lib/said.ts`

Eight copies of the rule that decides what an owner reads when a write is
refused, and `Run.tsx:257` already says something different.

```ts
export function said(err: unknown): string
```

One fallback string: `'the request got no answer - try again'`. Imported at
`Scouts.tsx:55`, `Automation.tsx:75`, `Schedules.tsx:38`, `Schedules.tsx:136`,
`Health.tsx:195,236,248`, `Run.tsx:257`.

---

#### `src/lib/theme.ts` + `src/components/ThemeToggle.tsx`

Kept over a restraint objection ("one consumer, and the consumer is one
person - keep the light palette, cut the control"). Decision 8 is the owner's
requirement, stated in the brief: three states, defaulting to system, persisted,
applied before first paint, with the control on Settings. A media-query-only
palette cannot express "I want light right now on a dark-set phone", which is
the case the control exists for. This is the one place a spec self-reference is
not the argument - the owner's is.

```ts
export type ThemeChoice = 'light' | 'dark' | 'system'
export function readTheme(): ThemeChoice
export function applyTheme(choice: ThemeChoice): void   // sets .dark, color-scheme, theme-color
```

`applyTheme` writes `localStorage.setItem('wm-theme', choice)`, toggles
`document.documentElement.classList` and updates
`document.querySelector('meta[name=theme-color]')` to `#ffffff` or `#0a0a0b`.

`ThemeToggle` is a three-button `aria-pressed` group (Light / Dark / System)
built on `Toggle`, and lives in a `Section title="Panel"` at the BOTTOM of
Settings, below Maintenance.

`index.html` gains, before `</head>`:

```html
<meta name="theme-color" content="#0a0a0b" />
<script>
  // Before first paint, so there is no flash. `class="dark"` came OFF <html>
  // in the same change - it was hardcoded, which is what made the light
  // palette in index.css unreachable for the whole life of this panel.
  try {
    var c = localStorage.getItem('wm-theme') || 'system'
    var dark = c === 'dark' || (c === 'system' &&
      window.matchMedia('(prefers-color-scheme: dark)').matches)
    if (dark) document.documentElement.classList.add('dark')
    document.querySelector('meta[name=theme-color]')
      .setAttribute('content', dark ? '#0a0a0b' : '#ffffff')
  } catch (e) {}
</script>
```

and `<html lang="en" class="dark">` becomes `<html lang="en">`.

---

### 3.3 The six existing atoms, rewritten onto the scale

#### `StatusChip.tsx`

Was: all eight statuses in one grey, the whole state signal offloaded onto an
emoji, so `failed` and `done` are typographically identical.

```tsx
export function StatusChip({ status }: { status: string }): JSX.Element
```

```tsx
<StateChip label={status} tone={statusTone(status)} glyph={GLYPH[status] ?? '❔'} />
```

The `GLYPH` map and its comment stay verbatim - it is copied from the bot's
`telegram.py` so the chat surface and the panel say the same thing, and that is
a recorded fact.

#### `RiskBadge.tsx`

Was: its own three-colour map passed as a className override onto `Badge`,
using a `red-700` that is a different red from every other error in the panel.

```tsx
const TONE: Record<string, Tone> = {
  'SECURITY:': 'bad', 'DB-APPLY:': 'warn', 'CROSS-REPO:': 'running',
}
// <Badge tone={TONE[flag] ?? 'idle'}>{flag.replace(':', '')}</Badge>
```

Drops from `font-semibold` to `font-medium`: on the Board this was the only
bold text on the screen while the task's own status beside it was unstyled.

#### `ScoutBadge.tsx`

Was: `border-violet-700 text-violet-300` hardcoded, a hue no token named. It
does not get a replacement hue either - see 2.4. The `scout:` prefix in mono is
the signal, and it is the only chip on a task card that is not a status word.

```tsx
// <Badge tone="idle">{source}</Badge>
```

The doc comment stays: it explains why the whole source is shown and not the
suffix, which this change does not touch.

#### `Age.tsx`

Was: three raw colour decisions inline, and no machine-readable timestamp.

```tsx
export function Age({ iso, warnAfterMin }: {
  iso: string | null
  warnAfterMin?: number
}): JSX.Element
```

- null renders `<span className="text-subtle">-</span>` (redundant placeholder,
  which is exactly what `--subtle-foreground` is for).
- past the threshold: `toneText.warn`; otherwise `text-muted-foreground`.
- the whole thing becomes `<time dateTime={iso}>`, so the exact instant is in
  the DOM for anything that reads it.
- **No `title` attribute.** 7.4 rejects `ui/tooltip` because a tooltip is
  unreachable on touch and 6.4.7 deletes an existing `title` for that reason;
  putting the absolute time in one, on a panel whose stated reader is "usually
  on a phone", hides it from the primary reader. Where correlating with a log
  line actually matters - Health's beat line and the locks table - render the
  absolute `HH:mm` in `text-subtle` after the duration, visibly. Everywhere
  else the relative form alone is right.
- **No `title` attribute carries a fact anywhere in the panel.** Stated once
  here so it is not re-decided in three briefs.
- add `machine` so the durations line up in a column.

The "Xh Ym" shape is deliberate and stays - do not switch to
`Intl.RelativeTimeFormat`. It lives in `src/lib/age.ts` as `durationLabel`, and
the task card's beat line reuses it through `secondsLabel`, which says whole
seconds under a minute (`last beat 5s ago`) because the daemon beats every ten
seconds and "0m" would say nothing.

Apply the same `<time>` treatment to `Health.tsx:34` `ExpiresIn`, and a
non-breaking space between the number and its unit in `Health.tsx:59` `Bytes`
so "1.4 GB" cannot break across a line.

#### `CopyLine.tsx`

Was: an accessible name of the single word "copy", repeated a dozen times on the
Evidence screen, with the clipboard promise dropped so a rejected write is
indistinguishable from a success.

```tsx
export function CopyLine({ value, label }: {
  value: string | null
  label?: string
}): JSX.Element
```

- `aria-label={label ? \`copy ${label}\` : 'copy'}`.
- `await` the promise: on success swap the button text to `copied` for 1.5s; on
  rejection render a `Notice tone="warn"` sibling saying
  `could not copy - the browser refused`.
- the not-copyable case becomes `toneText.warn` with the new wording (5.2).
- keep the `\n`/`\r` guard and its comment verbatim - it is the reason the
  button is withheld at all.

#### `Banner.tsx`

Was: the atom that does the right thing - owns no colours, delegates to a
primitive - which is why it exposes the gap. `stale` (a warning) rendered with
no weight at all.

```tsx
const VARIANT = {
  unreachable: 'destructive',
  misconfigured: 'destructive',
  stale: 'warning',
} as const
```

Text changes are in 5.2. The comment about failing visibly stays.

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

That last one is the fix for Settings and Automation, where the gap between two
composed SCREENS is 32px and the gap between two sections inside one of them is
16px, drawn at the same emphasis.

**`gap-*` needs a flex or grid parent. Almost every list in this panel is a
block container, and `PageShell` is one - so on a block parent the class is
`space-y-*`, and using `gap-8` there silently produces 0px.** Both spellings are
in the table for that reason; pick the one that matches the parent you are
writing.

### 4.2 The page shell

```
<nav>                         mx-auto w-full max-w-6xl px-4, the wide one
<main id="main">
  <PageShell>                 mx-auto w-full px-4 py-4, max-w-3xl or max-w-6xl
    <div className="space-y-6">   space-y-8 on Settings and Automation
      <PageHeader>            h1 text-title, then meta, then nav links
      <Section>…</Section>
```

Two widths on the six routes, chosen by shape and not by route (3.2): 3xl for
what is read, 6xl for what is scanned across. The nav is pinned to the wide one
so its left edge never moves between routes - exact on Board and Run, framing
the narrow screens. See 6.1.2.

### 4.3 What a card is, and what goes in a well

A **card** (`PanelCard`) is an object on the page: `bg-surface`,
`border border-border`, `rounded-lg`, `p-3`. A board task, a schedule row, a
gate block, a section's contents.

A **well** (`Well`) is a block inset INSIDE a card: `bg-well`,
`border border-border`, `rounded-md`, `p-2` - and when it carries a tone, the
tint replaces `bg-well` so the tone text is measured against the card it sits
on. "Inside a card" is a hard requirement, not a description: it is what holds a
toned well above 4.5:1. Use it for exactly four things:

1. agent-authored prose (`<pre>` blocks on Task)
2. a nested form that appears inside a row (the scout editor, the override
   reason field)
3. a refusal or confirmation message (`Notice`)
4. a measurement group inside a comparison column

A well never contains a well. If you want a third level, you want a second card.

### 4.4 Heading levels

One `h1` per screen, emitted by `PageHeader`. Composed screens (Health,
Schedules, Scouts, Reddit, LedgerPeek) keep their `h2` title and their inner
sections drop from `h2` to `h3` - today they are `h2` inside `h2`, so on
`/settings` and `/automation` the outline reads as ten sibling sections.
`Run.tsx:409` already gets this right and is the reference.

The Board gains an `<h1 className="sr-only">Board</h1>`; it has none today, so
the panel's landing screen starts its outline mid-hierarchy. It is sr-only
because 6.1.5 gives the nav `aria-current="page"` and active styling, so a
visible one would put the word "Board" on screen twice, 40px apart, on the
landing view. `PageHeader` takes a `titleHidden?: boolean` for this, and Board
is its only caller.

### 4.5 375px

- The page body never scrolls sideways. `break-words` on every prose block and
  every free-text table cell; `overflow-x-auto` on every table wrapper.
- The nav wraps: `flex flex-wrap gap-x-4 gap-y-1`. Five items need about 425px
  today and there is no wrap, so the landing screen scrolls sideways.
- Board columns stack in order: Needs you, Running, Waiting, Closed. Each column
  is its own `PanelCard` so the grouping is carried by a container, not by 8px
  of whitespace against 16px.
- The task card's action row wraps to two rows of `size="default"` buttons
  rather than shrinking. 36px is the floor for anything a thumb presses; the
  `h-6` overrides on the cron toggles go to `size="xs"` (28px) only because
  they sit in a table row, and only there.
- Inputs stay `text-base` below `md` - `ui/input.tsx` already does this and the
  reason is in `Automation.tsx`'s comment: anything under 16px makes iOS Safari
  zoom the page on focus.
- `Run.tsx`'s three-column grid becomes one stage-per-`PanelCard` below `md`,
  with the column labels repeated as inline `SectionLabel`s. Its headers are
  `hidden md:block` today, so a phone gets three unlabelled blocks per row.

### 4.6 The key/value grid - a pattern, not a component

Two sites, `Task.tsx:464-472` (six pairs) and `Health.tsx:73-82` (the Disk
block's hand-rolled `w-24` version). Today the label column on Task is 50% of
`max-w-3xl`, about 360px, with a 4px row gap - so `repo` sits 376px from its
value.

```tsx
<dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2 text-body">
  <dt className="text-muted-foreground">repo</dt>
  <dd className="min-w-0 break-words">…</dd>
</dl>
```

Each screen writes it once. Revision 1 made it a `KeyValue` / `KeyValueRow`
component and overruled the components audit's objection ("only two call sites")
by citing the direction - which is an appeal to this document, not to the code.
Two users do not pay for a file, an import, a doc comment and a test to save one
grid class string. The audit was right.

---

## 5. Copy

### 5.1 Rules

1. **Sentence case for every label the app owns.** Buttons, headings, column
   heads, placeholders. `turn off` becomes `Turn off`, and `EventTable`'s five
   column heads are `When / Task / Event / Actor / Note`. No test reads a
   column head - there is no `<thead>` in the panel today.
2. **A control says what pressing it does**, in the words of the outcome, not
   the file it touches. `clears state/tick.hold` -> `starts dispatching again`.
3. **One helper line per control, at most**, and only where the effect is
   genuinely surprising. Everything that is a rule rather than a consequence
   goes in a `Field help` popover.
4. **No shouted words.** `WAKES UP`, `NEW`, `STARTING` are source-comment
   habits. The comments keep them; the screen does not.
5. **Machine values are `<span className="machine">`, never backticks.** JSX
   renders a literal backtick, so three strings currently print `` `8-23/2` ``
   on screen.
6. **One noun per thing.** the run (never "the pipeline"), the queue, the Mac,
   core (never "the bot"), a session, a machine.
7. **An empty state names its own emptiness, and points at the fix only when
   the fix is not already on screen.** "No schedules yet - the form below
   creates one" points at a visible form under a heading that reads
   `New schedule`. Four of these were written and all four are cut in 5.2.
8. **Never paraphrase core.** Every refusal is read back verbatim; only the
   fallback for "no answer at all" is ours.

### 5.2 The rewrite table - apply verbatim

Format: file, line as it stands today, before -> after.

**`src/components/Banner.tsx`**

| line | before | after |
|---|---|---|
| 7 | `bot not responding` | `core is not answering` |
| 8 | `panel misconfigured` | `Panel misconfigured` |
| 8 | `The bot rejected this panel’s token. This is not an empty queue.` | `core rejected this panel's token, so nothing here is a reading of the queue. Check WM_PANEL_TOKEN and reload.` |
| 9 | `showing older data` | `Showing older data` |

**`src/components/CopyLine.tsx`**

| line | before | after |
|---|---|---|
| 12 | `copy` | `Copy` (visible), accessible name `copy` / `copy <label>` |
| 14 | `malformed` | `not copyable - it contains a line break` |

**`src/components/CreateTask.tsx`**

| line | before | after |
|---|---|---|
| 201 | `…until config/repos.json is readable by core.` | same sentence with `config/repos.json` wrapped in `<span className="machine">` |
| 202 | `Waiting for the registry - the kinds come from core, not from this page.` | `Waiting for the registry…` (via `Loading`) |
| 234 | `unset: mac, and prep may still move it` | `Unset runs on the Mac, and prep can still move it.` |
| 240 | `lower runs first; unset is 2` | `Lower runs first. Unset is 2.` |
| 264 | `how a change across two repositories is ordered` | delete; move to a `Field help` popover reading `Use it to order a change that spans two repositories.` |
| 285 | `Queued, not started - prep drafts a plan and it waits for your Go.` | `Prep drafts a plan, then it waits for your Go.` |

**`src/routes/Board.tsx`**

| line | before | after |
|---|---|---|
| 137 | `scouts only` | `Scouts only` - **but see 7.2**: `Board.test.tsx` matches `/scouts only/` case-sensitively, so the visible label stays `scouts only` unless that test is updated in the same change. Ship the capitalisation AND the test edit together or ship neither. |
| 139 | `refresh` | `Refresh` |
| 159 | `Nothing here.` (Running) | `Nothing running.` |
| 159 | `Nothing here.` (Waiting) | `Nothing waiting.` |
| 159 | `Nothing here.` (Closed) | `Nothing closed yet.` |
| 159 | `Nothing waiting on you.` | unchanged |

**`src/routes/Task.tsx`**

| line | before | after |
|---|---|---|
| 62 | `show all ${n} lines` / `show less` | `Show all ${n} lines` / `Show less` |
| 83 | `Gate refused - needs you at a terminal` | `Gate refused - answer it on the run screen` |
| 83 | (new) | add under the unmet list: a `<Link to={\`/t/${id}/run\`}>` reading `Override or waive on the run screen` |
| 189 | `no daemon has ever beaten against this queue - nothing is dispatching` | `no daemon has ever checked in - nothing is dispatching` |
| 249 | `Editing the plan - only until Go` | `Editing the plan - only until Start` |
| 456 | `edit plan and risk` | `Edit plan and risk` |
| 510, 521 | `Go` and `Run now`, two buttons | ONE button, `Start`; popover line `Approves the plan and asks the Mac to start now.` (prepared) / `Asks the Mac to start now instead of waiting.` (approved) |
| 526 | `drops it and frees the slot` | popover line `Drops it and frees the slot.` |
| 534 | `back to the queue, plan and all` | popover line `Back to the queue, plan and all.` |
| - | `Move to cloud` / `Move to Mac` (button, confirm title and confirm label) | `Run in cloud` / `Run on Mac`; confirm `Run #{id} in the cloud?` / `Run in cloud` |
| 540 | `merges to develop` | popover line `Merges the branch. Asks first.` - the confirmation names the branch |
| 553 | `opens a keyboard on the Mac` | popover line `Opens a terminal in the worktree on the Mac. Asks first.` |
| 563 | `kills the run on the Mac` | popover line `Kills the run. Asks first.` |
| 588 | `Hold` / `stops NEW work; running work continues` | `Pause queue`; popover line `Every task, not just this one: stops new work on the Mac. Running work continues; approved tasks the cloud can run move there.` |
| 592 | `Resume` / `clears state/tick.hold` | `Resume queue`; popover line `Every task, not just this one: starts dispatching again.` |
| 595 | `the whole queue is under Settings` | `Settings` |
| - | `The queue, not this task` (eyebrow) | `Queue` (label at the start of the queue row) |
| - | `Dispatching - last beat 5.282686s ago.` | `Dispatching · last beat 5s ago` |
| - | `Run - the gate, the dispatches, the findings` / `Evidence - what each check measured` | `Run` / `Evidence` |

**`src/routes/Run.tsx`**

| line | before | after |
|---|---|---|
| 183 | `Owes` | `Obligations` |
| 285 | title attr `${name} acts only on an obligation in state ${EXIT_STATE[name]}` | delete the title and render NOTHING in its place. The rewritten sentence at 300 already names both controls and the state; two adjacent sentences saying the same thing, one per button plus one for the pair, is not an improvement on a `title` nobody could reach |
| 292 | `no obligation to lift here - the exit is re-running the role` | `nothing to lift here - re-run the role instead` |
| 300 | `no owner exit for an obligation that is {state} - run the check` | `override and waive do not apply to a {state} obligation - run the check` - **see 7.2**, `Run.test.tsx:257` matches `/no owner exit for an obligation that is/` |
| 309 | `…? This text is the only record of why an unmet obligation was accepted.` | `…? This is the only record of why it was accepted.` |
| 365 | `Nothing here refuses this task reaching done.` | `Nothing here stops this task reaching ` + `<span className="machine">done</span>` |
| 366 | `This task cannot reach done until one of these is answered.` | `This task cannot reach ` + `<span className="machine">done</span>` + ` until one of these is answered.` |
| 409 | `Unmet - and the two ways out` | `Unmet obligations` |
| 687 | `The findings did not load. Everything else on this screen is unaffected.` | `The findings did not load - still retrying. Everything else here is unaffected.` |
| 699 | `The attempts did not load. Everything else on this screen is unaffected.` | `The attempts did not load - still retrying. Everything else here is unaffected.` |

**`src/routes/Health.tsx`**

| line | before | after |
|---|---|---|
| 84 | `Measured on the Mac every 10 minutes and again right after a prune, not on every heartbeat - a du over the worktrees is not free. Prune artifacts is under Maintenance below; worktrees go with their task's cleanup.` | `Measured every 10 minutes and again after a prune, so this can be up to 10 minutes old.` |
| 112 | `A pause on starting new work - live sessions run to completion. Resume it below; the file it clears on the Mac is state/tick.hold.` | `Pauses new work only; live sessions finish. Resume it below.` |
| 207 | `A pause on STARTING work. Nothing running is touched - the button that ends one task's run is Stop, on that task's card.` | delete. Line 112 on the same screen already says `Pauses new work only; live sessions finish` and the Pause queue button sits directly under it |
| 288 | `reset-workflow is not here on purpose - it destroys state across every task, and its CLI form shows a classification before applying. It has not shipped yet; when it does, run it from a terminal on the Mac, never from this screen.` | `reset-workflow is not here on purpose - it destroys state across every task. When it ships, run it from a terminal on the Mac.` |
| 298 | `…The task's row and its artifact home are untouched - only the git worktree and the local branch go.` | `Removes the worktree and deletes branch agent/{id} on the Mac, then tells the queue the branch is gone.\nThe task's row and its artifact home are untouched.` |
| 350 | `never - no daemon has beaten here` | `never - no daemon has checked in` |
| 399 | `Sandbox & artifacts` | `Worktrees & artifacts` |
| 195/236/248 | `request failed` | `the request got no answer - try again` (via `said`) |

**`src/routes/Automation.tsx`**

| line | before | after |
|---|---|---|
| 78 | `request failed` | `the request got no answer - try again` (via `said`) |
| 112 | `Pause` / `Resume` | `Turn off` / `Turn on` |
| 118 | `Stops the cron minting new rounds. A round already running on the Mac finishes.` | `A round already running finishes.` - the first sentence was the button's own label read back |
| 120 | `Paused - the cron mints nothing and nothing is posted. Resume starts it running on this cron.` | `Nothing posts while this is off.` - it sits beside a button reading `Turn on` |
| 184 | `No schedule mints ops:reddit, so nothing queues a round on its own. Reddit runs only when you press Run now.` | `Nothing queues a Reddit round on its own yet. Set a cron here, or queue one by hand below.` |
| 188 | `The Schedules card below cannot create this one: its kind list comes from the registry, which publishes code components only.` | delete |
| 210 | `minute hour day-of-month month day-of-week - a number, "*", "*/N" or a comma list in each field. No ranges: \`8-23/2\` is refused, which is why the default is spelled …` | on screen keep only: `<span className="machine">17 8,10,12,14,16,18,20,22 * * *</span>` + ` - every two hours from 08:17 to 22:17.` Move the rule into a `Field help` popover: `Five fields: minute hour day-of-month month day-of-week. Each takes a number, *, */N, or a comma list of those. Ranges are refused - 8-23/2 does not work, which is why the default is spelled out.` |
| 220 | `This only sets how often the pipeline WAKES UP. How much it posts is decided inside the round, by the pace gate and the daily cap - not here.` | `This sets how often a round starts, not how much it posts - the pace gate and the daily cap decide that.` |
| 227 | `Nothing is posted until you press Resume on the row this creates.` | delete. The submit under it reads `Create it, paused` and the word paused is already there |
| 318 | `A round is an ops:reddit task: the Mac reads the subreddits, drafts comments and posts them. This card carries what the queue knows about it - the last round's own summary. The counts of what was posted live on the Mac and are not mirrored here.` | `A round is one ` + `<span className="machine">ops:reddit</span>` + ` task: the Mac reads the subreddits, drafts comments and posts them. What each round posted stays on the Mac - this card shows the queue's record of it.` |
| 340 | `last minted` | `last run` |
| 356 | `No ops:reddit task on the board - none open, and none among the closed tasks it carries.` | `No Reddit round on the board.` - the form is visible under it (5.1 rule 7) |
| 398 | `the queue did not answer - nothing was created` | `the queue did not answer - nothing was created, try again` |
| 412 | `Run now` (button) | `Queue a round` (busy state `Queueing…` unchanged) |
| 414 | `Queues one round outside the schedule. It waits for your Go on its card - this does not start the Mac.` | `It waits for your Go on the task card.` |

**`src/routes/Schedules.tsx`**

| line | before | after |
|---|---|---|
| 38 | `request failed` | `the request got no answer - try again` (via `said`) |
| 52 | `turn off` / `turn on` | `Turn off` / `Turn on` |
| 84 | `choose one` | `Choose one` |
| 96 | `this kind's own repo` | `This kind's own repo` |
| 155 | `minute hour day-of-month month day-of-week - "*", a number, "*/N" or a comma list in each field. No ranges, no names: \`0 9 * * *\` is 09:00 daily.` | delete the line; put it in the `Field help` popover on the cron label, in the same words as Automation's: `Five fields: minute hour day-of-month month day-of-week. Each takes a number, *, */N, or a comma list of those. Ranges and month names are refused.` |
| 203 | `No editor for a saved schedule - only create and on/off. A schedule mints a task every time its cron matches, through the same rules a browser-typed task goes through.` | `A schedule queues a task every time its cron matches. There is no editor for a saved one - to change it, create a new schedule and turn the old one off.` |
| 216 | `No schedules yet.` | unchanged. The form is on screen under a heading reading `New schedule` (5.1 rule 7), so the pointer is chrome |

**`src/routes/Scouts.tsx`**

| line | before | after |
|---|---|---|
| 41 | `a scout with no parameters is one the Mac has no argv to run` | `add at least one parameter - they are the arguments the script runs with` |
| 58 | `request failed` | `the request got no answer - try again` |
| 106 | `Saved whole - a parameter you remove here is removed from the scout. The name is not editable: it names the script the Mac runs.` | `Saved whole - a parameter you delete here is deleted from the scout.` |
| 149 | `turn off` / `turn on` | `Turn off` / `Turn on` |
| 153 | `edit` / `close` | `Edit` / `Close` |
| 221 | `Saved as scout:<name> - the suffix names the tier-1 script the Mac runs, so it has to be one that exists.` | `Saved as ` + `<span className="machine">scout:{name}</span>` + ` - the suffix has to name a script that exists on the Mac.` |
| 265 | `A scout is a script the Mac runs on a cron and whose findings come back as tasks. It mints nothing itself - what it carries is the parameters it is run with.` | `A scout is a script the Mac runs on a cron. Whatever it finds comes back as a task.` |
| 278 | `No scouts yet.` | unchanged, for the reason given at Schedules 216 |

**`src/routes/Events.tsx`**

| line | before | after |
|---|---|---|
| 101 | `clear filters` | `Clear filters` |
| 124 | `load more` | `Load more` |
| 127 | `No events{active ? ' match these filters' : ''}.` | unchanged |

**`src/routes/Settings.tsx`**

| line | before | after |
|---|---|---|
| 43 | `Show all` | unchanged |
| 50 | `No events yet.` | `No events yet.` unchanged |

**`src/components/Terminal.tsx`**

| line | before | after |
|---|---|---|
| 151 | `Release` | `Release keyboard` |
| 156 | `Claim keyboard` | unchanged |
| 172 | `connecting…` | unchanged |
| 173 | `disconnected - the run keeps going, this window does not` | unchanged |

**`src/App.tsx`**

| line | before | after |
|---|---|---|
| 63 | `all workflows` | **unchanged** - `App.test.tsx:103` asserts the four link texts exactly. Capitalising it is not worth the edit. |

---

## 6. Per-screen instructions

Each of these is one agent's whole brief. Read section 2, 3, 4 and your row of
5.2 first. Do not touch a file that is not yours.

### 6.0 The foundation - ONE agent, and it lands before any screen starts

Everything in sections 2 and 3 has an owner, and it is this brief. Revision 1
issued thirteen briefs, all of them screens, and left `index.css`,
`tailwind.config.js`, `index.html`, the two `src/lib/` files, the twelve shared
components, the six atom rewrites and the three primitive edits with no owner at
all - so thirteen agents who cannot see each other would each have written the
`PanelCard`, `Section`, `Field` and `Notice` they needed. 7.3 names that as how
the panel got here.

Files, all of them:

1. `src/index.css` (2.2), `tailwind.config.js` (2.3), `index.html` (3.2's theme
   script), `src/lib/tone.ts` (2.5), `src/lib/said.ts` (3.2),
   `src/lib/theme.ts` (3.2).
2. The primitive edits in 3.1: `src/components/ui/button.tsx` (the `xs` size),
   `src/components/ui/badge.tsx` (the whole `cva` call), and
   `src/components/ui/alert.tsx` (two variants). Plus one line in
   `src/components/ui/dialog.tsx`: its `DialogTitle` is `text-lg`, which 7.2
   item 12 outlaws, and it becomes `text-title`. **No other brief may touch a
   file under `src/components/ui/`.**
3. Every component in 3.2: `PageShell`, `Section`, `Surface`, `Disclosure`,
   `EmptyState`, `Field`, `Loading`, `StateChip`, `Notice`, `ActionRow`,
   `EventTable`, `TaskLink`, `EnabledMark`, `Toggle`, `ThemeToggle`. Fifteen
   files.
4. The six rewrites in 3.3: `StatusChip`, `RiskBadge`, `ScoutBadge`, `Age`,
   `CopyLine`, `Banner`.

**A screen agent that finds a shared component missing STOPS and says so. It
does not write its own.** That rule is the whole reason this brief exists.

### 6.1 `src/App.tsx` - shell and nav

1. Wrap `<Routes>` in `<main id="main">`. There is no `<main>` landmark today.
2. Put the nav in a `max-w-6xl px-4` container - the WIDE one, and NOT the
   `max-w-3xl` of the narrow page bodies, which is what it was and what broke.
   `PageShell` has two widths now (3.2), so no single nav width lines up with
   every screen and the question is only which error to make. `max-w-6xl` is
   exact on Board and Run, the two screens looked at daily, and on a narrow
   screen it merely frames the content, which is a relationship a reader already
   understands. At 3xl the nav was NARROWER than the Board beneath it, and
   chrome inset from its own content reads as a mistake. Matching per route was
   the third candidate and is worse than both: the nav's left edge would jump
   every time you navigated. The rule under the nav stays full-bleed, so the
   line reaches both edges of the window while the nav itself sits in a page
   container. The argument is written out at `App.tsx:135-149`; do not
   re-derive it.
3. `flex flex-wrap items-center gap-x-4 gap-y-1` on the nav. Five items need
   about 425px at 375px today and there is no wrap, so the landing screen
   scrolls sideways.
4. Reorder the children to: `Board`, `Automation`, `Settings`, `Create task`
   button, `<Separator orientation="vertical" />`, `all workflows`. Move
   `ml-auto` off the button and onto the `Settings` link. The doc comment's
   "places on the left, one action on the right" then describes what the file
   does. `App.test.tsx:103` asserts the link texts in exactly this order and
   stays green.
5. Swap the three `<Link>` for `<NavLink>` with
   `className={({isActive}) => isActive ? 'text-foreground' : 'text-muted-foreground'}`
   and `aria-current="page"` when active. Nothing marks where you are today.
6. `Create task` becomes `<Button size="sm">`. It is the one action in the
   global chrome and it is currently an unstyled `<button>` among links. It must
   stay a `<button>` by role - `App.test.tsx` asserts that.
7. Do NOT add a skip link. `App.test.tsx:103` asserts the document contains
   exactly four links at that moment; a skip link makes it five.
8. Do not touch `basename`, the `Routes` list, or the doc comments on lines
   12-48.

### 6.2 `src/routes/Board.tsx` - Board

1. `PageShell width="wide"` (3.2 - the board is scanned across),
   `PageHeader title="Board" titleHidden`. There is no `h1` on the
   panel's landing screen today; it is sr-only because the nav already renders
   the word `Board` 40px above it with `aria-current="page"` (4.4).
2. **ONE strip inside `PageHeader`**: the lanes on the left, the two controls on
   the right via `ml-auto`. Not two objects, and not a card. It was a
   right-aligned button row over an empty half with a full-width card of lane
   lines under it, costing about 180px above the first column and more whenever
   a holder title wrapped. One strip is also the split the nav directly above
   already makes, between the places you can be and the things you can press.
   - The two were kept apart because a shared `flex` let an arbitrary-length
     holder title shove the buttons to a different x on every poll. Two things
     answer that now instead of the separation. **The holder title is gone** -
     it was printed again on the holder's own card in the Running column a few
     pixels below, so the board said one task's title twice on one screen, and
     being of arbitrary length it was also what made the strip an unpredictable
     height. The id stays, as a link, which is the half that gets you there. And
     `ml-auto` pins the cluster to the right edge whatever the left half does.
     A readout is now `code/mac 1/2` plus a two- or three-digit id and its width
     barely moves.
   - No `PanelCard` around it. A card would put a border and 12px of padding
     around a 32px row to say "these lines are a group", which is the whole of
     what the row's own position already says.
   - The lane readout is ONE element -
     `<span className="machine">{group}/{executor} {n}/{limit}</span>` - and the
     holder is the sibling elements beside it: `<TaskLink>` + `<StatusChip>`.
     Not a concatenated string, and not two spans for the readout either:
     `getNodeText` joins only an element's DIRECT text-node children, so
     splitting `code/mac` and `1/2` across two child spans leaves the parent
     holding whitespace and reds all three lane assertions.
   - **No `⚙️` / `🟢` lane glyph at all.** Revision 1 gave them
     `aria-hidden="true"` because the text beside them already said the same
     thing - which is the argument for deleting a glyph, not for hiding it from
     one reader while printing it for the other. Colour is the replacement
     signal: the readout takes `toneText.warn` when `holders.length >= limit`.
     A lane with room left is not news; a FULL one is the reason nothing else in
     that group is starting, `warn` is the role for degraded-rather-than-broken,
     and `>=` catches the over-budget `1/0` case in the same stroke. The
     fraction is still printed beside it, so the colour is emphasis on a fact
     the text already carries and never the sole carrier of one, which is what
     2.1 asks of a `warn`. (`⚙️` can still appear in this strip inside the
     holder's `StatusChip`, where it is the status vocabulary the bot also
     prints and not a lane mark.)
   - Control cluster: `<Toggle>` for scouts-only, and refresh as an ICON-ONLY
     `<Button variant="outline" size="sm">` carrying `aria-label="Refresh"`.
     The screen repolls on its own, so refresh is here for impatience rather
     than for correctness - the one control on the strip that can be skipped
     without missing anything - and a labelled button gave it the same weight as
     the filter beside it. Only the printed word goes; the accessible name
     stays. Deliberately NOT grouped with the toggle: one narrows what you are
     looking at and the other fetches it again.
   - `Board.test.tsx:34,42,65` match `/code\/mac 1\/2/` and `/ops\/cloud 1\/0/`
     inside one element. **Those three assertions are the pin** - see 7.2 D7 -
     and they stay byte-identical. The FILE is not frozen: no title, no glyph
     and `warn` at the limit are new behaviour and get new tests in a
     `describe('the top strip')` block beside them.
3. A column is `SectionLabel` (`h2`) plus `<ul className="space-y-2">`, and it
   is NOT a card. Column-to-column gap stays `gap-4`. Revision 1 made a column a
   `PanelCard` containing task `PanelCard`s - two identical drawings nested at
   the same rung of a three-rung ladder whose entire purpose is that nesting
   depth is readable, and on a phone, where the columns stack, an extra border
   and 12px of padding saying nothing the eyebrow above it does not. With the
   column card gone the task cards sit on `--ground`, where their rails read at
   full contrast. This is `Section boxed={false}`'s call site.
4. **`Needs you` is not a peer of `Closed`.** It gets the full width, above the
   other three, which then sit in one row of three below it. Nothing new
   renders, no new poll, no new count - the screen simply answers its stated
   job, "is anything waiting on me", in the first 200px of the viewport, with
   the rails on those cards as the only colour above the fold. Below `md` all
   four stack in the existing order.
5. The task `Card` becomes `PanelCard as="li"` inside a `<ul>`, with
   `tone` from `statusTone(task.status)`, overridden to `blocked` when
   `task.awaiting_owner` and to `bad` when `task.has_merge_error`. That rail is
   the signature: one glance down the stacked columns says where the trouble is.
   **And when `task.awaiting_owner`, the card also renders a
   `<StateChip label="waiting on you" tone="blocked" />`.** The `StatusChip`
   beside it prints the un-overridden status, so without this the rail is the
   sole carrier of the one fact the screen exists to deliver - see the rail
   table in 3.2.
6. Every state word on the card takes its colour from `toneText` per the 2.4
   table. `merge failed` moves from amber to `bad`; `waiting:` and
   `waiting on #N` move from amber to `running`; `parked` to `idle`; `cloud` to
   `running`; `gate refused` to `blocked`.
7. `EmptyState` for the four empty columns, with the four strings from 5.2.
8. `#{task.id}` becomes `<TaskLink>`; `task.kind` and `task.stage` get
   `className="machine"`.
9. Do not change `dispatchable`, `scouted`, `getBoard(20)`, the poll, or the
   `aria-pressed` on the scouts-only toggle - four tests read it.

### 6.3 `src/routes/Task.tsx` - Task card

This is the only screen where the owner does anything irreversible, and the
action row is currently the 16th thing on the page.

1. **The actions card sits directly under the header** (after the waiting
   mark, the merge failure, the gate refusal and the failure reason). In it, in
   order: the `conflict` notice, the `asked === false` notice, the `verifyNote`,
   the decisions row, then the queue row. Below the card: Plan and Risk, What
   the run did, Original request, Metadata, History, the Terminal. There is no
   separate queue section at the foot of the page. The verify note "sits above
   the button row rather than inside the Accept confirmation" - that stays
   true and stays.
2. **`Prose` gets real variants.** Today five different fields are five
   identical grey rectangles distinguished only by a 12px label.
   ```tsx
   function Prose({ label, text, tone, fold, action }: {
     label: string; text: string | null; tone?: Tone
     fold?: 'open' | 'closed'   // a Disclosure with "(N lines)"; undefined never folds
     action?: React.ReactNode   // a control on the heading line
   })
   ```
   - `Plan` -> `fold="closed"`, the same `Disclosure` as Risk and Original
     request, `PLAN (14 lines)` on the outside. `Edit plan and risk` is its
     `action`, on the heading line outside the trigger, so it is reachable with
     the plan shut.
   - `Risk` -> normal `Well`, open when the task carries flags.
   - `Merge failed` -> `tone="bad"`.
   - `Failure reason` -> `tone="bad"`.
   - `What the run did` and `Original request` -> normal `Well`, and no new
     prop. Revision 1 gave `Prose` a `defaultOpen` that would have been a no-op
     - `open` already initialises to `false` and the collapse only appears past
     40 lines - so one agent implements nothing and another wraps the whole
     field in `ui/collapsible`. The existing 40-line rule covers these two the
     same way it covers the rest.
   - Add `break-words` to the `<pre>`. It has `whitespace-pre-wrap` only, and
     an agent-authored plan is exactly where a worktree path lands.
   - The `show all N lines` button becomes `<Button variant="link" size="sm">`
     with `aria-expanded` and `aria-controls`.
   - Keep the "Agent-authored prose, rendered as TEXT" comment verbatim.
3. **`GateRefusal`** takes a new `taskId: number` prop (passed from line 440).
   Heading per 5.2; add a `<Link to={\`/t/${id}/run\`}>Override or waive on the
   run screen</Link>` under the unmet list. The panel grew that control and this
   block still sends the owner to a terminal. Use `Section tone="blocked"`.
4. **`PrepEdit`**: the two `<textarea>` become `<Textarea className="h-40" />`
   and `h-24`, inside `<Field label="Plan">` / `<Field label="Risk">`. Save and
   Cancel become `<Action>` in an `<ActionRow>`. The refusal becomes `<Notice>`.
   Add `spellCheck={false}` to both.
5. **The actions card** is one `PanelCard` with two rows, split by a hairline
   (`border-t`), and one `ActionInfo` at its top right.
   - **Row 1, this task**: every decision on ONE wrapped `<ActionRow>` of
     `<Action>`, all `size="default"` (36px), none full width. `Start` is the
     one go: it shows wherever `t.can_go || t.status === 'approved'`, and it
     approves if the task still waits on a go, then asks the Mac not to wait
     (the run-now route). There is no separate Go or Run now. Order: the
     primary decision first (`PRIMARY_DECISION`: Start, Accept, Retry - a
     property of the status), drawn `default`, except a `destructive` one,
     which keeps its outline (the paragraph under 3.1's button axis); then the
     `outline` ones (Skip, Retry, Run in cloud, Run on Mac, Shell); then the
     destructive ones (Accept); Stop last, pushed to the right end with
     `ml-auto`. At 375px the row wraps onto a second line, it never shrinks.
   - **Row 2, the queue**: muted `text-meta`, one wrapped line - a `Queue`
     label, the `daemonLine` readout, the press that applies (`Pause queue`
     while dispatching, `Resume queue` while held, both while the reading
     cannot say - `src/lib/hold.ts` `holdState`, which Health reads too), and a
     `Settings` link. The press carries the target state (`setHold(true)` /
     `setHold(false)`), never a toggle. The row is drawn even when the task
     offers no decision, so the card is never a blank surface; the hairline is
     drawn only when row 1 is.
   - **No sentence under or beside any button.** The `ActionInfo` popover
     ("What these buttons do") lists exactly the buttons the card draws, both
     rows, one line each, built from the same lists the rows render. The queue
     line says it affects every task, not just this one. Accept's line does not
     name the branch: its confirmation does, at the moment of the decision -
     `agent/7 → main (some-repo)`.
   - The executor switch reads `Run in cloud` (opens a confirmation, title
     `Run #{id} in the cloud?`, confirm label `Run in cloud`) and `Run on Mac`
     (fires on the press).
   - The header's two links read `Run` and `Evidence`.
6. **The `<dl>`** is rewritten in place with the grid from 4.6 - there is no
   `KeyValue` component; two call sites did not earn a file. `branch` and
   `worktree` pass a label to `CopyLine` (`"branch"`, `"worktree path"`).
   `t.stage`, `t.kind` get `machine`.
7. **History** becomes `<EventTable rows={events} dense />` inside its
   `Section`. `dense` because this IS one task's history: without it every row
   repeats the same task id down a whole column. The
   flex-row list has no columns and the same data is a real table on two other
   screens.
8. **Terminal**: leave `<Terminal>` mounted unconditionally as today; it now
   lands below the action row. Do not wrap it in a Collapsible - `Terminal.test.tsx`
   needs the container div mounted for xterm to attach.
9. `daemonLine` and `verifyLine` keep their exact returned strings except the
   changes in 5.2 (line 189, and the beat line, which now reads
   `Dispatching · last beat 5s ago` - whole seconds, then minutes, via
   `secondsLabel`) - and see 7.2, the first has a test.
10. Do not change `EDITABLE`, `RETRYABLE`, `STOPPABLE`, `perform`, any of the
    five polls, or the three `Confirm` payloads.

### 6.4 `src/routes/Run.tsx` - Run and gate

1. `PageShell width="wide"` (3.2 - the stage grid is a comparison).
   `PageHeader title="Run"` with
   `back={{to: \`/t/${id}\`, label: \`#${id}\`}}` and the run meta strip
   (`run_id`, `kind`, `executor`, `final stage`) all `machine`. Add a
   `nav` link to `/t/${id}/evidence` reading
   `Evidence - what each check measured`. The task card's header shortens the
   same door to `Evidence`, beside `Run`. Run and Evidence are siblings that
   never link to each other today.
   **The loading branch returns `<Loading />` and nothing else** - no shell, no
   header, no links. `App.test.tsx:103` counts every link in the document while
   standing on `/t/7/run`, and it passes only because this screen renders none
   until its data arrives. See 7.2 D1.
2. **Delete `OBLIGATION_TONE` and `DISPATCH_TONE`.** Both become
   `stateTone(state)` from `src/lib/tone.ts`. Keep the comment above
   `OBLIGATION_TONE` - the point it makes (an unrecognised state renders in the
   neutral tone WITH its own name, because item 5 refuses over exactly that) is
   still true and `stateTone`'s default is what keeps it true.
3. **Delete the local `Chip`** (line 53) and use `<StateChip>`.
4. **`PlanAgainstRecord`** becomes one `PanelCard` per stage. Inside each card:
   the stage name as a `machine` heading, then two labelled GROUPS -
   `SectionLabel as="span"` over `space-y-2`, no box - called `Dispatched` and
   `Obligations`. They are not `Well`s: a `DispatchCell` is a `Well` and it
   lives inside `Dispatched`, and 4.3 says a well never contains a well. One
   level of inset, and it is the cell that gets it, because the cell is what
   carries the state. Above `md` keep the three-column grid with `min-w-0` on
   each - SUPERSEDED by the fold, and left standing because this list is the
   record of what was decided: the card is now a full-width glance over a
   `Disclosure` holding the two groups two-up (`md:grid-cols-2`), and a stage
   that ran nothing folds nothing, because the one refusal this table makes on
   its own must not sit behind a chevron. Below `md` the labels are inline and
   always in the accessibility tree, never `hidden`. Today they are
   `hidden md:block`, so a phone gets three unlabelled blocks per row.
5. **`DispatchCell`** gets `tone={stateTone(dispatch.state)}` on its `Well`.
   `not in the manifest` / `not dispatched` become `StateChip tone="warn"`, not
   trailing amber text.
6. **`GateChecklist`**: `Section title="The gate" tone={gate.ok ? 'good' : 'bad'}`.
   The `✓` and `✗` glyphs get `aria-hidden="true"` plus a new `sr-only` word -
   `passed`, `failed`. The `·` glyph gets `aria-hidden="true"` and NOTHING
   ELSE: the row already renders a visible `not reached` at line 399, which is
   its label, and adding an sr-only copy makes `getAllByText('not reached')`
   return 10 where `Run.test.tsx:192` asserts 5. Point the `·` at the existing
   span with `aria-labelledby` if you want the association explicit.
   The first-false row keeps its highlight; it becomes `bg-st-bad/15` (see 7.2 -
   `Run.test.tsx:190` reads the className). Copy per 5.2.
7. **`UnmetRow`**: delete the `title` attribute on the disabled Override/Waive
   buttons and render nothing in its place - a title is unreachable on touch and
   never read on a disabled control, which is the whole set of cases it was used
   for, and the rewritten sentence at 300 already names both controls and the
   state. Do not add a second sentence beside it.
   The reason `Field` moves into a `<form onSubmit>` so Enter submits; today it
   sits in an `<li>` and Enter does nothing.
8. **`AttemptColumn`**: three labelled groups inside one `PanelCard`, separated
   by `<Separator />`, not by 8px. `same tree as the previous attempt` lifts out
   of the wrapping line into a `StateChip tone="warn"` at the TOP of the column,
   and the column takes `tone="warn"`. It is the one fact the screen exists to
   surface and it is currently the least prominent thing in the box.
9. `measuredLines`, `treeOf`, `stageRows`, `previousAttemptOfSameStage`,
   `EXIT_STATE`, `EXIT_LABEL`, `EXITABLE` and all three polls are untouched.
10. Every count and id gets `machine`. `Findings.tsx` is not yours - see 6.13.

### 6.5 `src/routes/Automation.tsx` - Automation

1. `PageShell` + `PageHeader title="Automation"`. `Reddit`'s own heading stays
   `h2` (`Automation.test.tsx:126` asserts exactly one `h1` on this screen), and
   its two inner headings drop from `h2` to `h3`.
2. Keep `aria-labelledby="reddit-card"` on the section - the tests scope to it
   and the comment explains why.
3. `PauseResume`: buttons become `<Action>` with the new labels and notes from
   5.2. `error` becomes `<Notice>`. **See 7.2 - seven test assertions read
   `Pause` / `Resume` by name.**
4. `CreateRoundSchedule`: it is a form, not an empty state, so it becomes a
   `PanelCard` and loses the dashed border. Two `Field`s; the cron `Field` gets
   the `help` popover carrying the syntax rule. Delete the paragraph at 188, and
   compress 210 and 220 per 5.2. `Create it, paused` stays exactly.
5. `RoundSummary`: `PanelCard` with `tone={statusTone(task.status)}`. Keep
   `whitespace-pre-wrap break-words` and its comment - that comment records why
   this particular field needs it.
6. The schedule row becomes a `PanelCard` with
   `tone={s.enabled ? 'good' : 'idle'}`, `<EnabledMark>`, `machine` cron, and
   `last run` per 5.2.
7. `RunNow`: the button is relabelled `Queue a round` and its helper shortened.
   **See 7.2 - four test assertions read `Run now` by name.** The refusal
   becomes `<Notice tone="bad">` (it is amber-on-amber today).
8. `Loading` for the two `loading…` lines, `EmptyState` for the last-round
   absence.
9. Do not touch `KIND`, `ROUND_TITLE`, `CLOSED_LIMIT`, `DEFAULT_CRON`,
   `mintsRounds`, `latestRound`, the three polls, or the `navigate` on success.
10. Do NOT filter the Reddit row out of the Schedules table below. That is an
    information-architecture change, not a design one, and `Schedules.test.tsx`
    renders that component alone where a silently missing row is worse than a
    duplicated one. Do not add an explanatory line under the table either -
    revision 1 wanted `The Reddit round's schedule is on the card above.`, which
    is copy compensating for information architecture. The duplicated row is a
    schedule, in a table of schedules, and it needs no apology.

### 6.6 `src/routes/Schedules.tsx` - Schedules

1. `Schedules` keeps its `h2` title; `New schedule` and `Existing` drop to `h3`.
   **No `PageShell`** - it is composed under Automation's, and nesting two
   gives a narrower double-padded body. Delete the `mx-auto max-w-3xl p-4` at
   190 and emit nothing in its place; the sections are spaced by `space-y-6`.
2. **Put `Existing` above `New schedule`.** The screen answers "what does the
   Mac do on its own", and the answer is the list, currently below a
   seven-field form the owner fills in a handful of times a year.
   Do **NOT** wrap the form in a Collapsible - `Schedules.test.tsx` fills its
   fields without opening anything, and a closed collapsible removes them from
   the DOM.
3. `NewScheduleForm` -> `PanelCard as="form"`. Every label becomes `<Field>`
   keeping the exact label text. The `<textarea>` at 166 becomes `<Textarea>`.
   The cron `Field` gets the `help` popover and loses the line at 155.
4. `KindAndRepo`'s two hand-styled `<select>` become
   `Select/SelectTrigger/SelectValue/SelectContent/SelectItem`. They are 28px
   tall today against every `Input`'s 36px because the class string was copied
   and has drifted. **Careful**: `Schedules.test.tsx:70` does
   `fireEvent.change(getByLabelText(/^kind$/i), {target:{value:'api'}})`, which
   a Radix `Select` does not answer. **Keep the native `<select>`** and give it
   `ui/input`'s exact class string plus `h-9` - use the primitive's classes, not
   the primitive. Named here so nobody discovers it the hard way.
5. `enabled` becomes `<Switch>` with a `<Label>`. It is a state toggle, not a
   form checkbox, and today it renders as the OS accent blue - a colour that
   appears nowhere else in the app, on the boolean that decides whether a cron
   starts posting.
6. `ScheduleRow` -> `<TableRow>` from `ui/table`, with a real `<thead>` and
   `scope="col"` on all five `<th>`; the empty action header gets
   `<span className="sr-only">actions</span>`. The row's toggle is
   `<Button variant="outline" size="xs">`. `<EnabledMark>` for the glyph.
   `machine` on cron and `mints`.
7. Copy per 5.2. **See 7.2** - `turn off` has a test. `No schedules yet.` is
   unchanged in revision 2, so its assertion stays as it is. The two select
   placeholders have NO test - I grepped `Schedules.test.tsx` for `choose one`
   and `this kind's own repo` and neither appears. Revision 1 said they did;
   a false trap costs an agent a careful hour.
8. `spellCheck={false} autoCorrect="off" autoCapitalize="off"` on the name and
   cron inputs. A cron comes back underlined as a misspelling today.
9. Do not touch `isScout`, the two polls, or the row filter.

### 6.7 `src/routes/Scouts.tsx` - Scouts

Same shape as 6.6, applied to this file.

1. `h2` title kept, `New scout` and `Existing` to `h3`, and **no `PageShell`**
   for the reason in 6.6.1. Delete the `mx-auto max-w-3xl p-4` at 255.
2. `Existing` above `New scout`. No Collapsible, for the same reason.
3. Both `<textarea>` (96, 227) become `<Textarea>` with `className="font-mono
   text-eyebrow"` and `spellCheck={false}` - a JSON payload comes back
   red-underlined today.
4. `enabled` -> `<Switch>`. `ScoutEditor`'s form -> `Well` inside the row's
   `PanelCard`. Every label -> `<Field>` with the exact same label text
   (`cron`, `parameters`, `name` - five tests read them).
5. `ScoutRow` -> `PanelCard as="li"` with NO tone - an enabled cron has not
   passed anything and a paused one has not failed, so neither is `good` (see
   the rail table in 3.2). `<EnabledMark>` carries the state, `machine` on cron
   and params. The three `h-6 px-2 text-xs`
   overrides become `size="xs"`.
6. `said` moves to `src/lib/said.ts`; import it.
7. Copy per 5.2, including the parameter-count error at line 41. **See 7.2** -
   `edit` and `turn off` have tests. `No scouts yet.` is unchanged in revision 2
   and its assertion stays as it is.

### 6.8 `src/routes/Settings.tsx` - Settings

1. One page container: `<PageShell>` owning the width and padding, with
   `<PageHeader title="Settings" />`. The composed screens stop declaring their
   own `mx-auto max-w-3xl p-4` - that is what makes page, screen and section
   three levels of tree drawn at two levels of emphasis.
2. **Swap the order: `<Health />` first, `<LedgerPeek />` second.** This screen
   is what you open when something is off, and the first question is whether the
   daemon is beating, not what the last five events were. `App.test.tsx:122-123`
   and `Settings.test.tsx:60-61` assert both headings exist and not their order.
3. `space-y-8` on the wrapper holding the two composed screens, `space-y-6`
   between sections inside them. Today both are 16px. It must be `space-y-*`
   and not `gap-*`: `PageShell` is a block container and `gap-8` on it produces
   0px (4.1).
4. `LedgerPeek` emits no `PageShell` (6.8.1 owns the frame). It becomes
   `Section title="Ledger"` with
   `action={<Button variant="link" size="sm">Show all</Button>}` and
   `<EventTable rows={rows} dense />`.
5. Add a `<Section title="Panel">` at the very BOTTOM, below Maintenance,
   containing `<ThemeToggle />` and nothing else. It goes last because one
   preference must not rename the screen.
6. Keep the `DialogContent className="max-h-[85vh] max-w-4xl overflow-y-auto"`
   exactly - `Settings.test.tsx` reaches into that dialog by role.
7. Do NOT rename Settings to Health. That is a route change, it needs
   `panel/api/main.py` edited in the same commit, and `App.test.tsx:91` asserts
   the link href.

### 6.9 `src/routes/Health.tsx` - Health

Health is already the reference implementation - it is the one screen where
every section is wrapped in a surface. The work here is mostly adopting the
shared components, not inventing.

1. Keep `<h2>Health</h2>` and emit no `PageShell` - Health is composed inside
   Settings' (6.8.1). Delete the `mx-auto max-w-3xl p-4` wrappers at 334 and
   339. Drop the six section headings (202, 257, 345, 381, 399, 410) from `h2`
   to `h3` and route them through `<Section>`.
2. `Disk` -> the key/value grid from 4.6, written in place; delete its
   hand-rolled `w-24` label column. There is no `KeyValue` component.
   `Bytes` gets a non-breaking space before the unit and `machine`, so
   "1.4 GB" cannot break across a line.
3. `ExpiresIn` -> `<time dateTime={iso}>` with `toneText.bad` when overdue,
   `text-muted-foreground` otherwise.
4. `DaemonRefusal` -> `Section tone` from the state: `good` when dispatching,
   `warn` when held, `bad` when refusing. The `state/tick.hold` path stays
   `machine`.
5. The `terminal offline` block (361) -> `<Notice tone="bad">`; the launchctl
   command gets `machine`.
6. `Locks` -> `ui/table` with `scope="col"` on all five `<th>`, wrapped in
   `overflow-x-auto`, resource cell `machine`, `#{task_id}` -> `<TaskLink>`.
7. `QueueHold` and `Maintenance` message lines -> `<Notice tone="idle">` (they
   are confirmations, not refusals) except the two failure branches, which are
   `tone="bad"`. `said` from `src/lib/said.ts`.
8. Buttons -> `<Action>` in an `<ActionRow>`, `variant="outline"` throughout,
   including the queue press - there is no `warning` variant at all (3.1). The
   queue press is the one that applies: `Pause queue` while dispatching,
   `Resume queue` while held, both while the reading cannot say, because a
   failing read is when a pause is wanted most (`holdState`, the same rule and
   the same names as the task card). Each
   keeps its `note` beside it here.
9. `task id` `<Input>` keeps its label text exactly and gains
   `inputMode="numeric" pattern="[0-9]*" autoComplete="off"`.
10. Do NOT add the two `notifications_*` fields to the Daemon card in this pass.
    They arrive on every health poll and are rendered nowhere, which is a real
    gap - but it is new information on screen, not a restyle. Note it and move on.
11. Do not touch `beatIso`, `pausedForQuota`, the three polls, the two `Confirm`
    payloads, or the `QueueHold` placement outside the `{h && …}` block - it
    keeps the receipt of a press on screen through a health read that fails
    afterwards.

### 6.10 `src/routes/Evidence.tsx` - Evidence

1. `PageShell` + `PageHeader title="Evidence"` with
   `back={{to:\`/t/${id}\`, label:\`← #${id}\`}}`, the run id in the meta strip
   as `machine`, and a `nav` link to `/t/${id}/run` reading
   `Run - the gate, the dispatches, the findings` (the task card's header
   shortens it to `Run`). Unconditional, for the reason `Task.tsx:417` gives.
   As on Run, the loading branch returns `<Loading />` alone - no shell, no
   header, no links (7.2 D1).
2. **Delete `STATE_TONE`** (line 15) and use `stateTone` from `src/lib/tone.ts`.
   This is the map that disagreed with `Run.tsx` about `overridden`.
3. `Group` -> `PanelCard as="li" tone={stateTone(head.state)}`. Its disclosure
   button gets `aria-expanded` and `aria-controls`; keep the visible
   `hide files` / `show files` text - it says something `aria-expanded` does not.
4. `Report` colours from `toneText`. `executed` / `failed` / `skipped` counts
   get `machine` - that is the column an owner scans down for a non-zero and it
   jitters row to row today.
5. `Runs` -> `<Toggle>` per run button. `an earlier attempt, not the current run`
   becomes `StateChip tone="warn"`.
6. `<CopyLine value={a.ref} label={a.artifact_kind ?? 'file'} />`. **See 7.2** -
   `Evidence.test.tsx:94` asserts the accessible name is exactly `copy`.
7. `EmptyState` for "No checks recorded". `Loading` for the loading line.
8. Do NOT move the run selection into a search param. It is a behaviour change
   and `/events`-style routing is frozen.
9. Keep the "THE HONEST PART" comment and the source-machine paragraph.

### 6.11 `src/routes/Events.tsx` - Events ledger

1. This renders inside a Dialog, so no `PageShell` and no `h1`. Wrap the body in
   a plain `div className="space-y-3"`.
2. The five `FilterInput` + the task id field -> `<Field>` with the exact same
   label text (`type`, `run`, `stage`, `agent`, `actor`, `task id`) - six test
   assertions read them - and `<Input className="w-28">`. Add
   `spellCheck={false} autoCorrect="off" autoCapitalize="off" autoComplete="off"`
   to all six, and `inputMode="numeric" pattern="[0-9]*"` on task id.
3. The table -> `<EventTable rows={rows} />`. It has no `<thead>` at all today,
   so five unlabelled columns end in free-form prose of any length.
4. `clear filters` / `load more` -> `<Button variant="link" size="sm">` with the
   capitalised labels from 5.2. **See 7.2** - both have tests.
5. `EventLabel` stays exported and unchanged - `Task.tsx` and `Settings.tsx`
   both import it, and its doc comment explains the null-arrow rule.
6. Do not touch `FILTER_FIELDS`, `getFilteredEvents`, the keyset paging, or the
   dependency array on the poll (its comment explains why it is spread).

### 6.12 `src/components/CreateTask.tsx` - Create task dialog

1. Keep `DialogContent className="max-h-[85vh] max-w-2xl overflow-y-auto"`.
2. `Choices` -> `<Toggle>` per option inside a `<fieldset>` with
   `<SectionLabel as="legend">`. The fieldset is the grouping; check the legend
   is naming the group and not restating the toggle labels under it before you
   draw it. Keep `aria-pressed` and the picked-clears
   behaviour, and keep the doc comment - both are what the tests read.
3. The repo/kind pair buttons (209) -> the same `<Toggle>`. Their accessible
   name must stay `{kind} {repo}` in that order - `CreateTask.test.tsx` matches
   `/web.*some-repo/` and `/api.*other-repo/`.
4. The draft `<textarea>` (171) -> `<Textarea className="h-40 font-mono">`
   inside `<Field label="What needs doing">`. `App.test.tsx:115` does
   `getByText('What needs doing')`, so that string must remain a rendered text
   node - `Field` renders it in a `<Label>`, which satisfies it.
5. `depends on` `<input>` -> `<Input>` keeping `aria-label="depends on"`
   exactly, plus `inputMode="numeric" pattern="[0-9]*"`.
6. The registry-empty paragraph (199) -> `<EmptyState>`; the loading branch ->
   `<Loading level="block" what="Waiting for the registry" />`.
7. The refusal (273) -> `<Notice tone="bad">`.
8. Submit -> `<Action label="Queue it" note="Prep drafts a plan, then it waits
   for your Go." type="submit" />`. **Keep it `disabled` when not ready** -
   `CreateTask.test.tsx:147,166` assert `toBeDisabled()`. Add
   `aria-describedby` pointing at a small always-rendered line naming what is
   still missing (`split === null` and `chosen === null` are distinct
   conditions and each gets its own sentence), so a keyboard user is not left
   with a form that simply ends.
9. Copy per 5.2 for lines 201, 202, 234, 240, 264, 285.
10. Do not touch `splitDraft`, `pairs`, `submit`'s omit-when-unset rule, or the
    `navigate` on success.

### 6.13 `src/components/Findings.tsx`, `Confirm.tsx`, `Terminal.tsx`

**`Findings.tsx`**

1. Delete `TONE` and `NEUTRAL`; severities map to tones per 2.4
   (`blocker`->`bad`, `should-fix`->`warn`, `nit`->`idle`, unknown->`idle`).
   Keep the comment explaining that an unrecognised severity renders WITH its
   own text. **See 7.2 - `Findings.test.tsx:76-78` reads the className.**
2. `Row` -> `PanelCard as="li" tone={severityTone}` with the rail. The severity
   pill -> `<StateChip>`. `L{line}` and `whole file` get `machine`.
3. `from a superseded attempt` -> `StateChip tone="idle"`.
4. `Group`'s `h3` stays an `h3`. The file path gets `machine` and
   `toneText.bad` when the group's worst is a blocker.
5. The "No findings on this run." branch -> `<EmptyState>`, string unchanged
   (`Findings.test.tsx:100` matches it exactly).
6. Keep `RANK`, `rankOf`, `severityCount` and the doc comments.

**`Confirm.tsx`**

1. Wrap the typed-confirmation `Input` in a `<form onSubmit>` with the confirm
   button as `type="submit"`, so Enter works. The field is `autoFocus`ed
   specifically so the owner can type immediately, and Enter does nothing today.
2. The label -> `<Field>`; keep the exact text `Type <typed> to confirm` -
   `Health.test.tsx:190` matches `/type 7 to confirm/i`.
3. `DialogDescription` keeps `whitespace-pre-wrap` and gains `break-words`.
4. Confirm button variant: `destructive` when `typed !== undefined`, `default`
   otherwise. Cancel stays `ghost`.
5. Keep the doc comment about what a typed confirmation is for.

**`Terminal.tsx`**

1. Header -> `SectionLabel` + a right-aligned status cluster.
   `you have the keyboard` -> `toneText.good`, `another viewer took the
   keyboard` -> `toneText.warn`, `read only` -> `text-muted-foreground`,
   `disconnected` / `connecting` -> `<Notice tone="bad">` and `<Loading
   level="block" what="connecting" />`. The exact phrases stay - twelve
   assertions in `Terminal.test.tsx` match them.
2. `Release` -> `Release keyboard`, so the two states of one control read as a
   pair. `Claim keyboard` unchanged.
3. The terminal box: `h-80` -> `h-64`, `rounded-md border border-border bg-black
   p-1`. It keeps its black - a terminal is black - but it becomes a level in
   the ladder rather than the only filled block in the app.
4. Do not wrap it in a Collapsible and do not conditionally unmount the
   container div; xterm attaches to it on mount.
5. `TerminalKeys` is already correct - `Button size="sm" variant="outline"` with
   `aria-label`. Leave it alone apart from swapping `text-xs` for `text-eyebrow`.

---

## 7. What not to change

### 7.1 Frozen outright

- **Behaviour.** No new conditions on what renders, no new validation, no
  changed transitions. A restyle does not decide what a button does.
- **Polling.** No new `usePoll` calls, no changed dependency arrays, no changed
  intervals. In particular: do not add a `getHealth` poll to the Board, however
  good the argument for a terminal-offline banner there is.
- **`src/api.ts`.** No new endpoints, no changed signatures, no changed
  argument counts. `getFilteredEvents`'s three-argument shape is read by tests.
- **Route paths and `Routes` in `App.tsx`.** Six routes, unchanged.
- **`panel/api/main.py`'s SPA enumeration.** `/automation` and `/settings` stay.
  `panel/tests/test_spa_routes.py` reads both files and fails either way round.
  Renaming Settings to Health, adding `/events` or `/health` as routes, and
  putting Evidence's run picker in a search param are all out of scope for that
  reason.
- **Accessible names and label text that tests read.** Listed in 7.2.
- **`aria-pressed` on every toggle** - four test files read it, and the comment
  at `CreateTask.tsx:44` argues colour alone must not carry state.
- **`aria-labelledby="reddit-card"`** on Automation's Reddit section.
- **The doc comments.** They are load-bearing and deliberate. Keep every comment
  whose subject survives your change; where your change makes a claim false,
  UPDATE the claim - do not delete the comment and do not leave it lying. Two
  comments become false by design and must be rewritten rather than removed:
  `Task.tsx:83`'s "needs you at a terminal" framing, and `index.css`'s note
  about the light palette.
- **The eight StatusChip glyphs and their comment.** Copied from `telegram.py`
  on purpose so chat and panel agree.
- **Everything is rendered as TEXT.** No `dangerouslySetInnerHTML`, no markdown
  renderer, no sanitiser, anywhere. Five comments say so; they are right.

### 7.2 The traps - where a restyle breaks a test or a behaviour

These are real. Every one was checked in the test file.

**A. Tests that read a class name.** These break the moment a raw palette colour
becomes a token, and they are the only sanctioned test edits in the whole pass.

| test | asserts | do |
|---|---|---|
| `Findings.test.tsx:76` | `getByText('blocker').className` contains `red` | change to `toContain('st-bad')` |
| `Findings.test.tsx:77` | contains `amber` | `toContain('st-warn')` |
| `Findings.test.tsx:78` | contains `zinc` | `toContain('st-idle')` |
| `Run.test.tsx:190` | the first-false `li` className contains `rose` | `toContain('st-bad')`. Note the assertion is a substring test, so it passes whether or not the tint actually compiles - the highlight must be `bg-st-bad/15`, and `/15` is what makes it visible |

**B. Tests that read a lowercase button name.** The sentence-case rule breaks
each of these. Ship the label change and the test edit in the same commit or
ship neither.

| test | name asserted | new name |
|---|---|---|
| `Board.test.tsx:202,212,213,223` | `/scouts only/` (case-sensitive) | `/scouts only/i` |
| `Schedules.test.tsx:52,114` | `'turn off'` | `'Turn off'` |
| `Scouts.test.tsx:89` | `'turn off'` | `'Turn off'` |
| `Scouts.test.tsx:54,138` | `'edit'` | `'Edit'` |
| `Events.test.tsx:48,50` | `'clear filters'` | `'Clear filters'` |
| `Settings.test.tsx:104,117` | `'load more'` | `'Load more'` |
| `Evidence.test.tsx:94` | `'copy'` | `/^copy/` (CopyLine now takes a label) |

**C. Tests that read a copy string being rewritten.**

| test | asserts | new assertion |
|---|---|---|
| `Health.test.tsx:100` | `/never - no daemon has beaten here/` | `/never - no daemon has checked in/` |
| `Task.test.tsx:264` | `/no daemon has ever beaten/` | `/no daemon has ever checked in/` |
| `Schedules.test.tsx:46` | `'No schedules yet.'` exact | unchanged - revision 2 keeps that string |
| `Scouts.test.tsx:83` | `'No scouts yet.'` exact | unchanged - revision 2 keeps that string |
| `Automation.test.tsx:201` | `/only sets how often the pipeline WAKES UP/` | `/how often a round starts, not how much it posts/` |
| `Automation.test.tsx:179` | `/Nothing is posted until you press Resume/` | DELETE the assertion. Line 227 is cut, not rewritten - the submit under it already reads `Create it, paused`. This is the one assertion in the pass that is removed rather than updated, and it is removed because the sentence it guards is gone |
| `Automation.test.tsx:244` | `/Resume starts it running on this cron/` | `/Nothing posts while this is off/` |
| `Automation.test.tsx:256` | `/A round already running on the Mac finishes/` | `/A round already running finishes/` - still matches after the first sentence is cut |
| `Automation.test.tsx:139,140,232,246,266,279` | `'Pause'` / `'Resume'` by name | `'Turn off'` / `'Turn on'` |
| `Automation.test.tsx:352,364,384,394` | `'Run now'` by name | `'Queue a round'` |
| `Automation.test.tsx:374` | `/this does not start the Mac/` | `/waits for your Go on the task card/` |
| `Run.test.tsx:257` | `/no owner exit for an obligation that is/` | `/override and waive do not apply to a/` |
| `Health.test.tsx:93` | `/Resume it below/` | unchanged - the shortened line at Health 112 KEEPS the words "Resume it below" for exactly this reason |
| `Health.test.tsx:175` | `/reset-workflow is not here on purpose/` | unchanged - the shortened paragraph keeps that opening clause |

Before deleting Health 207, grep `Health.test.tsx` for `A pause on STARTING` and
for `the button that ends one task's run is Stop`. If either is asserted, keep
the sentence and shorten it to `Anything already running finishes.` instead -
a deleted assertion is a last resort and 179 above is the only one this pass
spends.

`Task.test.tsx` uses `press(/^Start/)` for the TASK CARD's Start, which merged
the card's Go and Run now. Automation's `Run now` is a different button and
became `Queue a round`.

**D. Traps that are not tests.**

1. **`getAllByRole('link')` in `App.test.tsx:103`** asserts the document holds
   exactly four links at `/t/7/run`, and it counts EVERY link in the document,
   including ones a route component renders. It passes today only because Run
   returns `loading…` synchronously before any of its own links exist. So: a
   skip link in App's chrome breaks it, and so does hoisting `PageShell` /
   `PageHeader` above the loading early-return, which 6.4.1 and 6.10.1 both
   invite by adding a back link and a sibling nav link. **The rule: on Run and
   on Evidence the header renders only after data arrives. The loading branch
   returns `<Loading />` alone - no shell, no header, no links.**
2. **Radix `Select` does not answer `fireEvent.change`.** `Schedules.test.tsx:70`
   and `:81` change the kind and title by label. Keep the native `<select>` in
   `KindAndRepo` and only give it the primitive's class string. This is the one
   place the "use the installed primitive" rule does not apply.
3. **A closed `Collapsible` removes its children from the DOM.**
   `Schedules.test.tsx` and `Scouts.test.tsx` fill the create forms without
   opening anything. Reorder those sections; do not collapse them.
4. **Disabled submits stay disabled.** `CreateTask.test.tsx:147,166`,
   `Schedules.test.tsx:63`, `Scouts.test.tsx:165`, `Run.test.tsx:239,251,259`
   all assert `toBeDisabled()`. The a11y complaint is real; answer it with an
   always-rendered `aria-describedby` line, not by enabling the button.
5. **`Terminal`'s container div must stay mounted.** xterm attaches to the ref
   on mount and `Terminal.test.tsx` drives real frames through it.
6. **`Health.test.tsx:181` and `Settings.test.tsx:87`**: there must be exactly
   ONE `task id` label reachable on the Settings screen. `LedgerPeek`
   deliberately has no task-id field for that reason. Do not add one.
7. **`Board.test.tsx:34,42,65`** match the lane strings `/code\/mac 1\/2/` and
   `/ops\/cloud 1\/0/`. `getNodeText` reads only an element's direct text-node
   children, so the whole readout must be direct text inside ONE element:
   `<span className="machine">{group}/{executor} {n}/{limit}</span>`. Only the
   holder - `TaskLink`, `StatusChip` - goes in sibling elements.
   **The pin is those three assertions, not the file.** They are not a
   sanctioned edit and must survive byte-identical; the strip's new behaviour in
   6.2.2 - no holder title, no lane glyph, `warn` on a full lane - is new
   behaviour and is tested in its own `describe` block beside them.
8. **`Automation.test.tsx:126` and `App.test.tsx:154`** assert exactly one `h1`
   on `/settings` and `/automation`. `Health`, `Schedules`, `Scouts`, `Reddit`
   and `LedgerPeek` keep their `h2` titles; only their inner sections move to
   `h3`.
9. **`CreateTask.test.tsx:90,160`** match a pair button by `/{kind}.*{repo}/`.
   Keep kind before repo inside the button.
10. **Tailwind opacity modifiers do not work today** because no colour in
    `tailwind.config.js` carries `<alpha-value>`. Every tint in this spec
    depends on adding it. Two different symptoms, two different causes:
    a tint rendering as a SOLID means `<alpha-value>` is missing; a tint
    rendering as NOTHING AT ALL means the opacity is not a multiple of five and
    Tailwind emitted no rule. Revision 1 wrote `/12` in five places and every
    one of them would have been invisible.
11. **`empty.tsx` draws no border** - it sets `border-dashed` with no border
    width. If you use it anyway you get an invisible box.
12. **`text-lg` is not in the new scale.** NINE call sites in app files use it
    for titles - `Settings.tsx:110`, `Health.tsx:339`, `Schedules.tsx:196`,
    `Task.tsx:411`, `Automation.tsx:317,449`, `Run.tsx:653`, `Scouts.tsx:264`,
    `Evidence.tsx:178` - and they all become `text-title` (20px). The tenth is
    `ui/dialog.tsx:89`'s `DialogTitle`, which belongs to 6.0 and to no screen
    brief. (`ui/empty.tsx:65` is the eleventh and it does not matter: `empty.tsx`
    is unused.) Do not leave one behind - it will be the only 18px on the site.
13. **`text-[11px]` is below the 12px floor.** Two sites, `Run.tsx:125` and
    `Run.tsx:129`, both in `DispatchCell`. Both become `text-eyebrow`.

### 7.3 Order of work

Two waves, and the boundary is not a suggestion.

1. **6.0, one agent, alone.** Tokens, config, `index.html`, the two `lib` files,
   the three primitive edits plus `ui/dialog.tsx`'s title, the fourteen shared
   components, the six atom rewrites. Nothing else may be in flight.
2. **6.1 through 6.13, thirteen agents in parallel**, after 6.0 has landed. A
   screen agent that finds a shared component missing stops and says so; it does
   not hand-roll the one it needed, which is how the panel got here.

### 7.4 What was dropped from the audits, and why

| asked for | by | ruling |
|---|---|---|
| Rename Settings to Health, move the route | ia | Dropped. Route + `main.py` enumeration + `App.test.tsx` href are frozen. |
| Filter `ops:reddit` out of the Schedules table | ia | Dropped. Changes what data renders, and `Schedules.test.tsx` renders that component alone. Answered with one sentence under the table instead. |
| Terminal-offline banner on the Board | ia | Dropped. It needs a new `getHealth` poll on that screen. It is the best finding in the set; raise it as its own task. |
| Surface `notifications_undelivered` on Health | ia | Dropped. New information on screen, not a restyle. |
| Skip link in the App chrome | a11y | Dropped. `App.test.tsx:103` asserts the document holds exactly four links. |
| Enable disabled submits, validate on press | a11y | Dropped as written. Seven `toBeDisabled()` assertions. Answered with `aria-describedby`. |
| Put Skip behind a Confirm | a11y | Dropped. Behaviour change. |
| Evidence run + ledger filters into search params | a11y | Dropped. Route and behaviour change. |
| Use `ui/tooltip` for the disabled exit buttons | components | Dropped. A tooltip is unreachable on touch and never read on a disabled control - which is every case. Render the sentence instead. |
| Use `ui/checkbox` for `enabled` | components | Dropped in favour of `ui/switch`. It is a state toggle, not a form field, and the components audit says so itself. |
| Use `ui/empty` for empty states | structure, components | Dropped. It draws no border, and its `md:p-12` is a landing page. `EmptyState` replaces it. |
| Pin the task action row directly under the header | structure | Overruled in favour of ia's placement: after the last `Prose`. The plan is the argument for the decision and must be read first; only the reference material moves below. |
| Do not extract `KeyValue` (only two call sites) | components | **Upheld in revision 2.** The overrule appealed to this document rather than to the code. Two users do not pay for a file. It is a stated pattern in 4.6 and each screen writes it once. |
| Collapse the create forms into `Collapsible` | ia | Dropped. Breaks two test files. The reorder alone gets the benefit. |

### 7.5 Revision 2 - what the three critics changed, and what they did not

**Ambiguity.** All fourteen blocking items accepted. The four silent renderers
were the worst of them and all four were confirmed by compiling against the
installed Tailwind 3.4.19 rather than from memory: `/12` emits no rule (2.5,
7.2.10); a second `cva` axis does not unset `defaultVariants` (3.1); Tailwind
compiles `data-[pressed]:` to `[data-pressed]`, which nothing sets, while
`aria-pressed:` compiles to `[aria-pressed="true"]`, which the component does
set (3.2 `Toggle`). Its three non-blocking notes are also taken: `EventTable`'s
column heads are sentence case (5.1), Task's history passes `dense` (6.3.7),
and the Board's appended `✓` is explicitly protected rather than outlawed
(3.2 `Toggle`). Its false-trap catch is corrected in 6.6.7 - the two select
placeholders have no tests, and I re-grepped to confirm.

**Contrast.** Every number it computed was reproduced and every triplet moved.
The light ladder is widened (`--ground` 93%, `--well` 88%, `--border` 84%), the
five light status hues are darkened, `--subtle-foreground` is lifted in both
themes, dark `running` and `blocked` are split by lightness (56% / 84%) and
dark `good` moves to 58%. Tints are `/15` and chip borders `/70`. Two of its
findings were answered structurally rather than by a triplet, because arithmetic
said no triplet exists: light `bad` vs `warn` is 2.2 dE2000 under deuteranopia
at every value that keeps both above 4.5:1 and keeps warn amber, so 2.1 makes a
word and a glyph mandatory on both; and the Board's `awaiting_owner` rail now
has a `waiting on you` chip beside it (6.2.5) rather than being the sole
carrier. Its `toneTint`-on-`Well` finding and restraint's `toneTint`-off-
`PanelCard` finding are answered together by one rule: the tint replaces
`bg-well` rather than sitting on it, and never touches a card (3.2 `Surface`).
Its provenance recolour is moot - the hue is gone.

**Restraint.** Eleven of twelve accepted. `KeyValue`, `--accent-provenance`,
the `warning` button variant, `PageShell`'s `width` prop, `Loading`'s spinner,
`EmptyState`'s `action`, `StateChip`'s `bare`, `TaskLink`'s status colour,
`Age`'s `title`, the Board's column cards, the well-inside-a-well on Run and the
duplicated Run sentence are all cut, and every brief that referenced them is
rewritten. Its rail argument is taken further than it asked: `idle` draws no
left border at all and the rail goes to 3px, and `Needs you` takes the full
width above the other three columns (6.2.4). Its copy trims are applied in 5.2,
including the amendment to 5.1 rule 7 that generated four of them.

**Rejected: cut the theme control** (restraint 2). Decision 8 is the owner's
requirement in the brief that produced this document - three states, default
system, persisted, applied before first paint, control on Settings. A
media-query-only palette cannot answer "light, now, on a dark-set phone", which
is the case the control exists for. Kept whole, and 3.2 says so at the file.

Two things restraint raised that are answered differently than it asked. The
`Prose emphasis="primary"` weight change is dropped, but the prop stays - it is
what puts the Plan on a card instead of in a well, which is the distinction
worth drawing. And `Notice`'s `idle` tone keeps its two Health call sites rather
than becoming a bare `<p role="status">`: the drawing is identical either way
and one component for one class of message is the point.
| A seventh colour role for provenance | - | **Dropped in revision 2.** The claim that it had two consumers was falsified by this document's own 6.2, which replaces the Board toggle with `<Toggle>`; that leaves one. It also measured 5.3 dE2000 from `--st-blocked` under normal vision, so it read as a second blocked signal. `ScoutBadge` is `tone="idle"` and the `scout:` prefix is the whole signal. |
