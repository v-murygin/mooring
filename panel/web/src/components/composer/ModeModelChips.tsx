// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/AgentInput.tsx (MIT)

import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ChevronDown, Cpu, Loader2, Shield, type LucideIcon } from 'lucide-react'

import { useLiveFacts } from '@/chat/derive'
import { useComposer } from '@/components/composer/ComposerContext'
import { Confirm } from '@/components/Confirm'
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuLabel, DropdownMenuRadioGroup, DropdownMenuRadioItem,
  DropdownMenuSeparator, DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { modelAlias } from '@/lib/contextWindow'
import { restartSession, useModelRestart } from '@/lib/modelRestart'
import { modeWord, reachableModes } from '@/lib/modes'
import { EFFORTS, MODELS, withCurrent } from '@/lib/sessionOptions'
import { cn } from '@/lib/utils'

/** The agent's refusals that say something of their own; every other reason
 *  (`not_confirmed`, `offline`, `tmux_refused`, `forbidden`...) gets the
 *  catch-all. */
function refusal(reason: string | undefined, target: string): string {
  if (reason === 'mode_unreachable') {
    return `${modeWord(target)} is not in this session's mode cycle - it was started without it`
  }
  if (reason === 'dialog_open') return 'Off while a dialog is open'
  if (reason === 'mode_unknown') return 'Could not read the mode on screen - check the terminal'
  return 'Not confirmed - check the terminal'
}

const CHIP = cn(
  'inline-flex h-8 min-w-0 shrink items-center gap-1 rounded-full bg-card px-2.5 text-caption text-muted-foreground',
  'hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
  'disabled:opacity-60 disabled:hover:text-muted-foreground coarse:h-11',
)

function Chip({ icon: Icon, busy, label, disabled, title, children }: {
  icon: LucideIcon
  busy: boolean
  label: string
  disabled: boolean
  title?: string
  children: ReactNode
}) {
  const Glyph = busy ? Loader2 : Icon
  return (
    <DropdownMenuTrigger asChild>
      <button type="button" aria-label={label} aria-busy={busy || undefined} title={title} disabled={disabled} className={CHIP}>
        <Glyph
          aria-hidden="true"
          strokeWidth={1.75}
          className={cn('size-3.5 shrink-0', busy && 'motion-safe:animate-spin')}
        />
        {/* Truncated only where a narrow window with a mouse also shows the
            send hint; a phone hides the hint and keeps the whole word. */}
        <span className="min-w-0 truncate">{children}</span>
        <ChevronDown aria-hidden="true" strokeWidth={1.75} className="hidden size-3.5 shrink-0 sm:block" />
      </button>
    </DropdownMenuTrigger>
  )
}

type Restart = { model: string; effort: string }

/** The composer's mode and model chips (spec P2), for the writer of a
 *  platform or local session on agent 0.4.0+; nothing otherwise.
 *
 *  Mode: the live mode (the transcript's newest) over the row's launch mode.
 *  A pick goes as Shift+Tab presses on the Mac (`setMode`), and the chip then
 *  shows the mode the agent read on screen after them - Shift+Tab writes no
 *  transcript line (spike S7), so that acked mode stands until the
 *  transcript's mode moves from what it was at the ack. A refusal says why in
 *  the composer's note line.
 *
 *  Model and effort: Claude Code saves a typed `/model` or `/effort` as the
 *  Mac's default (spike S2), so they are never typed. A pick asks first and
 *  then restarts the session - stop, then resume the same conversation with
 *  the new model or effort and the mode on the chip. Only while the session is
 *  idle or waiting, so no turn is cut; an open dialog closes if a turn starts.
 *  The restart runs in `lib/modelRestart`, so it outlives this chip, which
 *  unmounts when the row ends; the Session frame says its progress and
 *  outcome. After it, the row's model shows as "next reply" until a reply on
 *  it arrives. */
export function ModeModelChips() {
  const { session, features } = useComposer()
  if (!features || session.origin === 'external') return null
  return <Chips />
}

function Chips() {
  const { session, socket, writer, offline, note } = useComposer()
  const live = useLiveFacts()
  const liveMode = useRef(live.permissionMode)
  useEffect(() => { liveMode.current = live.permissionMode })

  const [held, setHeld] = useState<{ mode: string; at: string | null } | null>(null)
  const [switching, setSwitching] = useState(false)
  const [ask, setAsk] = useState<Restart | null>(null)
  const restart = useModelRestart(session.id)
  const restarting = restart.busy !== null

  useEffect(() => {
    if (held && live.permissionMode !== held.at) setHeld(null)
  }, [held, live.permissionMode])

  const mode = (held && held.at === live.permissionMode ? held.mode : null)
    ?? live.permissionMode ?? session.permission_mode ?? 'manual'
  // After a restart the row holds the new model while the transcript's last
  // reply is still the old one's (the platform never types /model, S2): the
  // chip says the row's, as the next reply's, until a reply on it arrives.
  const rowAlias = modelAlias(session.model)
  const liveAlias = modelAlias(live.model)
  const nextReply = rowAlias !== null && MODELS.includes(rowAlias) && liveAlias !== null && liveAlias !== rowAlias
  const model = restart.model ?? (nextReply ? rowAlias : liveAlias ?? session.model ?? '')
  const effort = session.effort ?? 'high'
  const settled = session.state === 'idle' || session.state === 'needs_input'
  const canRestart = writer && !offline && settled && !restarting

  // The question was answered elsewhere and a turn began (or the Mac went
  // away): a restart now would cut it, so the dialog goes.
  useEffect(() => {
    if (ask === null || canRestart) return
    setAsk(null)
    if (!settled) note('It started working - try again when it is idle')
  }, [ask, canRestart, settled, note])

  async function pickMode(target: string) {
    if (target === mode || switching) return
    setSwitching(true)
    const result = await socket.setMode(target)
    setSwitching(false)
    if (result.mode !== null) setHeld({ mode: result.mode, at: liveMode.current })
    if (!result.ok) note(refusal(result.reason, target))
  }

  function choose(next: Restart) {
    if (next.model === model && next.effort === effort) return
    setAsk(next)
  }

  function confirmRestart(next: Restart) {
    setAsk(null)
    // Its progress and outcome are said under the session's header: this
    // chip unmounts once the row ends.
    void restartSession(session.id, session.machine_name, { ...next, permission_mode: mode })
  }

  return (
    <div className="flex min-w-0 items-center gap-1">
      <DropdownMenu>
        <Chip
          icon={Shield}
          busy={switching}
          label={`Permission mode: ${modeWord(mode)}`}
          disabled={!writer || offline || switching || restarting}
        >
          {modeWord(mode)}
        </Chip>
        <DropdownMenuContent align="start" className="w-48">
          <DropdownMenuLabel>Permission mode</DropdownMenuLabel>
          <DropdownMenuRadioGroup value={mode} onValueChange={(v) => { void pickMode(v) }}>
            {reachableModes(session.permission_mode).map((m) => (
              <DropdownMenuRadioItem key={m} value={m}>{modeWord(m)}</DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
        </DropdownMenuContent>
      </DropdownMenu>
      {/* Not modal: the pick opens the confirmation, which takes the focus
          the closing menu would otherwise hand back to its trigger. */}
      <DropdownMenu modal={false}>
        <Chip
          icon={Cpu}
          busy={restarting}
          label={`Model: ${model}${nextReply && !restarting ? ' (next reply)' : ''}, effort ${effort}${restarting ? ', restarting' : ''}`}
          disabled={!canRestart}
          title={settled ? undefined : 'Changing the model restarts the session - only while it is idle or waiting'}
        >
          {model}
          {/* A phone keeps the icon and the word (spec P2); the effort is in the menu. */}
          {nextReply && !restarting
            ? <span className="text-muted-foreground"> · next reply</span>
            : <span className="hidden sm:inline"> · {restarting ? 'restarting' : effort}</span>}
        </Chip>
        <DropdownMenuContent align="start" className="w-52">
          <DropdownMenuLabel>Model</DropdownMenuLabel>
          <DropdownMenuRadioGroup value={model} onValueChange={(v) => choose({ model: v, effort })}>
            {withCurrent(MODELS, model).map((m) => <DropdownMenuRadioItem key={m} value={m}>{m}</DropdownMenuRadioItem>)}
          </DropdownMenuRadioGroup>
          <DropdownMenuSeparator />
          <DropdownMenuLabel>Effort</DropdownMenuLabel>
          <DropdownMenuRadioGroup value={effort} onValueChange={(v) => choose({ model, effort: v })}>
            {withCurrent(EFFORTS, effort).map((e) => <DropdownMenuRadioItem key={e} value={e}>{e}</DropdownMenuRadioItem>)}
          </DropdownMenuRadioGroup>
          <DropdownMenuSeparator />
          <p className="px-2 py-1.5 text-caption text-muted-foreground">A change restarts the session</p>
        </DropdownMenuContent>
      </DropdownMenu>
      {/* The dialog is portalled out of the DOM but not out of React: its
          submit would bubble on to the composer's form and send the draft. */}
      {ask && (
        <div className="contents" onSubmit={(e) => e.stopPropagation()}>
          <Confirm
            title={`Restart cs-${session.id} ${ask.model !== model ? `on ${ask.model}` : `at ${ask.effort} effort`}?`}
            detail={`It stops and resumes the same conversation on ${ask.model}, ${ask.effort} effort, in ${modeWord(mode)} mode. The next reply reads the whole conversation again, so it is slower.`}
            confirmLabel="Restart"
            onConfirm={() => confirmRestart(ask)}
            onCancel={() => setAsk(null)}
          />
        </div>
      )}
    </div>
  )
}
