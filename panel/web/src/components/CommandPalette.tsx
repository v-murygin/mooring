import { Command } from 'cmdk'
import { useEffect, useRef, useState } from 'react'
import { useLocation, useMatch, useNavigate } from 'react-router-dom'

import {
  archiveSession, getSession, unarchiveSession,
  type SessionDetail, type SessionRow,
} from '@/api/sessions'
import { ForkDialog } from '@/components/ForkDialog'
import { ShortcutsSheet } from '@/components/ShortcutsSheet'
import { useSessionTabs } from '@/components/SessionTabs'
import { sessionTitle } from '@/components/SessionHeader'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { dropPaletteSessions, sessionsForPalette } from '@/lib/paletteSessions'
import { markAllRead } from '@/lib/seen'
import { setPaletteOpen, usePaletteOpen } from '@/lib/shortcuts'
import { applyTheme, type ThemeChoice } from '@/lib/theme'
import { statusLabel, toneText } from '@/lib/tone'
import { cn } from '@/lib/utils'

type Action = { id: string; label: string; run: () => void | Promise<void> }

const itemClass = cn(
  'flex min-h-9 cursor-pointer items-center justify-between gap-3 rounded-md px-3 py-2 text-body coarse:min-h-11',
  'data-[selected=true]:bg-well',
)
const groupClass = '[&_[cmdk-group-heading]]:px-3 [&_[cmdk-group-heading]]:py-1.5 [&_[cmdk-group-heading]]:text-meta [&_[cmdk-group-heading]]:font-medium [&_[cmdk-group-heading]]:text-muted-foreground'

/** The Cmd+K palette (spec P7): sessions and actions in one cmdk list inside
 *  a Radix Dialog. Opened by `lib/shortcuts` (mod+K) from anywhere, even a
 *  text box. Enter runs; Esc closes and focus goes back where it was.
 *
 *  Fork opens the same `ForkDialog` as Session info (spec P10), on the
 *  session detail the palette read when it opened. The dialog outlives the
 *  palette, and goes when the route changes (a started fork opens its new
 *  session), so it never comes back over the new one. */
export function CommandPalette() {
  return (
    <>
      <Palette />
      <ShortcutsSheet />
    </>
  )
}

function Palette() {
  const open = usePaletteOpen()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const onSession = useMatch('/sessions/:id')
  const sessionId = onSession ? Number(onSession.params.id) : null
  const tabs = useSessionTabs()

  const [rows, setRows] = useState<SessionRow[] | null>(null)
  const [detail, setDetail] = useState<SessionDetail['session'] | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [forking, setForking] = useState<SessionDetail['session'] | null>(null)
  // Fork picked: the dialog opens once the palette has shut and handed focus
  // back, so the dialog's own return lands there too, not on the gone input.
  const forkNext = useRef<SessionDetail['session'] | null>(null)
  const alive = useRef(true)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])

  // Fetched on open, never while shut.
  useEffect(() => {
    if (!open) return
    setQuery('')
    setFailed(null)
    setDetail(null)
    sessionsForPalette().then((r) => alive.current && setRows(r), () => alive.current && setRows([]))
    if (sessionId !== null) {
      getSession(sessionId).then((d) => alive.current && setDetail(d.session), () => {})
    }
  }, [open, sessionId])

  // A palette (or its fork dialog) left open follows the route: it closes
  // when the route changes.
  const shownAt = useRef(pathname)
  useEffect(() => {
    if (shownAt.current !== pathname) {
      setPaletteOpen(false)
      forkNext.current = null
      setForking(null)
    }
    shownAt.current = pathname
  }, [pathname])

  function go(to: string) {
    setPaletteOpen(false)
    navigate(to)
  }
  const theme = (choice: ThemeChoice, label: string): Action => ({
    id: `theme-${choice}`, label: `Theme: ${label}`, run: () => { applyTheme(choice); setPaletteOpen(false) },
  })

  const actions: Action[] = [
    { id: 'new', label: 'New session', run: () => go('/new') },
    { id: 'machines', label: 'Machines', run: () => go('/machines') },
    { id: 'schedules', label: 'Schedules', run: () => go('/schedules') },
    { id: 'health', label: 'Health', run: () => go('/health') },
    { id: 'settings', label: 'Settings', run: () => go('/settings') },
    theme('light', 'Light'),
    theme('dark', 'Dark'),
    theme('system', 'System'),
    {
      id: 'mark-read', label: 'Mark all read',
      run: async () => {
        markAllRead(rows ?? await sessionsForPalette())
        setPaletteOpen(false)
      },
    },
  ]

  // Session actions: only on a session route, and what the session allows.
  if (sessionId !== null && detail && detail.id === sessionId) {
    const attempt = (fn: () => Promise<unknown>) => async () => {
      try {
        await fn()
        dropPaletteSessions()
        setPaletteOpen(false)
      } catch (err) {
        setFailed(err instanceof Error ? err.message : 'The request failed')
      }
    }
    if (detail.archived_at) {
      actions.push({ id: 'unarchive', label: 'Unarchive this session', run: attempt(() => unarchiveSession(sessionId)) })
    } else if (detail.state === 'ended') {
      actions.push({ id: 'archive', label: 'Archive this session', run: attempt(() => archiveSession(sessionId)) })
    }
    actions.push({ id: 'duplicate', label: 'Duplicate this session', run: () => go(`/new?duplicate=${sessionId}`) })
    if (detail.claude_session_id) {
      const source = detail
      actions.push({ id: 'fork', label: 'Fork this session', run: () => {
        forkNext.current = source
        dropPaletteSessions()
        setPaletteOpen(false)
      } })
    }
  }
  if (tabs?.available.includes('changes')) {
    actions.push({ id: 'changes', label: 'Changes', run: () => { tabs.openTab('changes'); setPaletteOpen(false) } })
  }

  return (
    <>
      <Dialog open={open} onOpenChange={setPaletteOpen}>
        <DialogContent
          className="gap-0 p-0 md:top-[20%] md:translate-y-0"
          onCloseAutoFocus={() => {
            if (forkNext.current) setForking(forkNext.current)
            forkNext.current = null
          }}
        >
          <DialogTitle className="sr-only">Command palette</DialogTitle>
          <DialogDescription className="sr-only">Search sessions and actions, Enter runs the one selected.</DialogDescription>
          <Command label="Search sessions and actions" className="flex min-h-0 flex-col">
            <Command.Input
              value={query}
              onValueChange={setQuery}
              placeholder="Search sessions and actions"
              className="h-12 w-full border-b border-border bg-transparent px-4 pr-12 text-body outline-none placeholder:text-muted-foreground"
            />
            <Command.List className="max-h-[50dvh] overflow-y-auto overscroll-contain p-2">
              <Command.Empty className="px-3 py-6 text-center text-body text-muted-foreground">Nothing matches.</Command.Empty>
              {failed && <p role="alert" className={cn('px-3 py-2 text-body', toneText.bad)}>{failed}</p>}
              <Command.Group heading="Sessions" className={groupClass}>
                {(rows ?? []).map((r) => (
                  <Command.Item
                    key={r.id}
                    value={`session ${r.id} ${sessionTitle(r)} ${r.machine_name} ${statusLabel(r.display_state)}`}
                    onSelect={() => go(`/sessions/${r.id}`)}
                    className={itemClass}
                  >
                    <span className="min-w-0 truncate font-medium">{sessionTitle(r)}</span>
                    <span className="shrink-0 truncate text-meta text-muted-foreground">
                      {r.machine_name} - {statusLabel(r.display_state)}
                    </span>
                  </Command.Item>
                ))}
              </Command.Group>
              <Command.Group heading="Actions" className={groupClass}>
                {actions.map((a) => (
                  <Command.Item key={a.id} value={`action ${a.label}`} onSelect={() => void a.run()} className={itemClass}>
                    {a.label}
                  </Command.Item>
                ))}
              </Command.Group>
            </Command.List>
          </Command>
        </DialogContent>
      </Dialog>
      {forking && <ForkDialog session={forking} onCancel={() => setForking(null)} />}
    </>
  )
}
