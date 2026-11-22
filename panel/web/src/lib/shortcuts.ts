import { useEffect, useSyncExternalStore } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'

/** The keyboard shortcuts (spec P7), registered once by the shell. */

export type Shortcut = 'palette' | 'new' | 'search' | 'prev' | 'next' | 'help'

/** Every shortcut, for the `?` sheet and the tooltips. `keys` are drawn as
 *  keycaps; `mod` is Cmd on a Mac and Ctrl elsewhere. */
export const SHORTCUTS: { id: Shortcut; keys: string[]; label: string }[] = [
  { id: 'palette', keys: ['mod', 'K'], label: 'Open the command palette' },
  { id: 'new', keys: ['N'], label: 'New session' },
  { id: 'search', keys: ['/'], label: 'Search the sessions list' },
  { id: 'prev', keys: ['Alt', 'Up'], label: 'Previous session in the list' },
  { id: 'next', keys: ['Alt', 'Down'], label: 'Next session in the list' },
  { id: 'help', keys: ['?'], label: 'Show this list' },
]

export function modKeyName(): string {
  const platform = typeof navigator === 'undefined' ? '' : navigator.platform ?? ''
  return /Mac|iPhone|iPad/.test(platform) ? 'Cmd' : 'Ctrl'
}

/** A tooltip that names the shortcut (spec P7): "New session (N)". */
export function shortcutHint(id: Shortcut): string {
  const s = SHORTCUTS.find((x) => x.id === id)!
  return `${s.label} (${s.keys.map((k) => (k === 'mod' ? modKeyName() : k)).join('+')})`
}

/** Focus where typing is meant for the page: a field, an editable element or
 *  the terminal (xterm keeps a hidden textarea, and its box is `.xterm`). */
export function isTypingTarget(el: Element | null): boolean {
  if (!el) return false
  const tag = el.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true
  if (el.closest('[contenteditable]:not([contenteditable="false"])')) return true
  if (el.closest('.xterm')) return true
  const role = el.getAttribute('role')
  return role === 'textbox' || role === 'combobox' || role === 'searchbox'
}

/** What a key press means, or null. Pure: whether it may run (typing, an open
 *  dialog, a coarse pointer) is `useShortcuts`'s question, except that Ctrl+K
 *  inside a terminal is the shell's kill-line and Cmd+K is never the terminal's. */
export function shortcutOf(e: KeyboardEvent): Shortcut | null {
  const key = e.key
  if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && key.toLowerCase() === 'k') {
    if (!e.metaKey && e.target instanceof Element && e.target.closest('.xterm')) return null
    return 'palette'
  }
  if (e.metaKey || e.ctrlKey) return null
  if (e.altKey) {
    if (e.shiftKey) return null
    return key === 'ArrowUp' ? 'prev' : key === 'ArrowDown' ? 'next' : null
  }
  if (key === '?') return 'help'
  if (e.shiftKey) return null
  if (key === '/') return 'search'
  if (key.toLowerCase() === 'n') return 'new'
  return null
}

/** The row after (or before) the open session in the list as drawn, as a path.
 *  With no open session, Down is the first row and Up the last. A list shows
 *  each session once, so rows are read from the DOM in their drawn order. */
export function adjacentSession(pathname: string, direction: 1 | -1, root: ParentNode = document): string | null {
  const hrefs: string[] = []
  for (const a of root.querySelectorAll<HTMLAnchorElement>('li[data-state] a[href^="/sessions/"]')) {
    const href = a.getAttribute('href') ?? ''
    if (/^\/sessions\/\d+$/.test(href) && !hrefs.includes(href)) hrefs.push(href)
  }
  if (hrefs.length === 0) return null
  const at = hrefs.indexOf(pathname)
  if (at === -1) return direction === 1 ? hrefs[0] : hrefs[hrefs.length - 1]
  return hrefs[at + direction] ?? null
}

// The palette and the shortcuts sheet are open or shut in one place, so the
// keys (here) and the components that draw them (CommandPalette, ShortcutsSheet)
// agree without a provider.
const ui = { palette: false, help: false }
const listeners = new Set<() => void>()
const subscribe = (cb: () => void) => { listeners.add(cb); return () => { listeners.delete(cb) } }
function set(part: Partial<typeof ui>) {
  Object.assign(ui, part)
  for (const cb of [...listeners]) cb()
}
export const setPaletteOpen = (open: boolean) => set({ palette: open })
export const setHelpOpen = (open: boolean) => set({ help: open })
export const usePaletteOpen = () => useSyncExternalStore(subscribe, () => ui.palette, () => false)
export const useHelpOpen = () => useSyncExternalStore(subscribe, () => ui.help, () => false)

/** A touch-only device has no keyboard to speak of; an iPad with a trackpad
 *  or a keyboard counts as fine. A browser without `matchMedia` is allowed. */
const touchOnly = () =>
  (window.matchMedia?.('(pointer: coarse)').matches ?? false)
  && !(window.matchMedia?.('(any-pointer: fine)').matches ?? false)

/** The sessions search box is in the sidebar from 768 (spec P7). */
const WIDE_PX = 768
const dialogOpen = () => document.querySelector('[role="dialog"], [role="alertdialog"]') !== null

export function useShortcuts(): void {
  const navigate = useNavigate()
  const { pathname } = useLocation()

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.defaultPrevented || e.isComposing) return
      const which = shortcutOf(e)
      if (!which) return
      if (which === 'palette') {
        e.preventDefault()
        setPaletteOpen(!ui.palette)
        return
      }
      // The rest are single keys for a keyboard: not while typing, not under
      // a dialog, and not on a touch-only device.
      if (e.repeat || isTypingTarget(document.activeElement) || isTypingTarget(e.target as Element | null)) return
      if (dialogOpen() || touchOnly()) return
      switch (which) {
        case 'new':
          e.preventDefault()
          navigate('/new')
          break
        case 'search': {
          // A hidden sidebar keeps its box mounted: then `/` is left alone.
          const box = window.innerWidth >= WIDE_PX ? document.getElementById('sessions-search') : null
          if (box && !box.closest('[hidden]')) {
            e.preventDefault()
            box.focus()
          }
          break
        }
        case 'prev':
        case 'next': {
          const to = adjacentSession(pathname, which === 'next' ? 1 : -1)
          if (to) {
            e.preventDefault()
            navigate(to)
          }
          break
        }
        case 'help':
          e.preventDefault()
          setHelpOpen(true)
          break
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [navigate, pathname])
}
