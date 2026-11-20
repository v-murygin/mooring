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
  // Animate only. `@tailwindcss/container-queries` used to sit here too, for
  // src/components/ui/field.tsx - a shadcn primitive written against Tailwind v4
  // whose `@container/field-group` and `@md/field-group:` variants compile to
  // nothing on v3 without it. But field.tsx has no importer anywhere in src/, so
  // the plugin was shipping container-query CSS into every build for a component
  // that never renders. The need is the component's, not this file's: whoever
  // wires field.tsx into a screen brings the plugin back in the same change.
  plugins: [require('tailwindcss-animate')],
}
