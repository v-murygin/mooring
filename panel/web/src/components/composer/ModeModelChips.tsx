// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/AgentInput.tsx (MIT)

import { useEffect, useState, type ReactNode } from 'react'
import { ChevronDown, Cpu, Loader2, Shield, TriangleAlert, type LucideIcon } from 'lucide-react'

import { useComposer } from '@/components/composer/ComposerContext'
import { Confirm } from '@/components/Confirm'
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuLabel, DropdownMenuRadioGroup, DropdownMenuRadioItem,
  DropdownMenuSeparator, DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { ModelRadioItems } from '@/components/ModelRadioItems'
import { effortLabel, effortsFor, modelChoices, modelsFor } from '@/lib/agentModels'
import { agentEntry, agentLabel, can, gatesWarning, modeChoices, modeWord } from '@/lib/agents'
import { restartSession, useModelRestart } from '@/lib/modelRestart'
import { DEFAULT_EFFORT, withCurrent } from '@/lib/sessionOptions'
import type { Ack } from '@/lib/sessionSocket'
import { toneText } from '@/lib/tone'
import { cn } from '@/lib/utils'

const CHIP = cn(
  'inline-flex h-9 min-w-0 shrink items-center gap-1 rounded-full bg-card px-2.5 text-caption text-muted-foreground',
  'hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
  'disabled:opacity-60 disabled:hover:text-muted-foreground coarse:h-11',
)

const NEXT_TURN = 'Takes effect next turn'

function Chip({ icon: Icon, busy, label, disabled, title, keep = false, children }: {
  icon: LucideIcon
  busy: boolean
  label: string
  disabled: boolean
  title?: string
  /** A short word that never truncates (the mode); the model's name gives way. */
  keep?: boolean
  children: ReactNode
}) {
  const Glyph = busy ? Loader2 : Icon
  return (
    <DropdownMenuTrigger asChild>
      <button type="button" aria-label={label} aria-busy={busy || undefined} title={title} disabled={disabled} className={cn(CHIP, keep && 'shrink-0')}>
        <Glyph
          aria-hidden="true"
          strokeWidth={1.75}
          className={cn('size-3.5 shrink-0', busy && 'motion-safe:animate-spin')}
        />
        {/* Below 480px the chip is its icon alone, the name is for a reader:
            the row never wraps and every control keeps one height. */}
        <span className="min-w-0 truncate max-[480px]:sr-only">{children}</span>
        <ChevronDown aria-hidden="true" strokeWidth={1.75} className="hidden size-3.5 shrink-0 sm:block" />
      </button>
    </DropdownMenuTrigger>
  )
}

/** What a mode, model or live effort change the Mac did not take says, by the ack's reason;
 *  any other reason leaves it unknown whether the change arrived. */
function refusal(ack: Ack, machine: string, agent: string, model?: string, effort?: string): string {
  switch (ack.reason) {
    case 'forbidden': return `Not allowed on ${machine}`
    case 'bad_mode': return 'Not a mode Mooring knows'
    case 'unknown_model': return `${machine} does not offer ${model}`
    case 'bad_effort': return `${machine} does not offer ${effort} effort for ${model}`
    case 'refused': return `${agent} did not take the change`
    case 'start_only': return `${agent} keeps its mode for the session - start a new one in another mode`
    case 'busy': return `${agent} is still starting - try again in a moment`
    case 'stale': return `Not changed - ${agent} stopped before it answered`
    case 'offline': return `Not changed - ${machine} is offline`
    case 'not_mapped': return 'Not changed - the agent does not know this session'
    case 'bad_frame': return 'Not changed - the panel sent a value the Mac does not take'
    default: return 'Not confirmed - check the chip again in a moment'
  }
}

/** The composer's mode and model chips, for a platform session on agent 0.4.0+.
 *
 *  Both read the row, which `agent.mode` and `agent.model` keep current. A mode or a model
 *  pick changes the running session at once, with no restart, and shows the pick until the
 *  Mac answers; a refusal says why and the chip goes back. The modes are the session agent's
 *  (Plan only with `plan_mode`), and an agent that runs shell commands without asking says so
 *  under them; the models and their efforts the Mac's own
 *  (`lib/agentModels`). With `live_effort` an effort pick is a model frame with the effort,
 *  as live as a model pick; without it the pick restarts the session through
 *  `lib/modelRestart` after a confirmation, only while it is idle or waiting. */
export function ModeModelChips() {
  const { session, features } = useComposer()
  if (!features || session.origin === 'external') return null
  return <Chips />
}

function Chips() {
  const { session, machine, socket, offline, note } = useComposer()
  const agent = session.agent
  const entry = agentEntry(machine, agent)
  // The session's own capabilities, else its agent's on the Mac until it has identified.
  const caps = { capabilities: session.capabilities ?? entry?.capabilities }
  const liveEffort = can(caps, 'live_effort')
  const name = agentLabel(agent)
  const warning = gatesWarning(agent, caps.capabilities)
  const word = (m: string) => modeWord(m, caps.capabilities)

  const [askEffort, setAskEffort] = useState<string | null>(null)
  // A pick is shown until the row says it (the Mac took it) or the Mac refuses it;
  // `waiting` while its ack is out.
  const [pendingMode, setPendingMode] = useState<string | null>(null)
  const [pendingModel, setPendingModel] = useState<string | null>(null)
  const [pendingEffort, setPendingEffort] = useState<string | null>(null)
  const [waiting, setWaiting] = useState<'mode' | 'model' | null>(null)
  // The ack said the pick takes effect with the next turn: the chip says so while it shows
  // the pick.
  const [nextMode, setNextMode] = useState(false)
  const [nextModel, setNextModel] = useState(false)
  const restart = useModelRestart(session.id)
  const restarting = restart.busy !== null
  if (pendingMode !== null && pendingMode === session.permission_mode) setPendingMode(null)
  if (pendingModel !== null && pendingModel === session.model) setPendingModel(null)
  if (pendingEffort !== null && pendingEffort === session.effort) setPendingEffort(null)

  const modeNext = nextMode && pendingMode !== null
  const modelNext = nextModel && (pendingModel !== null || pendingEffort !== null)
  const mode = pendingMode ?? session.permission_mode ?? 'ask'
  const model = pendingModel ?? session.model ?? ''
  const models = modelsFor(machine, agent)
  const modelLabel = models.find((m) => m.value === model)?.label || model
  const efforts = effortsFor(machine, agent, model)
  const effort = pendingEffort ?? session.effort ?? DEFAULT_EFFORT
  // A mode the agent does not keep is not offered; Plan needs `plan_mode` once it is known.
  const modes = modeChoices(entry, mode)
    .filter((m) => m !== 'plan' || m === mode || !caps.capabilities || can(caps, 'plan_mode'))
  const settled = session.state === 'idle' || session.state === 'needs_input'
  const canRestart = !offline && settled && !restarting

  // The question was answered elsewhere and a turn began (or the Mac went
  // away): a restart now would cut it, so the dialog goes.
  useEffect(() => {
    if (askEffort === null || canRestart) return
    setAskEffort(null)
    if (!settled) note('It started working - try again when it is idle')
  }, [askEffort, canRestart, settled, note])

  async function chooseMode(next: string) {
    if (next === mode) return
    setPendingMode(next)
    setNextMode(false)
    setWaiting('mode')
    const ack = await socket.setMode(next)
    setWaiting(null)
    if (ack.ok) {
      setNextMode(ack.next_turn === true)
      return
    }
    setPendingMode(null)
    note(refusal(ack, session.machine_name, name))
  }

  async function chooseModel(next: string) {
    if (next === model) return
    setPendingModel(next)
    setNextModel(false)
    setWaiting('model')
    const ack = await socket.setModel(next)
    setWaiting(null)
    if (ack.ok) {
      setNextModel(ack.next_turn === true)
      return
    }
    setPendingModel(null)
    note(refusal(ack, session.machine_name, name, next))
  }

  async function chooseEffort(next: string) {
    if (next === effort) return
    if (!liveEffort) {
      setAskEffort(next)
      return
    }
    setPendingEffort(next)
    setNextModel(false)
    setWaiting('model')
    const ack = await socket.setModel(model, next)
    setWaiting(null)
    if (ack.ok) {
      setNextModel(ack.next_turn === true)
      return
    }
    setPendingEffort(null)
    note(refusal(ack, session.machine_name, name, modelLabel, next))
  }

  function confirmRestart(next: string) {
    setAskEffort(null)
    // Its progress and outcome are said under the session's header: this
    // chip unmounts once the row ends.
    void restartSession(session.id, session.machine_name,
      { model, effort: next, permission_mode: mode }, `Restarting at ${effortLabel(next)} effort...`)
  }

  return (
    <div className="flex min-w-0 items-center gap-1">
      <DropdownMenu modal={false}>
        <Chip icon={Shield} busy={waiting === 'mode'} keep
          label={`Permission mode: ${word(mode)}${modeNext ? `, ${NEXT_TURN.toLowerCase()}` : ''}`}
          title={modeNext ? NEXT_TURN : undefined} disabled={offline || restarting}>
          {word(mode)}
          {modeNext && <span className="text-caption"> · next turn</span>}
        </Chip>
        <DropdownMenuContent align="start" className="w-52">
          <DropdownMenuLabel>Permission mode</DropdownMenuLabel>
          <DropdownMenuRadioGroup value={mode} onValueChange={(v) => { void chooseMode(v) }}>
            {modes.map((m) => (
              <DropdownMenuRadioItem key={m} value={m}>{word(m)}</DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
          {warning && (
            <>
              <DropdownMenuSeparator />
              <p className={cn('flex items-start gap-1.5 px-2 py-1.5 text-caption', toneText.warn)}>
                <TriangleAlert aria-hidden="true" strokeWidth={1.75} className="mt-0.5 size-3.5 shrink-0" />
                {warning}
              </p>
            </>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      {/* Not modal: an effort pick opens the confirmation, which takes the focus
          the closing menu would otherwise hand back to its trigger. */}
      <DropdownMenu modal={false}>
        <Chip
          icon={Cpu}
          busy={restarting || waiting === 'model'}
          label={`Model: ${modelLabel}${efforts.length ? `, effort ${effortLabel(effort)}` : ''}${restarting ? ', restarting' : ''}${modelNext ? `, ${NEXT_TURN.toLowerCase()}` : ''}`}
          title={modelNext ? NEXT_TURN : undefined}
          disabled={offline || restarting}
        >
          {modelLabel}
          {/* A phone keeps the icon and the word; the effort is in the menu. */}
          {(efforts.length > 0 || restarting) && (
            <span className="hidden sm:inline"> · {restarting ? 'restarting' : effortLabel(effort)}</span>
          )}
          {modelNext && <span className="text-caption"> · next turn</span>}
        </Chip>
        <DropdownMenuContent align="start" className="w-52">
          <DropdownMenuLabel>Model</DropdownMenuLabel>
          <ModelRadioItems choices={modelChoices(models, model)} value={model} onChange={(v) => { void chooseModel(v) }} />
          {efforts.length > 0 && (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuLabel>Effort</DropdownMenuLabel>
              <DropdownMenuRadioGroup value={effort} onValueChange={(v) => { void chooseEffort(v) }}>
                {withCurrent(efforts, effort).map((e) => (
                  <DropdownMenuRadioItem key={e} value={e} disabled={liveEffort ? offline : !canRestart}>{effortLabel(e)}</DropdownMenuRadioItem>
                ))}
              </DropdownMenuRadioGroup>
              {!liveEffort && (
                <>
                  <DropdownMenuSeparator />
                  <p className="px-2 py-1.5 text-caption text-muted-foreground">
                    {settled ? 'An effort change restarts the session' : 'An effort change restarts the session - only while it is idle or waiting'}
                  </p>
                </>
              )}
            </>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      {/* The dialog is portalled out of the DOM but not out of React: its
          submit would bubble on to the composer's form and send the draft. */}
      {askEffort && (
        <div className="contents" onSubmit={(e) => e.stopPropagation()}>
          <Confirm
            title={`Restart cs-${session.id} at ${effortLabel(askEffort)} effort?`}
            detail={`It stops and resumes the same conversation on ${modelLabel}, ${effortLabel(askEffort)} effort, in ${word(mode)} mode. The next reply reads the whole conversation again, so it is slower.`}
            confirmLabel="Restart"
            onConfirm={() => confirmRestart(askEffort)}
            onCancel={() => setAskEffort(null)}
          />
        </div>
      )}
    </div>
  )
}
