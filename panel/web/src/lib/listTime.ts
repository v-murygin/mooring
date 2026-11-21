// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/utils/sessionListTimestamp.ts (MIT)

const DAY_MS = 24 * 60 * 60 * 1000

/** The corner stamp on a session row, the way a chat list writes it: the clock
 *  for the last 24 hours, the weekday for the week behind that, then a date -
 *  `MM/DD` this year, `MM/DD/YY` before it.
 *
 *  The first boundary is elapsed time, not the calendar day, so a session last
 *  active at 23:50 does not turn into a weekday ten minutes later. A clock a
 *  little ahead of this one (a future stamp) still reads as a time.
 *
 *  It is a glance, not the fact: the caller keeps the full `Age` in `title=`
 *  and `sr-only`. English like every other string in the panel (`lang="en"`),
 *  so the stamp never switches language with the browser's locale. A missing or
 *  unreadable stamp is the `-` placeholder, as `Age` draws it. */
export function listTime(iso: string | null, now: number = Date.now()): string {
  if (!iso) return '-'
  const at = Date.parse(iso)
  if (Number.isNaN(at)) return '-'
  const date = new Date(at)
  const age = now - at
  if (age < DAY_MS) {
    return date.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })
  }
  if (age < 7 * DAY_MS) {
    return date.toLocaleDateString('en-US', { weekday: 'short' })
  }
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  if (date.getFullYear() === new Date(now).getFullYear()) return `${month}/${day}`
  return `${month}/${day}/${String(date.getFullYear() % 100).padStart(2, '0')}`
}
