// Loaded once per test file (vite.config.ts `test.setupFiles`). Adds the
// `toBeInTheDocument` family of matchers the component tests use.
import '@testing-library/jest-dom/vitest'

// jsdom has no `matchMedia` (it is not a layout engine). Code that reads it
// without a feature check would throw in a test, so a fixed `matches: false`
// stands in.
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
