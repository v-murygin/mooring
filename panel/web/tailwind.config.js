// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/StatusDot.tsx (MIT)
// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/theme.css (MIT)
/** @type {import('tailwindcss').Config} */
const plugin = require('tailwindcss/plugin')

export default {
  darkMode: ['class'],
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      // A hierarchy, not one radius minus offsets (Happy's): chips and keys 6,
      // buttons, inputs and a row's press highlight 10, cards, the composer and
      // the answer card 16, sheets and popovers 24. `rounded-full` stays
      // Tailwind's own, for pills and dots; avatars are `rounded-[28%]`.
      borderRadius: {
        sm: '6px',
        md: '10px',
        lg: '16px',
        xl: '24px',
      },
      fontFamily: {
        // Sans is the system UI face - SF on every Apple device, what Happy's
        // current clients draw with - so it costs zero bytes and nothing is
        // bundled for it. Mono is the one self-hosted font: JetBrains Mono
        // Variable, bundled by Vite into dist/assets from the
        // @fontsource-variable package that src/main.tsx imports - nothing is
        // fetched from a CDN. The system mono stack stays behind it, so a font
        // that fails to load still renders.
        sans: ['-apple-system', 'BlinkMacSystemFont', '"SF Pro Text"', '"Segoe UI"', 'Roboto',
               '"Helvetica Neue"', 'sans-serif'],
        mono: ['"JetBrains Mono Variable"', 'ui-monospace', 'SFMono-Regular', 'SF Mono',
               'Menlo', 'Consolas', 'Liberation Mono', 'monospace'],
      },
      fontSize: {
        // The whole scale, in rem, so iOS Dynamic Type moves all of it (the
        // `-apple-system-body` root in index.css). 12px is the floor. text-lg and
        // text-2xl and up are deliberately not redefined - do not use them.
        // Weights are set only where the scale names one; 400 is left to inherit
        // so a `font-semibold` parent is not undone by a size class.
        caption: ['0.75rem', { lineHeight: '1rem', letterSpacing: '0.01em', fontWeight: '500' }], // 12
        meta: ['0.8125rem', { lineHeight: '1.125rem' }],                                         // 13
        body: ['0.9375rem', { lineHeight: '1.375rem' }],                                         // 15
        prose: ['1rem', { lineHeight: '1.5rem' }],                                               // 16
        lead: ['1.0625rem', { lineHeight: '1.375rem', fontWeight: '600' }],                      // 17
        title: ['1.375rem', { lineHeight: '1.75rem', letterSpacing: '-0.01em', fontWeight: '650' }], // 22
        display: ['1.75rem', { lineHeight: '2.125rem', letterSpacing: '-0.02em', fontWeight: '700' }], // 28
      },
      colors: {
        // EVERY entry carries `/ <alpha-value>`. The file used to not, so an
        // opacity modifier on a theme colour (button.tsx's `hover:bg-primary/90`,
        // for one) had nothing to inject alpha into. The status tints depend on
        // this working.
        //
        // Opacity modifiers are also limited to Tailwind's own scale, which is
        // 0-100 in steps of FIVE. `/12` compiles to nothing at all - no rule is
        // emitted and the tint silently vanishes. Every alpha in DESIGN.md is a
        // multiple of 5 for that reason.
        ground: 'hsl(var(--ground) / <alpha-value>)',
        sidebar: 'hsl(var(--sidebar) / <alpha-value>)',
        surface: 'hsl(var(--surface) / <alpha-value>)',
        well: 'hsl(var(--well) / <alpha-value>)',
        raised: 'hsl(var(--raised) / <alpha-value>)',
        'border-strong': 'hsl(var(--border-strong) / <alpha-value>)',
        subtle: 'hsl(var(--subtle-foreground) / <alpha-value>)',
        bubble: {
          DEFAULT: 'hsl(var(--bubble) / <alpha-value>)',
          foreground: 'hsl(var(--bubble-foreground) / <alpha-value>)',
        },
        terminal: 'hsl(var(--terminal) / <alpha-value>)',
        focus: 'hsl(var(--focus) / <alpha-value>)',
        // `-dot` is the filled-dot colour (3:1 as a mark); in dark it equals
        // the text colour. Tones without one draw their dot in the text colour.
        st: {
          idle: 'hsl(var(--st-idle) / <alpha-value>)',
          running: 'hsl(var(--st-running) / <alpha-value>)',
          'running-dot': 'hsl(var(--st-running-dot) / <alpha-value>)',
          blocked: 'hsl(var(--st-blocked) / <alpha-value>)',
          'blocked-dot': 'hsl(var(--st-blocked-dot) / <alpha-value>)',
          good: 'hsl(var(--st-good) / <alpha-value>)',
          'good-dot': 'hsl(var(--st-good-dot) / <alpha-value>)',
          bad: 'hsl(var(--st-bad) / <alpha-value>)',
          warn: 'hsl(var(--st-warn) / <alpha-value>)',
        },
        // Code block syntax colours, on `--well` only (DESIGN.md 2.2).
        syn: {
          keyword: 'hsl(var(--syn-keyword) / <alpha-value>)',
          string: 'hsl(var(--syn-string) / <alpha-value>)',
          comment: 'hsl(var(--syn-comment) / <alpha-value>)',
          number: 'hsl(var(--syn-number) / <alpha-value>)',
          function: 'hsl(var(--syn-function) / <alpha-value>)',
          default: 'hsl(var(--syn-default) / <alpha-value>)',
          inserted: 'hsl(var(--syn-inserted) / <alpha-value>)',
          deleted: 'hsl(var(--syn-deleted) / <alpha-value>)',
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
      // Only floating layers cast a shadow - sheet, popover, dialog, the phone's
      // bottom bar, the jump-to-latest button. Cards are flat on `--card`. The
      // value differs per theme (light 0 8px 24px -8px rgb(0 0 0 / .18), dark
      // the same at .6), so it lives in index.css.
      boxShadow: {
        float: 'var(--shadow-float)',
      },
      transitionDuration: {
        fast: '120ms',
        base: '180ms',
        slow: '260ms',
      },
      // `ease-out` REPLACES Tailwind's own cubic-bezier(0, 0, 0.2, 1) on
      // purpose: one "out" curve in the panel, not two that differ by a hair.
      transitionTimingFunction: {
        out: 'cubic-bezier(0.22, 1, 0.36, 1)',
        sheet: 'cubic-bezier(0.32, 0.72, 0, 1)',
      },
      // Transform, opacity and (shimmer) background-position only, so none of
      // these lays anything out. Every one is cut by the reduced-motion block
      // in index.css: the lamp's halo is then a still ring, the pulsing dot a
      // still dot, and a shimmering title plain muted text.
      keyframes: {
        // Happy's StatusDot: opacity 1 -> 0.3 over 1s, reversed, forever.
        'pulse-dot': {
          '0%': { opacity: '1' },
          '100%': { opacity: '0.3' },
        },
        // Happy's working-title shimmer (theme.css): the 300%-wide gradient is
        // swept right to left in the first 72% of the cycle, and the last 28%
        // is a quiet pause. The gradient itself is the element's own
        // (ShimmerText); this moves it.
        shimmer: {
          '0%': { backgroundPosition: '100% 0' },
          '72%, 100%': { backgroundPosition: '0% 0' },
        },
        'lamp-breathe': {
          '0%': { opacity: '0.55', transform: 'scale(1)' },
          '100%': { opacity: '0', transform: 'scale(1.9)' },
        },
        'lamp-ping': {
          '0%': { opacity: '0.9', transform: 'scale(1)' },
          '100%': { opacity: '0', transform: 'scale(2.6)' },
        },
        'sheet-in': {
          from: { transform: 'translateY(100%)' },
          to: { transform: 'translateY(0)' },
        },
        'sheet-out': {
          from: { transform: 'translateY(0)' },
          to: { transform: 'translateY(100%)' },
        },
        'fade-in': {
          from: { opacity: '0' },
          to: { opacity: '1' },
        },
      },
      animation: {
        'pulse-dot': 'pulse-dot 1s ease-in-out infinite alternate',
        shimmer: 'shimmer 2350ms linear infinite',
        'lamp-breathe': 'lamp-breathe 2.4s ease-in-out infinite',
        'lamp-ping': 'lamp-ping 0.9s cubic-bezier(0.22, 1, 0.36, 1) 1',
        'sheet-in': 'sheet-in 260ms cubic-bezier(0.32, 0.72, 0, 1)',
        'sheet-out': 'sheet-out 260ms cubic-bezier(0.32, 0.72, 0, 1)',
        'fade-in': 'fade-in 120ms cubic-bezier(0.22, 1, 0.36, 1)',
      },
    },
  },
  // Animate, plus the panel's own variants and utilities.
  //
  // `@tailwindcss/container-queries` used to sit here too, for
  // src/components/ui/field.tsx - a shadcn primitive written against Tailwind v4
  // whose `@container/field-group` and `@md/field-group:` variants compile to
  // nothing on v3 without it. But field.tsx has no importer anywhere in src/, so
  // the plugin was shipping container-query CSS into every build for a component
  // that never renders. The need is the component's, not this file's: whoever
  // wires field.tsx into a screen brings the plugin back in the same change.
  plugins: [
    require('tailwindcss-animate'),
    plugin(({ addVariant, addUtilities }) => {
      // `coarse:` is a finger, not a width: an iPad with a trackpad is wide and
      // fine, a phone in landscape is wide and coarse. 44pt targets key off this.
      addVariant('coarse', '@media (pointer: coarse)')
      addVariant('standalone', '@media (display-mode: standalone)')
      // Safe areas need `viewport-fit=cover` (index.html). The bottom keeps an
      // 8px floor so a bar never sits flush on a device with no home
      // indicator. iOS 26.1 standalone PWAs can read the top inset as 0, so
      // every bar keeps its own minimum height rather than trusting this.
      addUtilities({
        '.pt-safe': { 'padding-top': 'max(env(safe-area-inset-top), 0px)' },
        '.pb-safe': { 'padding-bottom': 'max(env(safe-area-inset-bottom), 8px)' },
        '.pl-safe': { 'padding-left': 'max(env(safe-area-inset-left), 0px)' },
        '.pr-safe': { 'padding-right': 'max(env(safe-area-inset-right), 0px)' },
        // Every number - counts, %, durations, versions - in the sans face.
        // `.machine` (index.css) is for mono values only.
        '.num': { 'font-variant-numeric': 'tabular-nums' },
        '.scrollbar-none': {
          'scrollbar-width': 'none',
          '&::-webkit-scrollbar': { display: 'none' },
        },
      })
    }),
  ],
}
