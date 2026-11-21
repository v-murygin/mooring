const RELOAD_AT_KEY = 'wm-access-reload-at'
const MIN_RELOAD_GAP_MS = 30_000

/** An expired Access session answers the API with a redirect or its sign-in
 *  page; a full page load lets Access run its own flow. The time of each reload
 *  is recorded first, so a deploy where Access keeps refusing cannot loop. When
 *  the time cannot be recorded the page is not reloaded: without the guard a
 *  reload could repeat on every load. */
export function reloadForAccess(): void {
  const now = Date.now()
  try {
    const last = Number(sessionStorage.getItem(RELOAD_AT_KEY))
    if (last && now - last < MIN_RELOAD_GAP_MS) return
    sessionStorage.setItem(RELOAD_AT_KEY, String(now))
  } catch {
    return
  }
  window.location.reload()
}
