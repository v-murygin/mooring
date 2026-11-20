// Loaded once per test file (vite.config.ts `test.setupFiles`). Adds the
// `toBeInTheDocument` family of matchers `Terminal.test.tsx` uses.
import '@testing-library/jest-dom/vitest'

// jsdom has no `matchMedia` (it is not a layout engine). xterm.js reads it on
// construction to pick a device-pixel-ratio, unconditionally - not behind any
// feature check - so without this every `new Terminal()` throws in a test.
if (!window.matchMedia) {
  window.matchMedia = (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  }) as MediaQueryList
}
