import { useEffect, useRef, useState } from 'react'
import {
  Archive, ArchiveRestore, CopyPlus, FileDiff, FolderX, GitBranch, GitFork, Trash2,
} from 'lucide-react'

import type { Machine } from '@/api/machines'
import {
  archiveSession, commandOutcomeText, getChanges, removeWorktree, unarchiveSession, waitForCommand,
  type Changes, type SessionRow,
} from '@/api/sessions'
import { ChangesSummary } from '@/components/ChangesView'
import { Confirm } from '@/components/Confirm'
import { ForkDialog } from '@/components/ForkDialog'
import { Item } from '@/components/ItemGroup'
import { useSessionTabs } from '@/components/SessionTabs'
import { toneText } from '@/lib/tone'
import { cn, errorText } from '@/lib/utils'

/** "Removed", with what the agent says git deleted on the way: an owner's
 *  removal answers `removed; deleted ignored files: .env, ...` when the
 *  worktree held ignored files, and core sends no notice for a done command,
 *  so this line is the only place the owner learns it. */
function removedText(detail: string | null): string {
  const prefix = 'removed; '
  return detail?.startsWith(prefix) ? `Removed - ${detail.slice(prefix.length)}` : 'Removed'
}

/** More of Session info's Actions (spec P6, P9, P10, P14), as `Item`s inside
 *  its Actions group: Changes (opens the tab, with the summary), Duplicate,
 *  Fork, Archive / Unarchive, "Forked from", and the worktree rows.
 *
 *  The Changes summary is read when Session info opens and again when the
 *  session goes idle or ends, as the Changes tab is.
 *
 *  Session info polls nothing itself; the Session frame re-reads the detail
 *  every 3 s. So an archive is said at once from its own answer until the
 *  next detail brings the row, and Remove worktree follows its command here,
 *  as Stop does: "Removing...", then the outcome. */
export function SessionInfoExtras({ session, machine: _machine }: { session: SessionRow; machine: Machine | null }) {
  const s = session
  const tabs = useSessionTabs()
  const changesTab = tabs?.available.includes('changes') ?? false
  const [changes, setChanges] = useState<Changes | null>(null)
  const [forking, setForking] = useState(false)
  const [archiving, setArchiving] = useState(false)
  const [archiveRefusal, setArchiveRefusal] = useState<string | null>(null)
  // The archive press's answer, while the detail still holds the value it replaced.
  const [archivedNow, setArchivedNow] = useState<{ was: string | null; now: string | null } | null>(null)
  const [confirmRemove, setConfirmRemove] = useState(false)
  const [removing, setRemoving] = useState(false)
  const [removal, setRemoval] = useState<{ text: string; ok: boolean } | null>(null)

  // A turn that ends is when the files have settled: idle, or ended.
  const [settled, setSettled] = useState(0)
  const lastState = useRef(s.state)
  useEffect(() => {
    const was = lastState.current
    lastState.current = s.state
    if (was !== s.state && (s.state === 'idle' || s.state === 'ended')) setSettled((n) => n + 1)
  }, [s.state])

  useEffect(() => {
    if (!changesTab) return
    let live = true
    getChanges(s.id).then((next) => { if (live) setChanges(next) }, () => { /* the tab says why */ })
    return () => { live = false }
  }, [changesTab, s.id, settled])

  const ended = s.state === 'ended'
  const stored = s.archived_at ?? null
  const archived = archivedNow && archivedNow.was === stored ? archivedNow.now !== null : stored !== null

  async function toggleArchive() {
    setArchiving(true)
    setArchiveRefusal(null)
    try {
      const { session: row } = await (archived ? unarchiveSession(s.id) : archiveSession(s.id))
      setArchivedNow({ was: stored, now: row?.archived_at ?? (archived ? null : new Date().toISOString()) })
    } catch (err) {
      setArchiveRefusal(errorText(err, 'core did not answer'))
    } finally {
      setArchiving(false)
    }
  }

  async function remove() {
    setRemoval(null)
    setRemoving(true)
    try {
      const { command_id } = await removeWorktree(s.id)
      const status = await waitForCommand(command_id)
      const text = commandOutcomeText(s.machine_name, status)
      if (text) setRemoval({ text, ok: false })
      else if (status.status === 'done') setRemoval({ text: removedText(status.detail), ok: true })
      else setRemoval({ text: `${s.machine_name} has not confirmed it yet`, ok: false })
    } catch (err) {
      setRemoval({ text: errorText(err, 'core did not answer'), ok: false })
    } finally {
      setRemoving(false)
    }
  }

  const tree = s.worktree ?? null
  const removed = Boolean(tree?.removed_at)

  return (
    <>
      {changesTab && (
        <Item
          icon={<FileDiff />}
          title="Changes"
          subtitle={changes ? <ChangesSummary files={changes.files} /> : undefined}
          onClick={() => tabs?.openTab('changes')}
          chevron
        />
      )}
      <Item icon={<CopyPlus />} title="Duplicate" to={`/new?duplicate=${s.id}`} chevron />
      {s.claude_session_id && <Item icon={<GitFork />} title="Fork" onClick={() => setForking(true)} />}
      {ended && (
        <Item
          icon={archived ? <ArchiveRestore /> : <Archive />}
          title={archived ? 'Unarchive' : 'Archive'}
          disabled={archiving}
          onClick={() => void toggleArchive()}
        />
      )}
      {archiveRefusal && (
        <Item title={<span role="alert" className={toneText.bad}>{archiveRefusal}</span>} />
      )}
      {s.forked_from != null && (
        <Item icon={<GitFork />} title={`Forked from cs-${s.forked_from}`} to={`/sessions/${s.forked_from}`} chevron />
      )}
      {tree && !removed && (
        <Item
          icon={<GitBranch />}
          title={<>Worktree - {tree.branch}</>}
          aria-label="worktree path"
          subtitle={<span className="machine break-all" translate="no">{tree.path}</span>}
          detail={tree.has_changes ? 'has changes' : undefined}
          copy={tree.path}
        />
      )}
      {tree && !removed && ended && (
        <Item
          icon={<Trash2 />}
          title="Remove worktree"
          destructive
          // Removed: off until the next detail brings `removed_at` and the row goes.
          disabled={removing || removal?.ok === true}
          onClick={() => setConfirmRemove(true)}
        />
      )}
      {(removing || removal) && (
        <Item
          title={(
            <span role="status" className={cn(removing ? toneText.running : !removal?.ok && toneText.bad)}>
              {removing ? 'Removing...' : removal?.text}
            </span>
          )}
        />
      )}
      {tree && removed && (
        <Item
          icon={<FolderX />}
          title="Worktree removed"
          subtitle={<>The branch <span className="machine" translate="no">{tree.branch}</span> stays</>}
        />
      )}

      {forking && <ForkDialog session={s} onCancel={() => setForking(false)} />}
      {confirmRemove && tree && (
        <Confirm
          title={`Remove the worktree of cs-${s.id}?`}
          detail={`Its folder goes; the branch ${tree.branch} stays. Refused while it has uncommitted changes.`}
          confirmLabel="Remove"
          destructive
          onConfirm={() => {
            setConfirmRemove(false)
            void remove()
          }}
          onCancel={() => setConfirmRemove(false)}
        />
      )}
    </>
  )
}
