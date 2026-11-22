import type { Machine } from '@/api/machines'
import type { SessionRow } from '@/api/sessions'

/** More of Session info's Actions: Duplicate, Fork, Archive / Unarchive,
 *  Changes, the worktree rows (spec P9, P10, P14). Rendered inside the Actions
 *  `ItemGroup`, so it answers `Item`s. Stub until F13 fills it: it renders
 *  nothing. */
export function SessionInfoExtras(_props: { session: SessionRow; machine: Machine | null }) {
  return null
}
