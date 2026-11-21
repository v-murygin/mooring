import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'

import { ThemeToggle } from './ThemeToggle'

// jsdom implements neither of the two browser APIs the theme is built on, so
// both are stubbed here the way test-setup.ts stubs matchMedia for xterm: the
// real shape, cast to the real type, installed at module scope.
//
// localStorage is genuinely absent under this jsdom - not merely quota-limited
// - so without this the whole file would pass against a theme that silently
// forgets every choice, which is the one thing persistence tests exist to catch.
//
// `defineProperty` and not assignment: `Window.localStorage` is declared
// readonly, so `window.localStorage = ...` is a type error even where it works.
const store = new Map<string, string>()
Object.defineProperty(window, 'localStorage', {
  configurable: true,
  value: {
    get length() { return store.size },
    key: (i: number) => [...store.keys()][i] ?? null,
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => { store.set(k, String(v)) },
    removeItem: (k: string) => { store.delete(k) },
    clear: () => { store.clear() },
  } as Storage,
})

// test-setup.ts installs a fixed `matches: false` matchMedia so xterm can be
// constructed. That one cannot be driven, and half of what this file has to
// prove is that `system` follows the OS. So: the same shape, cast the same way,
// but with a flag the tests can flip and a listener set they can fire.
//
// Installed ONCE at module scope and never replaced. src/lib/theme.ts subscribes
// exactly once for the life of the document, so a per-test stub would be armed
// against the first test's object and deaf for every test after it.
const listeners = new Set<() => void>()
let systemDark = false

window.matchMedia = ((query: string) => {
  const mq = {
    matches: query.includes('dark') ? systemDark : false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: (_type: string, fn: () => void) => { listeners.add(fn) },
    removeEventListener: (_type: string, fn: () => void) => { listeners.delete(fn) },
    dispatchEvent: () => false,
  }
  // Through `unknown`, unlike test-setup.ts's direct cast: this stub actually
  // takes its listener argument, and a one-shape handler is not assignable to
  // EventTarget's full overload set.
  return mq as unknown as MediaQueryList
}) as typeof window.matchMedia

/** The OS flipping at sunset. */
function flipSystem(dark: boolean) {
  systemDark = dark
  act(() => { listeners.forEach((fn) => fn()) })
}

const isDark = () => document.documentElement.classList.contains('dark')
const stored = () => localStorage.getItem('wm-theme')
const themeColor = () =>
  document.querySelector('meta[name=theme-color]')?.getAttribute('content')

beforeEach(() => {
  localStorage.clear()
  document.documentElement.classList.remove('dark')
  systemDark = false
  // index.html ships this meta; jsdom starts with an empty head.
  const meta = document.createElement('meta')
  meta.setAttribute('name', 'theme-color')
  document.head.append(meta)
})

afterEach(() => {
  cleanup()
  document.querySelector('meta[name=theme-color]')?.remove()
})

describe('ThemeToggle', () => {
  it('starts on system, because nothing has been chosen yet', () => {
    render(<ThemeToggle />)
    expect(screen.getByRole('button', { name: 'System', pressed: true })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Light', pressed: false })).toBeInTheDocument()
  })

  it('picks light', () => {
    systemDark = true // the choice has to beat the OS, not agree with it
    render(<ThemeToggle />)
    fireEvent.click(screen.getByRole('button', { name: 'Light' }))

    expect(stored()).toBe('light')
    expect(isDark()).toBe(false)
    expect(themeColor()).toBe('#f2f4f7')
    expect(screen.getByRole('button', { name: 'Light' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('picks dark', () => {
    render(<ThemeToggle />)
    fireEvent.click(screen.getByRole('button', { name: 'Dark' }))

    expect(stored()).toBe('dark')
    expect(isDark()).toBe(true)
    expect(themeColor()).toBe('#0d0f17')
    expect(screen.getByRole('button', { name: 'Dark' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('picks system, and system means whatever the OS says right now', () => {
    systemDark = true
    render(<ThemeToggle />)
    fireEvent.click(screen.getByRole('button', { name: 'Dark' }))
    fireEvent.click(screen.getByRole('button', { name: 'System' }))

    expect(stored()).toBe('system')
    expect(isDark()).toBe(true)
  })

  it('remembers the choice across a reload', () => {
    render(<ThemeToggle />)
    fireEvent.click(screen.getByRole('button', { name: 'Dark' }))
    cleanup()

    // A fresh mount is what a reload looks like from here: the component reads
    // the stored choice rather than defaulting back to system.
    render(<ThemeToggle />)
    expect(screen.getByRole('button', { name: 'Dark', pressed: true })).toBeInTheDocument()
    expect(stored()).toBe('dark')
  })

  it('follows the OS while the choice is system', () => {
    render(<ThemeToggle />)
    fireEvent.click(screen.getByRole('button', { name: 'System' }))
    expect(isDark()).toBe(false)

    flipSystem(true)
    expect(isDark()).toBe(true)
    expect(themeColor()).toBe('#0d0f17')

    flipSystem(false)
    expect(isDark()).toBe(false)
    expect(themeColor()).toBe('#f2f4f7')
  })

  it('ignores the OS once light or dark is chosen', () => {
    // The half worth being careful about: the OS listener must re-read the
    // stored choice, not the one it closed over when it was armed.
    render(<ThemeToggle />)
    fireEvent.click(screen.getByRole('button', { name: 'System' }))
    fireEvent.click(screen.getByRole('button', { name: 'Light' }))

    flipSystem(true)
    expect(isDark()).toBe(false)
    expect(screen.getByRole('button', { name: 'Light', pressed: true })).toBeInTheDocument()
  })
})
