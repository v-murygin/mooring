import { useState } from 'react'

import { archiveSession, unarchiveSession, type SessionRow } from '@/api/sessions'
import { errorText } from '@/lib/utils'

/** The one archive state of a session screen (spec P9): Session info's
 *  Archive / Unarchive and the ended dock's both read the row's `archived_at`
 *  and, after a press, refresh the screen through the same `onChanged`, so the
 *  two never disagree. The press stays busy until that refresh has answered:
 *  neither button offers the old word once core took the change. A refusal is
 *  core's text, for the button that was pressed. */
export function useArchiveToggle(session: SessionRow, onChanged: () => unknown) {
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  const archived = Boolean(session.archived_at)

  async function toggle() {
    setBusy(true)
    setRefusal(null)
    try {
      await (archived ? unarchiveSession(session.id) : archiveSession(session.id))
    } catch (err) {
      setRefusal(errorText(err, 'core did not answer'))
    }
    try {
      await onChanged()
    } finally {
      setBusy(false)
    }
  }

  return { archived, busy, refusal, toggle }
}
