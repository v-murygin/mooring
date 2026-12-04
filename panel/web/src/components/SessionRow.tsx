// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/FlatSessionRow.tsx (MIT)
// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/utils/flatSessionRowPresentation.ts (MIT)
// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/SessionActionsPopover.tsx (MIT)

import { useEffect, useState } from 'react'
import {
  Archive, ArchiveRestore, Check, Cloud, Copy, ExternalLink, FolderOpen, PenLine, Moon, SquareArrowOutUpRight, SquareTerminal, TriangleAlert, WifiOff,
  type LucideIcon,
} from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'

import { archiveSession, unarchiveSession, type SessionOrigin, type SessionRow as Row } from '@/api/sessions'
import { Age } from '@/components/Age'
import { Lamp } from '@/components/Lamp'
import { ProjectAvatar } from '@/components/ProjectAvatar'
import { modelEffort, projectName, sessionTitle } from '@/components/SessionHeader'
import { ShimmerText } from '@/components/ShimmerText'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { durationLabel } from '@/lib/age'
import { copyText } from '@/lib/clipboard'
import { hasDraft } from '@/lib/drafts'
import { listTime } from '@/lib/listTime'
import { PR_LABEL, prTone } from '@/lib/pr'
import { statusLabel, toneText } from '@/lib/tone'
import { cn } from '@/lib/utils'

const ORIGIN_ICON: Record<SessionOrigin, LucideIcon> = {
  platform: Cloud,
  local: SquareTerminal,
  external: ExternalLink,
}

const OFFLINE = 'unknown - machine offline'
const ASLEEP = 'unknown - machine asleep'

/** How long the row says what a menu copy did. */
const COPY_NOTE_MS = 2000

/** The first line of the open question, when the session waits on one. */
function question(row: Row): string | null {
  const text = row.markers[0]?.text
  return text ? text.split('\n')[0].trim() || null : null
}

/** The corner stamp's full reading, for `title=`: the glance is `listTime`,
 *  the fact is how long ago, in the panel's one duration shape. */
function lastActivity(iso: string | null): string | undefined {
  if (!iso) return undefined
  const at = Date.parse(iso)
  if (Number.isNaN(at)) return undefined
  return `Last activity ${durationLabel(Math.floor(Math.max(0, Date.now() - at) / 60_000))} ago`
}

/** What the row draws for its state (Happy's flatSessionRowPresentation): the
 *  two signals never both show. Waiting on you swaps the corner stamp for the
 *  orange dot; working shimmers the title; ended, or a Mac that went silent,
 *  fades the row. Idle on a live Mac is drawn plain - a quiet session is
 *  ordinary work you can pick back up, not a dead one. */
function presentation(state: string) {
  const faded = state === 'ended' || state === OFFLINE || state === ASLEEP
  return {
    faded,
    offline: state === OFFLINE,
    asleep: state === ASLEEP,
    asking: !faded && state === 'needs_input',
    working: !faded && (state === 'starting' || state === 'running'),
  }
}

/** One session in a list: an `<li>` whose ONE link covers the whole row and is named by
 *  the title alone. Every value the row has is in its DOM (`sr-only` where the drawing
 *  already says it); `data-state` keeps the raw display state. Faded rows grey the avatar
 *  and mute the title, never a whole-row opacity (muted at 60% falls under 4.5:1).
 *  `compact` is the sidebar. A right-click opens Open / Open in new tab / Copy id / Copy
 *  folder, and the row says whether a copy landed. */
export function SessionRow({ row, current = false, compact = false, unread = false, onChanged }: {
  row: Row
  current?: boolean
  compact?: boolean
  /** Finished something since this browser last looked. The list
   *  decides it (`isUnread`); an orange row never also shows it. */
  unread?: boolean
  /** An archive or unarchive went through: the list reads again. */
  onChanged?: () => void
}) {
  const navigate = useNavigate()
  const [menuAt, setMenuAt] = useState<{ x: number; y: number } | null>(null)
  const archived = Boolean(row.archived_at)
  const look = presentation(row.display_state)
  // An archived row (the Archived view) is a finished one, drawn faded.
  if (archived) look.faded = true
  const draft = hasDraft(row.id)
  const blue = unread && !look.asking
  const canArchive = row.state === 'ended' && !archived
  const OriginIcon = ORIGIN_ICON[row.origin] ?? Cloud
  const project = projectName(row)
  const title = sessionTitle(row)
  const ask = look.asking ? question(row) : null
  // An external row has no model of its own: no "- / -" token for it.
  const hasModel = row.model !== null || row.effort !== null
  const href = `/sessions/${row.id}`

  const [copyNote, setCopyNote] = useState<{ ok: boolean; text: string } | null>(null)
  useEffect(() => {
    if (!copyNote) return
    const timer = window.setTimeout(() => setCopyNote(null), COPY_NOTE_MS)
    return () => window.clearTimeout(timer)
  }, [copyNote])

  function copy(text: string, what: string) {
    void copyText(text).then((ok) => setCopyNote(ok ? { ok: true, text: `Copied ${what}` } : { ok: false, text: 'Not copied' }))
  }

  function toggleArchive() {
    const run = archived ? unarchiveSession : archiveSession
    run(row.id).then(
      () => onChanged?.(),
      () => setCopyNote({ ok: false, text: archived ? 'Not unarchived' : 'Not archived' }),
    )
  }

  return (
    <li
      data-state={row.display_state}
      data-faded={look.faded ? 'true' : 'false'}
      data-unread={blue ? 'true' : undefined}
      onContextMenu={(event) => {
        // The menu is portalled but still a React child: a right-click inside
        // it bubbles here and must not move it.
        if (!event.currentTarget.contains(event.target as Node)) return
        event.preventDefault()
        setMenuAt({ x: event.clientX, y: event.clientY })
      }}
      className={cn(
        'relative rounded-md hover:bg-well/50',
        current && 'bg-well hover:bg-well',
        // The hairline between rows starts at the text column (Happy).
        "before:pointer-events-none before:absolute before:right-0 before:top-0 before:border-t-hairline before:border-border before:content-[''] first:before:hidden",
        compact ? 'before:left-[3.25rem]' : 'before:left-16',
      )}
    >
      <div className={cn('flex min-w-0 items-center gap-3 px-3', compact ? 'py-2' : 'py-2.5')}>
        <ProjectAvatar seed={`${row.machine_id}:${row.cwd}`} name={project} size={compact ? 28 : 40} faded={look.faded} />

        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <div className="flex min-w-0 items-center gap-2">
            <Link
              to={href}
              aria-current={current ? 'page' : undefined}
              className={cn(
                'min-w-0 flex-1 truncate font-semibold outline-none',
                compact ? 'text-body' : 'text-lead',
                'after:absolute after:inset-0 after:z-[1] after:rounded-md focus-visible:after:ring-2 focus-visible:after:ring-ring focus-visible:after:ring-inset',
                look.faded ? 'text-muted-foreground' : 'text-foreground',
              )}
            >
              {look.working ? <ShimmerText>{title}</ShimmerText> : title}
            </Link>
            <span className="relative flex shrink-0 items-center" title={lastActivity(row.last_activity_at)}>
              {look.asking ? (
                <>
                  {draft && (
                    <>
                      <PenLine aria-hidden="true" strokeWidth={1.75} className="mr-1 size-3.5 text-muted-foreground" />
                      <span className="sr-only">draft</span>
                    </>
                  )}
                  <Lamp tone="blocked" size="lg" />
                  <span className="sr-only">{statusLabel('needs_input')}</span>
                </>
              ) : (
                <>
                  {draft && (
                    <>
                      <PenLine aria-hidden="true" strokeWidth={1.75} className="mr-1 size-3.5 text-muted-foreground" />
                      <span className="sr-only">draft</span>
                    </>
                  )}
                  {blue && (
                    <>
                      <span className="mr-1.5 inline-flex"><Lamp tone="running" size="lg" /></span>
                      <span className="sr-only">unread</span>
                    </>
                  )}
                  {!look.offline && !look.asleep && <span className="sr-only">{statusLabel(row.display_state)}</span>}
                  <span aria-hidden="true" className="num text-caption font-normal text-muted-foreground">
                    {listTime(row.last_activity_at)}
                  </span>
                </>
              )}
              <span className="sr-only">, last activity <Age iso={row.last_activity_at} /></span>
            </span>
          </div>

          <div className="flex min-w-0 items-center gap-2 text-meta text-muted-foreground">
            <p className="relative min-w-0 flex-1 truncate">
              <OriginIcon aria-hidden="true" strokeWidth={1.75} className="mr-1 inline size-3.5 align-[-0.125rem]" />
              <span className="sr-only">{row.origin} </span>
              <span>{project}</span>
              <Dot />
              <span>{row.machine_name}</span>
              {hasModel && <><Dot /><span>{modelEffort(row)}</span></>}
              {row.account !== null && <><Dot /><span className="num">#{row.account}</span></>}
              <span className="sr-only">, started <Age iso={row.created_at} /></span>
            </p>
            {row.pr && row.pr_status && (
              // Above the row's covering link, so a tap opens the pull request, not the session.
              <a
                href={row.pr.url}
                target="_blank"
                rel="noreferrer"
                aria-label={`Pull request #${row.pr.number}: ${PR_LABEL[row.pr_status]}`}
                title={PR_LABEL[row.pr_status]}
                className={cn(
                  'num relative z-[2] inline-flex shrink-0 items-center hover:underline coarse:min-h-11 coarse:px-2',
                  toneText[prTone(row.pr_status)],
                )}
              >
                #{row.pr.number}
              </a>
            )}
            {copyNote && (
              <span
                aria-hidden="true"
                className={cn('inline-flex shrink-0 items-center gap-1', copyNote.ok ? 'text-muted-foreground' : 'text-st-warn')}
              >
                {copyNote.ok
                  ? <Check strokeWidth={1.75} className="size-3.5" />
                  : <TriangleAlert strokeWidth={1.75} className="size-3.5" />}
                {copyNote.ok ? 'Copied' : 'Not copied'}
              </span>
            )}
            {archived && (
              <button
                type="button"
                onClick={toggleArchive}
                className="relative z-[2] inline-flex shrink-0 items-center gap-1 rounded-md px-1.5 py-0.5 text-meta font-medium text-foreground hover:bg-well coarse:min-h-11 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                <ArchiveRestore aria-hidden="true" strokeWidth={1.75} className="size-3.5" />Unarchive
              </button>
            )}
            {look.offline && (
              <span className="inline-flex shrink-0 items-center gap-1 text-st-warn">
                <WifiOff aria-hidden="true" strokeWidth={1.75} className="size-3.5" />
                offline
              </span>
            )}
            {look.asleep && (
              <span className="inline-flex shrink-0 items-center gap-1 text-muted-foreground">
                <Moon aria-hidden="true" strokeWidth={1.75} className="size-3.5" />
                asleep
              </span>
            )}
          </div>
          {/* Always in the page, so a screen reader hears the copy land. */}
          <span role="status" className="sr-only">{copyNote?.text ?? ''}</span>

          {ask && <p className="truncate text-meta text-st-blocked">{ask}</p>}
        </div>
      </div>

      <DropdownMenu open={menuAt !== null} onOpenChange={(open) => { if (!open) setMenuAt(null) }}>
        {/* A zero-size anchor at the pointer: the menu opens where the click
            was, the way a desktop context menu does. */}
        <DropdownMenuTrigger asChild>
          <span
            aria-hidden="true"
            tabIndex={-1}
            className="pointer-events-none fixed size-0"
            style={menuAt ? { left: menuAt.x, top: menuAt.y } : undefined}
          />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="w-56" aria-label={`Actions for ${title}`}>
          <DropdownMenuGroup>
            <DropdownMenuItem onSelect={() => navigate(href)}>
              <SquareArrowOutUpRight aria-hidden="true" strokeWidth={1.75} />Open
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => { window.open(href, '_blank', 'noopener') }}>
              <ExternalLink aria-hidden="true" strokeWidth={1.75} />Open in new tab
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => copy(`cs-${row.id}`, 'session id')}>
              <Copy aria-hidden="true" strokeWidth={1.75} />Copy session id
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={() => copy(row.cwd, 'folder path')}>
              <FolderOpen aria-hidden="true" strokeWidth={1.75} />Copy folder path
            </DropdownMenuItem>
            {(canArchive || archived) && (
              <DropdownMenuItem onSelect={toggleArchive}>
                {archived
                  ? <ArchiveRestore aria-hidden="true" strokeWidth={1.75} />
                  : <Archive aria-hidden="true" strokeWidth={1.75} />}
                {archived ? 'Unarchive' : 'Archive'}
              </DropdownMenuItem>
            )}
          </DropdownMenuGroup>
        </DropdownMenuContent>
      </DropdownMenu>
    </li>
  )
}

/** The separator between the second line's values: a drawing, not a word. */
function Dot() {
  return <span aria-hidden="true" className="px-1">·</span>
}
