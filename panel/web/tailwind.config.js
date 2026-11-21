/** @type {import('tailwindcss').Config} */
const plugin = require('tailwindcss/plugin')

export default {
  darkMode: ['class'],
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      // A hierarchy, not one radius minus offsets: chips and keys 6, buttons
      // and inputs 10, cards and panes 14, sheets, bubbles and the composer 20.
      // `rounded-full` stays Tailwind's own, for lamps and state pills.
      borderRadius: {
        sm: '6px',
        md: '10px',
        lg: '14px',
        xl: '20px',
      },
      fontFamily: {
        // Self-hosted variable fonts, bundled by Vite into dist/assets from the
        // @fontsource-variable packages that src/main.tsx imports - nothing is
        // fetched from a CDN. The system stacks stay behind them, so a font that
        // fails to load still renders.
        sans: ['"Instrument Sans Variable"', 'ui-sans-serif', 'system-ui', '-apple-system',
               'BlinkMacSystemFont', 'Segoe UI', 'Roboto', 'Helvetica Neue', 'Arial',
               'sans-serif'],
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
        prose: ['0.9375rem', { lineHeight: '1.5rem' }],                                          // 15
        lead: ['1.0625rem', { lineHeight: '1.5rem', fontWeight: '600' }],                        // 17
        title: ['1.375rem', { lineHeight: '1.75rem', letterSpacing: '-0.01em', fontWeight: '650' }], // 22
        display: ['1.75rem', { lineHeight: '2.125rem', letterSpacing: '-0.02em', fontWeight: '700' }], // 28
        // The old 12px key, kept as `caption` until no screen uses it any more
        // (`grep -rn "text-eyebrow" src` empty) - then it goes.
        eyebrow: ['0.75rem', { lineHeight: '1rem', letterSpacing: '0.01em', fontWeight: '500' }],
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
      // Only floating layers cast a shadow - sheet, popover, dialog, dock, tab
      // bar, the jump-to-latest button. Cards are flat. The value differs per
      // theme, so it lives in index.css.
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
      // Transform and opacity only, so none of these lays anything out. Every
      // one is cut by the reduced-motion block in index.css; the lamp's halo
      // is then a still ring.
      keyframes: {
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
