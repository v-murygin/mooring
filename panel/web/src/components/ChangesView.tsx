import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { ChevronRight, FileDiff as FileDiffIcon, FolderGit2, RefreshCw, WifiOff } from 'lucide-react'

import { ApiError } from '@/api/client'
import {
  getChanges, getDiff, type ChangedFile, type Changes, type FileDiff, type SessionRow,
} from '@/api/sessions'
import { DiffView } from '@/components/DiffView'
import { EmptyState } from '@/components/EmptyState'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { Button } from '@/components/ui/button'
import { toneText } from '@/lib/tone'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { cn, folderLeaf } from '@/lib/utils'

/** While the session runs, the list is read again this often. */
const RUNNING_REFRESH_MS = 30_000
const WIDE = '(min-width: 768px)'

const STATUS_WORD: Record<string, string> = {
  M: 'modified', A: 'added', D: 'deleted', R: 'renamed', C: 'copied', T: 'type changed',
  U: 'unmerged', '?': 'untracked',
}

/** "4 files, +120 -33": a binary file counts as a file and adds no lines. */
export function ChangesSummary({ files }: { files: ChangedFile[] }) {
  let added = 0
  let removed = 0
  for (const f of files) {
    added += f.added ?? 0
    removed += f.removed ?? 0
  }
  return <>{`${files.length} ${files.length === 1 ? 'file' : 'files'}, +${added} -${removed}`}</>
}

type Failure = { kind: 'empty' | 'notice' | 'offline'; text: string }

/** What a refused agent query says: the relay's 503 and 504,
 *  the agent's reasons as the shim's 409 detail, anything else verbatim. */
function failure(err: unknown): Failure {
  if (!(err instanceof ApiError)) return { kind: 'notice', text: 'core did not answer' }
  if (err.status === 503) return { kind: 'offline', text: 'The changes show when the Mac is back' }
  if (err.status === 504) return { kind: 'notice', text: 'No answer from the Mac - Refresh' }
  switch (err.detail) {
    case 'not_a_repo': return { kind: 'empty', text: 'Not a git repository' }
    case 'no_folder': return { kind: 'notice', text: "The session's folder is not on the Mac" }
    case 'outside_roots': return { kind: 'notice', text: "The session's folder is outside the Mac's roots" }
    case 'timeout': return { kind: 'notice', text: 'git did not answer in time - Refresh' }
    case 'git_failed': return { kind: 'notice', text: 'git failed - Refresh' }
    default: {
      const text = err.detail || err.message
      // A code with no words of its own here (bad_path, not_a_file, unknown_op...)
      // means nothing to the owner as it is.
      if (!text || /^[a-z_]+$/.test(text)) return { kind: 'notice', text: 'The Mac refused it - Refresh' }
      return { kind: 'notice', text }
    }
  }
}

/** The Changes tab: the git changes of the session's folder, read
 *  from its Mac when the tab opens, again when the session goes `idle` or
 *  `ended`, every 30 s while it is `running`, and on Refresh. Mounted only
 *  while its tab is open, so nothing here outlives a tab switch.
 *
 *  A row opens its file's diff under it: one at a time on a phone, any
 *  number from 768. An open diff is read again after each new list. */
export function ChangesView({ session, offlineHelp = null }: {
  session: SessionRow
  /** What to check about the Mac, under the offline state as in the chat. */
  offlineHelp?: ReactNode
}) {
  const id = session.id
  const [changes, setChanges] = useState<Changes | null>(null)
  const [error, setError] = useState<Failure | null>(null)
  const [busy, setBusy] = useState(true)
  const [version, setVersion] = useState(0)
  const [open, setOpen] = useState<string[]>([])
  const wide = useMediaQuery(WIDE)
  // Only the newest answer is shown: a slow one never overwrites a later one.
  const seq = useRef(0)

  const load = useCallback(async () => {
    const n = ++seq.current
    setBusy(true)
    try {
      const next = await getChanges(id)
      if (n !== seq.current) return
      setChanges(next)
      setError(null)
      setVersion((v) => v + 1)
    } catch (err) {
      if (n !== seq.current) return
      setError(failure(err))
    } finally {
      if (n === seq.current) setBusy(false)
    }
  }, [id])

  useEffect(() => {
    void load()
  }, [load])

  // A turn that ends is when the files have settled: idle, or ended.
  const state = session.state
  const lastState = useRef(state)
  useEffect(() => {
    const was = lastState.current
    lastState.current = state
    if (was !== state && (state === 'idle' || state === 'ended')) void load()
  }, [state, load])

  // While the Mac is offline the tab asks again on the same beat, so it fills in on
  // its own when the Mac is back.
  const offline = error?.kind === 'offline'
  useEffect(() => {
    if (state !== 'running' && !offline) return
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void load()
    }, RUNNING_REFRESH_MS)
    return () => window.clearInterval(timer)
  }, [state, offline, load])

  function toggle(path: string) {
    setOpen((was) => was.includes(path)
      ? was.filter((p) => p !== path)
      : wide ? [...was, path] : [path])
  }

  const files = changes?.files ?? []

  // An offline Mac is the chat's empty state, in the middle of the tab; the header says
  // it too, and there is nothing to refresh.
  if (error?.kind === 'offline') {
    return (
      <div className="mx-auto flex min-h-full w-full max-w-[800px] flex-col items-center justify-center px-4 pb-[12vh] pt-6">
        <EmptyState icon={WifiOff} action={offlineHelp}>{error.text}</EmptyState>
      </div>
    )
  }

  return (
    <div className="mx-auto flex w-full min-w-0 max-w-[800px] flex-col gap-3 px-4 py-4 md:px-6">
      <div className="flex min-w-0 items-center gap-3">
        {changes && (
          <div className="flex min-w-0 flex-1 flex-col">
            <p className="flex min-w-0 items-baseline gap-2" translate="no">
              <span className="machine truncate text-body font-semibold">{folderLeaf(changes.repo)}</span>
              <span className="machine truncate text-meta text-muted-foreground">
                {changes.branch ?? changes.head?.slice(0, 7) ?? ''}
              </span>
            </p>
            <p className="num text-meta text-muted-foreground"><ChangesSummary files={files} /></p>
          </div>
        )}
        <Button variant="ghost" size="sm" className="ml-auto shrink-0" disabled={busy} onClick={() => void load()}>
          <RefreshCw aria-hidden="true" strokeWidth={1.75} className={cn(busy && 'motion-safe:animate-spin')} />
          Refresh
        </Button>
      </div>

      {error?.kind === 'notice' && <Notice tone="warn">{error.text}</Notice>}
      {error?.kind === 'empty' && <EmptyState icon={FolderGit2}>{error.text}</EmptyState>}
      {!changes && !error && <Loading what="Reading the changes" level="block" />}
      {changes && !error && files.length === 0 && <EmptyState icon={FileDiffIcon}>No changes</EmptyState>}

      {changes && error?.kind !== 'empty' && files.length > 0 && (
        <ul className="overflow-hidden rounded-lg bg-card">
          {files.map((file) => (
            <FileRow
              key={file.path}
              sessionId={id}
              file={file}
              open={open.includes(file.path)}
              version={version}
              onToggle={() => toggle(file.path)}
            />
          ))}
        </ul>
      )}
      {changes?.truncated && (
        <p className="px-1 text-meta text-muted-foreground">Showing the first {files.length} files</p>
      )}
    </div>
  )
}

function FileRow({ sessionId, file, open, version, onToggle }: {
  sessionId: number
  file: ChangedFile
  open: boolean
  version: number
  onToggle: () => void
}) {
  const panelId = useId()
  const slash = file.path.lastIndexOf('/')
  const folder = slash >= 0 ? file.path.slice(0, slash + 1) : ''
  const name = file.path.slice(slash + 1)
  const word = STATUS_WORD[file.status]

  return (
    <li className="group/item relative flex flex-col">
      <span aria-hidden="true" className="pointer-events-none absolute left-4 right-0 top-0 h-px bg-border group-first/item:hidden" />
      <button
        type="button"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        onClick={onToggle}
        className="flex min-h-11 min-w-0 items-center gap-2 px-4 text-left transition-colors duration-[80ms] hover:bg-well/50 active:bg-well focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring coarse:min-h-12"
      >
        <span className="w-5 shrink-0 text-center font-mono text-meta text-muted-foreground" translate="no">
          <span aria-hidden={word ? true : undefined}>{file.status}</span>
          {word && <span className="sr-only">{word}</span>}
        </span>
        <span className="flex min-w-0 flex-1 font-mono text-meta" translate="no">
          {folder && <span className="min-w-0 truncate text-muted-foreground">{folder}</span>}
          <span className="shrink-0 text-body text-foreground">{name}</span>
        </span>
        <span className="num flex shrink-0 gap-2 text-caption">
          {file.binary || file.added === null
            ? <span className="text-muted-foreground">binary</span>
            : (
              <>
                <span className={toneText.good}>+{file.added}</span>
                <span className={toneText.bad}>-{file.removed ?? 0}</span>
              </>
            )}
        </span>
        <ChevronRight
          aria-hidden="true"
          strokeWidth={1.75}
          className={cn('size-4 shrink-0 text-subtle transition-transform duration-150 motion-reduce:transition-none', open && 'rotate-90')}
        />
      </button>
      {open && (
        <div id={panelId} className="min-w-0 border-t border-border">
          <FileDiffPanel sessionId={sessionId} path={file.path} version={version} />
        </div>
      )}
    </li>
  )
}

function FileDiffPanel({ sessionId, path, version }: { sessionId: number; path: string; version: number }) {
  const [diff, setDiff] = useState<FileDiff | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    getDiff(sessionId, path).then(
      (next) => {
        if (!live) return
        setDiff(next)
        setError(null)
      },
      (err: unknown) => {
        if (live) setError(failure(err).text)
      },
    )
    return () => { live = false }
  }, [sessionId, path, version])

  if (error) return <div className="p-3"><Notice tone="warn">{error}</Notice></div>
  if (!diff) return <div className="px-4 py-3"><Loading what="Reading the diff" level="block" /></div>
  return <DiffView diff={diff} />
}
