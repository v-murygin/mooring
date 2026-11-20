// The theme, in one place. Three states, not two: a media query alone cannot
// express "I want light right now on a dark-set phone", which is the case the
// control on Settings exists for.
//
// The first paint is NOT done here - the inline script in index.html does it,
// because this module has not been fetched yet when the page is first drawn.
// The two must agree on the storage key, the media query and the two
// theme-color values; that is the whole reason they are named as constants
// rather than written inline twice.

export type ThemeChoice = 'light' | 'dark' | 'system'

/** Also read by the inline pre-paint script in index.html. */
const KEY = 'wm-theme'
const DARK_QUERY = '(prefers-color-scheme: dark)'

/** The browser chrome behind the page: `--surface` in light, `--ground` in
 *  dark. Not `--ground` in both - on a phone the address bar sits above the
 *  page and a light panel wants the bar to read as the card, not as the page. */
const THEME_COLOR = { light: '#ffffff', dark: '#0a0a0b' }

/** What the owner chose. `system` for anything unset or unrecognised, which
 *  also covers a browser that refuses storage outright - Safari in private
 *  browsing throws on read as well as on write. */
export function readTheme(): ThemeChoice {
  try {
    const stored = localStorage.getItem(KEY)
    if (stored === 'light' || stored === 'dark' || stored === 'system') return stored
  } catch {
    // Storage is unavailable, not corrupt. The panel still works, it just
    // forgets the choice between loads.
  }
  return 'system'
}

/** Persist the choice and put it on the page: the `dark` class on <html>, which
 *  drives both the palette and `color-scheme` from index.css, plus the
 *  theme-color meta. Arms the OS listener as a side effect - see `follow`. */
export function applyTheme(choice: ThemeChoice): void {
  try {
    localStorage.setItem(KEY, choice)
  } catch {
    // Same as readTheme: a refused write costs the memory of the choice, not
    // the choice itself, so there is nothing to tell the owner about.
  }
  paint(choice)
  follow()
}

function systemPrefersDark(): boolean {
  return window.matchMedia?.(DARK_QUERY).matches ?? false
}

function paint(choice: ThemeChoice): void {
  const dark = choice === 'dark' || (choice === 'system' && systemPrefersDark())
  document.documentElement.classList.toggle('dark', dark)
  document
    .querySelector('meta[name=theme-color]')
    ?.setAttribute('content', dark ? THEME_COLOR.dark : THEME_COLOR.light)
}

/** `system` has to keep meaning system after the page has loaded - the OS flips
 *  it at sunset and nobody reloads a panel they left open.
 *
 *  Armed once, from module scope, and never torn down: the subscription belongs
 *  to the document, not to whichever component happens to be mounted. Putting
 *  it in ThemeToggle's effect instead would mean the panel only follows the OS
 *  while the Settings screen is open, which is the one screen you are not
 *  looking at when it matters.
 *
 *  The handler re-reads storage rather than closing over the choice, so a later
 *  applyTheme('light') cannot leave a stale `system` captured in here. */
let watching = false
function follow(): void {
  if (watching) return
  const mq = window.matchMedia?.(DARK_QUERY)
  if (!mq?.addEventListener) return
  watching = true
  mq.addEventListener('change', () => {
    if (readTheme() === 'system') paint('system')
  })
}
