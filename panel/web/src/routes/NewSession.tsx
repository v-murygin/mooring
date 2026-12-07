// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/app/(app)/new/index.tsx (MIT)
// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/AgentInput.tsx (MIT)

import {
  ArrowUp, Bot, Check, ChevronDown, Cpu, Folder, FolderSearch, GitBranch, LoaderCircle, Monitor, Shield,
  TriangleAlert, Type, UserRound,
} from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'

import { ApiError } from '@/api/client'
import { listMachines, reachable, reachWord, type Machine } from '@/api/machines'
import { createSession, getSession, type NewSessionBody } from '@/api/sessions'
import { AccountSelect } from '@/components/AccountSwitch'
import { AgentPicker } from '@/components/AgentPicker'
import { Banner } from '@/components/Banner'
import { FolderPicker } from '@/components/FolderPicker'
import { Lamp } from '@/components/Lamp'
import { Loading } from '@/components/Loading'
import { ModelRadioItems } from '@/components/ModelRadioItems'
import { Notice } from '@/components/Notice'
import { ItemGroup } from '@/components/ItemGroup'
import { OfflineHelp } from '@/components/OfflineHelp'
import { AppBar, PageHeader } from '@/components/PageShell'
import { sessionTitle } from '@/components/SessionHeader'
import { Button } from '@/components/ui/button'
import { DropdownMenu, DropdownMenuContent, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { Input } from '@/components/ui/input'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select'
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Textarea } from '@/components/ui/textarea'
import { WorktreeSwitch } from '@/components/WorktreeSwitch'
import { effortLabel, effortsFor, fitEffort, modelsFor, pickModel } from '@/lib/agentModels'
import {
  CLAUDE, agentEntry, agentLabel, agentsOf, defaultMode, gatesWarning, hasAccountChoice, modeChoices, modesOf,
  modeWord, startable,
} from '@/lib/agents'
import { clearDraft, loadDraft, saveDraft } from '@/lib/drafts'
import { DEFAULT_EFFORT, PERMISSION_MODES } from '@/lib/sessionOptions'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { toneText } from '@/lib/tone'
import { cn, errorText } from '@/lib/utils'
import { usePoll } from '@/usePoll'

/** `agent` null: Claude when the Mac runs it signed in, else its first signed-in agent.
 *  `model` null: the Mac's default for the agent. `permission_mode` null: the agent's
 *  default. An agent, model, effort or mode the Mac does not offer is fitted to its lists
 *  where it is drawn, never here. */
interface Options { agent: string | null; model: string | null; effort: string; permission_mode: string | null }

const NO_OPTIONS: Options = { agent: null, model: null, effort: DEFAULT_EFFORT, permission_mode: null }

const storageKey = (machineId: number, cwd: string) => `wm-new-session:${machineId}:${cwd}`

/** The prompt and title are kept as a draft this long after the last
 *  keystroke. */
const DRAFT_SAVE_MS = 400

function readOptions(key: string): Options {
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return NO_OPTIONS
    const saved = JSON.parse(raw) as Partial<Record<keyof Options, unknown>>
    return {
      agent: typeof saved.agent === 'string' ? saved.agent : null,
      model: typeof saved.model === 'string' ? saved.model : null,
      effort: typeof saved.effort === 'string' ? saved.effort : DEFAULT_EFFORT,
      permission_mode: typeof saved.permission_mode === 'string' && PERMISSION_MODES.includes(saved.permission_mode)
        ? saved.permission_mode : null,
    }
  } catch {
    return NO_OPTIONS
  }
}

function writeOptions(key: string, options: Options): void {
  try {
    localStorage.setItem(key, JSON.stringify(options))
  } catch { /* storage blocked: the options just are not remembered */ }
}

/** A composer option drawn as Happy's chip: the label is the accessible name
 *  only (the chip shows the value), so it is `aria-label` rather than a drawn
 *  label. `icon` leads the value (the permission mode says itself in words
 *  beside a shield). */
function Choice({ label, id, value, values, onChange, icon, word = (v) => v, className }: {
  label: string
  id: string
  value: string
  values: string[]
  onChange: (value: string) => void
  icon?: ReactNode
  /** What a value is called on screen. */
  word?: (value: string) => string
  className?: string
}) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger id={id} aria-label={label}
        className={cn('h-8 w-fit min-w-0 max-w-full gap-1.5 rounded-full border-0 bg-well px-3 text-meta coarse:h-11 [&>span]:truncate', className)}>
        {icon}
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {values.map((v) => <SelectItem key={v} value={v}>{word(v)}</SelectItem>)}
      </SelectContent>
    </Select>
  )
}

/** The model chip: a menu rather than a select, so older versions fold into a submenu. */
function ModelChoice({ value, models, onChange }: {
  value: string
  models: { value: string; label: string }[]
  onChange: (value: string) => void
}) {
  const label = models.find((m) => m.value === value)?.label || value
  return (
    <DropdownMenu modal={false}>
      <DropdownMenuTrigger id="ns-model" aria-label="Model"
        className="flex h-8 w-fit min-w-0 max-w-full items-center gap-1.5 rounded-full bg-well px-3 text-meta focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring coarse:h-11">
        <Cpu aria-hidden="true" strokeWidth={1.75} className="size-3.5 shrink-0" />
        <span className="truncate">{label}</span>
        <ChevronDown aria-hidden="true" className="size-4 shrink-0 text-muted-foreground" />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="max-h-80 w-56 overflow-y-auto">
        <ModelRadioItems choices={models} value={value} onChange={onChange} />
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

/** One row of the config card. Every row has a 28px tile, so the hairline above
 *  it starts at the text column, as `Item`'s does. */
export function Row({ tile, className, children }: { tile: ReactNode; className?: string; children: ReactNode }) {
  return (
    <li className="group/item relative flex items-center">
      <span aria-hidden="true" data-divider=""
        className="pointer-events-none absolute left-14 right-0 top-0 h-px bg-border group-first/item:hidden" />
      <div className={cn(
        'flex min-h-11 w-full min-w-0 items-center gap-3 px-4 py-1.5 focus-within:ring-2 focus-within:ring-inset focus-within:ring-ring coarse:min-h-12',
        className)}>
        <Tile>{tile}</Tile>
        {children}
      </div>
    </li>
  )
}

function Tile({ children }: { children: ReactNode }) {
  return (
    <span className="flex size-7 shrink-0 items-center justify-center rounded-md bg-well text-foreground [&_svg]:size-4">
      {children}
    </span>
  )
}

/** The folder as one string, split only for drawing: the parent path (muted)
 *  then the leaf. Their text is exactly `folder`, so the row's text and its
 *  accessible name are the full path and a long one wraps instead of pushing
 *  the page wider than the phone. */
function splitPath(folder: string): { parent: string; leaf: string } {
  const trimmed = folder.replace(/\/+$/, '')
  const cut = trimmed.lastIndexOf('/')
  if (cut < 0) return { parent: '', leaf: folder }
  return { parent: folder.slice(0, cut + 1), leaf: folder.slice(cut + 1) }
}

export function FolderRow({ folder, pressed, onPick }: { folder: string; pressed: boolean; onPick: () => void }) {
  const { parent, leaf } = splitPath(folder)
  return (
    <li className="group/item relative flex items-center">
      <span aria-hidden="true" data-divider=""
        className="pointer-events-none absolute left-14 right-0 top-0 h-px bg-border group-first/item:hidden" />
      <button type="button" aria-pressed={pressed} aria-label={folder} onClick={onPick}
        className="flex min-h-14 w-full items-center gap-3 px-4 py-2 text-left transition-colors duration-[80ms] hover:bg-well/50 active:bg-well focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring">
        <Tile><Folder aria-hidden="true" strokeWidth={1.75} /></Tile>
        <span className="machine flex min-w-0 flex-1 flex-col" translate="no">
          <span className="order-2 truncate text-meta text-muted-foreground">{parent}</span>
          <span className="order-1 break-all text-body font-semibold">{leaf}</span>
        </span>
        {pressed && <Check aria-hidden="true" strokeWidth={2} className="size-4 shrink-0" />}
      </button>
    </li>
  )
}

/** The New session form. Its prompt and title are a draft (`wm.draft.new`), saved 400 ms
 *  after typing and cleared once a session is created, except for a resume or a duplicate.
 *  `?carry_agent=&carry_from=[&carry_account=]` continues a conversation of an agent that is off
 *  on the Mac in another agent: the folder is fixed, and the Mac hands the conversation over.
 *  `?duplicate=<id>` fills the form from that session (a worktree session into a new
 *  worktree of the same repo); "New worktree" starts in a fresh worktree. */
export function NewSession() {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const { data: machines, error: loadError } = usePoll(listMachines)

  const resumeFrom = params.get('resume_from')
  const carryAgent = params.get('carry_agent')
  const carryFrom = params.get('carry_from')
  const carry = carryAgent !== null && carryFrom !== null
    ? { agent: carryAgent, conversation: carryFrom, account: Number(params.get('carry_account')) || null }
    : null
  // A resume and a carried conversation fix the machine and the folder: the transcript lives there.
  const fixed = resumeFrom !== null || carry !== null
  const duplicateId = Number(params.get('duplicate')) || null
  // A resume and a duplicate bring their own text: neither takes the draft,
  // keeps its text as one, nor clears one.
  const noDraft = fixed || duplicateId !== null
  const askedMachine = Number(params.get('machine')) || null
  const [pickedMachine, setPickedMachine] = useState<number | null>(askedMachine)
  const [cwd, setCwd] = useState(fixed ? params.get('cwd') ?? '' : '')
  const [browsing, setBrowsing] = useState(false)
  // The recent folders are folded to the picked one; this unfolds the rest.
  const [allFolders, setAllFolders] = useState(false)
  const [options, setOptions] = useState<Options>(NO_OPTIONS)
  // A resume from the history list of a Codex thread names the account it was found in.
  const [account, setAccount] = useState<number | null>(
    () => (resumeFrom !== null ? Number(params.get('account')) || null : null))
  const [worktree, setWorktree] = useState(false)
  // A resume carries its conversation on: an unrelated draft is not put in
  // its box, nor its own text kept as one.
  const [draft] = useState(() => (params.get('prompt') === null && !noDraft ? loadDraft('new') : null))
  const [prompt, setPromptState] = useState(params.get('prompt') ?? draft?.prompt ?? '')
  const [title, setTitleState] = useState(draft?.title ?? '')
  // Typed since the last save: a restored or prefilled form is not re-saved.
  const typed = useRef(false)
  // The form as last typed, for the save on unmount.
  const latest = useRef({ prompt, title })
  const setPrompt = (value: string) => {
    typed.current = true
    latest.current = { ...latest.current, prompt: value }
    setPromptState(value)
  }
  const setTitle = (value: string) => {
    typed.current = true
    latest.current = { ...latest.current, title: value }
    setTitleState(value)
  }
  useEffect(() => {
    if (!typed.current || noDraft) return
    const timer = window.setTimeout(() => {
      if (!typed.current) return
      typed.current = false
      saveDraft('new', { prompt, title })
    }, DRAFT_SAVE_MS)
    return () => window.clearTimeout(timer)
  }, [prompt, title, noDraft])
  // Leaving within the 400 ms still keeps what was typed, as the composer does.
  useEffect(() => () => {
    if (typed.current && !noDraft) saveDraft('new', latest.current)
  }, [noDraft])

  // The source of a duplicate, read once; its folder's remembered options do
  // not overwrite the source's own.
  const [duplicate, setDuplicate] = useState<'loading' | 'done' | { error: string }>(
    duplicateId === null ? 'done' : 'loading')
  const keepOptions = useRef<string | null>(null)
  useEffect(() => {
    if (duplicateId === null) return
    let live = true
    getSession(duplicateId).then(({ session: src }) => {
      if (!live) return
      const folder = src.worktree ? src.worktree.repo : src.cwd
      const copied = `${sessionTitle(src)} (copy)`
      setPickedMachine(src.machine_id)
      setCwd(folder)
      setOptions({
        agent: src.agent,
        model: src.model,
        effort: src.effort ?? DEFAULT_EFFORT,
        permission_mode: src.permission_mode,
      })
      keepOptions.current = storageKey(src.machine_id, folder)
      setWorktree(Boolean(src.worktree))
      setPromptState(src.start_prompt ?? '')
      setTitleState(copied)
      latest.current = { prompt: src.start_prompt ?? '', title: copied }
      setDuplicate('done')
    }, (err: unknown) => {
      if (live) setDuplicate({ error: errorText(err, 'core did not answer') })
    })
    return () => { live = false }
  }, [duplicateId])
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  const wide = useMediaQuery('(min-width: 768px)')

  const ordered: Machine[] = machines
    ? [...machines].sort((a, b) => Number(reachable(b)) - Number(reachable(a)))
    : []
  const machine = ordered.find((m) => m.id === pickedMachine)
    ?? (fixed ? undefined : ordered.find(reachable))

  const key = machine && cwd ? storageKey(machine.id, cwd) : null
  // The agent: a resume from the history list keeps the one its conversation is of;
  // otherwise the remembered or picked one while the Mac runs it signed in, else Claude,
  // else the Mac's first signed-in agent.
  const fixedAgent = resumeFrom !== null ? params.get('agent') : null
  const usable = agentsOf(machine).filter(startable).map((a) => a.agent)
  const agent = fixedAgent
    ?? (options.agent !== null && usable.includes(options.agent) ? options.agent
      : usable.includes(CLAUDE) ? CLAUDE : usable[0] ?? null)
  const entry = agent === null ? null : agentEntry(machine, agent)
  // The Mac's own models, modes and accounts for the agent; what is drawn and sent is
  // always one it offers.
  const models = agent === null ? [] : modelsFor(machine, agent)
  const model = agent === null ? null : pickModel(machine, agent, options.model)
  const efforts = agent === null || model === null ? [] : effortsFor(machine, agent, model)
  const effort = fitEffort(efforts, options.effort)
  const mode = options.permission_mode !== null && modesOf(entry).includes(options.permission_mode)
    ? options.permission_mode : defaultMode(agent ?? CLAUDE, entry)
  const warning = agent === null ? null : gatesWarning(agent, entry?.capabilities, agentLabel(agent, entry))
  const chosen: Options = { agent, model, effort, permission_mode: mode }
  useEffect(() => {
    if (!key) return
    if (key === keepOptions.current) {
      keepOptions.current = null
      return
    }
    setOptions(readOptions(key))
  }, [key])

  function pickMachine(id: number) {
    setPickedMachine(id)
    setCwd('')
    setBrowsing(false)
    setAccount(null)
  }

  function pickAgent(next: string) {
    setOptions({ ...options, agent: next, model: null, permission_mode: null })
    setAccount(null)
  }

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!machine || !cwd || agent === null || model === null) return
    setBusy(true)
    setRefusal(null)
    const body: NewSessionBody = { machine_id: machine.id, cwd, agent, model, effort, permission_mode: mode }
    if (prompt.trim()) body.prompt = prompt
    if (title.trim()) body.title = title.trim()
    if (account !== null) body.account = account
    if (resumeFrom) body.resume_from = resumeFrom
    if (carry) body.carry_from = carry
    if (worktree) body.worktree = true
    try {
      const { session_id } = await createSession(body)
      typed.current = false
      if (!noDraft) clearDraft('new')
      if (key) writeOptions(key, chosen)
      navigate(`/sessions/${session_id}`)
    } catch (err) {
      setRefusal(err instanceof Error ? err.message : 'The session was not created')
      setBusy(false)
    }
  }

  const kind = loadError instanceof ApiError && loadError.status === 503 ? 'misconfigured' : 'unreachable'
  const folders = machine?.recent_folders ?? []
  // A detail route: under 768 the tab bar is hidden here, so the AppBar's
  // back chevron is the way out (a standalone PWA has no browser back). From
  // 768 the sidebar is there, so the title sits above the config card instead.
  return (
    <>
      {!wide && <AppBar back={{ to: '/', label: 'Sessions' }} title="New session" />}
      <div className="mx-auto w-full max-w-[720px] px-4 pb-4 pt-4 md:px-6 md:pb-8 md:pt-8">
        <div className="flex flex-col gap-4">
          {wide && <PageHeader title="New session" />}
          {loadError && !machines && <Banner kind={kind} />}
          {!machines && !loadError && <Loading what="Loading machines" level="rows" count={3} />}
          {typeof duplicate === 'object' && <Notice>{duplicate.error}</Notice>}
          {carry && machine && (
            <Notice>
              {`${agentLabel(carry.agent, agentEntry(machine, carry.agent))} is off on ${machine.name}`
                + ' - continue this conversation in another agent'}
            </Notice>
          )}
          {machines && duplicate === 'loading' && <Loading what="Reading the session to copy" level="block" />}
          {machines && duplicate !== 'loading' && (
            <form onSubmit={submit} className="flex min-h-[calc(100dvh-9rem)] flex-col gap-4">
              <ItemGroup>
                <Row tile={<Monitor aria-hidden="true" strokeWidth={1.75} />}>
                  <Select value={machine ? String(machine.id) : ''} disabled={fixed}
                    onValueChange={(v) => pickMachine(Number(v))}>
                    <SelectTrigger id="ns-machine" aria-label="Machine"
                      className="h-auto min-h-11 flex-1 rounded-none border-0 bg-transparent p-0 text-body focus-visible:ring-0 focus-visible:ring-offset-0">
                      <SelectValue placeholder="Choose a machine" />
                    </SelectTrigger>
                    <SelectContent>
                      {ordered.map((m) => (
                        <SelectItem key={m.id} value={String(m.id)} disabled={!reachable(m)}>
                          <span className="inline-flex items-center gap-2">
                            <Lamp tone={reachable(m) ? 'good' : m.asleep ? 'idle' : 'warn'} hollow={!reachable(m)} />
                            {reachable(m) ? m.name : `${m.name} - ${reachWord(m)}`}
                          </span>
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Row>

                {machine && agentsOf(machine).length > 0 && (
                  <Row tile={<Bot aria-hidden="true" strokeWidth={1.75} />} className="py-2">
                    <div className="flex min-w-0 flex-1 flex-col gap-1.5">
                      <AgentPicker machine={machine} value={agent} onChange={pickAgent} fixed={fixedAgent !== null} />
                      {warning && (
                        <p className="flex items-start gap-1.5 text-caption text-muted-foreground">
                          <TriangleAlert aria-hidden="true" strokeWidth={1.75}
                            className={cn('mt-0.5 size-3.5 shrink-0', toneText.warn)} />
                          {warning}
                        </p>
                      )}
                    </div>
                  </Row>
                )}

                {machine && (fixed ? (
                  <Row tile={<Folder aria-hidden="true" strokeWidth={1.75} />}>
                    <p className="machine min-w-0 flex-1 break-all py-1.5 text-body" translate="no">{cwd}</p>
                  </Row>
                ) : (
                  <>
                    {folders.filter((folder) => allFolders || folder === cwd).map((folder) => (
                      <FolderRow key={folder} folder={folder} pressed={cwd === folder}
                        onPick={() => { setCwd(folder); setBrowsing(false); setAllFolders(false) }} />
                    ))}
                    {cwd && !folders.includes(cwd) && (
                      <Row tile={<Folder aria-hidden="true" strokeWidth={1.75} />}>
                        <p className="machine min-w-0 flex-1 break-all py-1.5 text-body" translate="no">{cwd}</p>
                        <Check aria-hidden="true" strokeWidth={2} className="size-4 shrink-0" />
                      </Row>
                    )}
                    {folders.some((folder) => folder !== cwd) && (
                      <li className="group/item relative flex items-center">
                        <span aria-hidden="true" data-divider=""
                          className="pointer-events-none absolute left-14 right-0 top-0 h-px bg-border group-first/item:hidden" />
                        <button type="button" aria-expanded={allFolders} onClick={() => setAllFolders((open) => !open)}
                          className="flex min-h-11 w-full items-center gap-3 px-4 text-left text-body font-medium transition-colors duration-[80ms] hover:bg-well/50 active:bg-well focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring coarse:min-h-12">
                          <Tile><Folder aria-hidden="true" strokeWidth={1.75} /></Tile>
                          <span className="flex-1">{cwd ? 'Other recent folders' : 'Recent folders'}</span>
                          <ChevronDown aria-hidden="true" strokeWidth={1.75}
                            className={cn('size-4 shrink-0 text-muted-foreground transition-transform', allFolders && 'rotate-180')} />
                        </button>
                      </li>
                    )}
                    <li className="group/item relative flex items-center">
                      <span aria-hidden="true" data-divider=""
                        className="pointer-events-none absolute left-14 right-0 top-0 h-px bg-border group-first/item:hidden" />
                      <button type="button" onClick={() => setBrowsing((open) => !open)}
                        className="flex min-h-11 w-full items-center gap-3 px-4 text-left text-body font-medium transition-colors duration-[80ms] hover:bg-well/50 active:bg-well focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring coarse:min-h-12">
                        <Tile><FolderSearch aria-hidden="true" strokeWidth={1.75} /></Tile>
                        Browse
                      </button>
                    </li>
                    {/* A sheet on a phone, an inline panel from 768 up. */}
                    {browsing && wide && (
                      <li className="border-t border-border p-3">
                        <FolderPicker machineId={machine.id} start="~/Development"
                          onPick={(path) => { setCwd(path); setBrowsing(false) }} />
                      </li>
                    )}
                  </>
                ))}

                {machine && (
                  <Row tile={<GitBranch aria-hidden="true" strokeWidth={1.75} />} className="py-0">
                    <WorktreeSwitch checked={worktree} onChange={setWorktree} />
                  </Row>
                )}

                {machine && agent !== null && (
                  <AccountRow machine={machine} agent={agent} account={account} setAccount={setAccount} />
                )}

                <Row tile={<Type aria-hidden="true" strokeWidth={1.75} />}>
                  <Input id="ns-title" value={title} autoComplete="off" aria-label="Title (optional)"
                    placeholder="Title (optional)"
                    className="h-11 flex-1 rounded-none border-0 bg-transparent px-0 focus-visible:ring-0 focus-visible:ring-offset-0"
                    onChange={(e) => setTitle(e.target.value)} />
                </Row>
              </ItemGroup>

              {!fixed && browsing && !wide && machine && (
                <Sheet open onOpenChange={setBrowsing}>
                  <SheetContent aria-describedby={undefined}>
                    <SheetHeader><SheetTitle>Choose a folder</SheetTitle></SheetHeader>
                    <FolderPicker machineId={machine.id} start="~/Development"
                      onPick={(path) => { setCwd(path); setBrowsing(false) }} />
                  </SheetContent>
                </Sheet>
              )}

              {machine && !reachable(machine) && <OfflineHelp machine={machine} variant="inline" />}
              {machine && reachable(machine) && models.length === 0 && (
                <Notice tone="warn">{`${machine.name} has not reported its models yet - wait for its agent to start`}</Notice>
              )}
              {refusal && <Notice>{refusal}</Notice>}

              <div data-sticky-dock className="sticky bottom-0 z-10 -mx-4 mt-auto bg-background/90 px-4 pb-safe pt-3 backdrop-blur-xl md:static md:mx-0 md:bg-transparent md:p-0 md:backdrop-blur-none">
                <div className="flex flex-col gap-2 rounded-2xl border border-border bg-card p-3 focus-within:ring-2 focus-within:ring-ring focus-within:ring-offset-2 focus-within:ring-offset-background">
                  <Textarea id="ns-prompt" aria-label="Prompt" rows={3} value={prompt}
                    placeholder={`What should ${agent === null ? 'it' : agentLabel(agent)} do?`}
                    className="min-h-16 resize-none border-0 bg-transparent p-1 focus-visible:ring-0 focus-visible:ring-offset-0"
                    onChange={(e) => setPrompt(e.target.value)} />
                  <div className="flex min-w-0 items-center gap-2">
                    <Choice label="Permission mode" id="ns-mode" value={mode} values={modeChoices(entry, mode)}
                      word={(m) => modeWord(m, entry?.capabilities)} className="shrink-0 max-[400px]:[&>span]:sr-only"
                      icon={<Shield aria-hidden="true" strokeWidth={1.75} className="size-3.5 shrink-0" />}
                      onChange={(permission_mode) => setOptions({ ...options, permission_mode })} />
                    {model !== null && (
                      <ModelChoice value={model} models={models}
                        onChange={(next) => setOptions({ ...options, model: next })} />
                    )}
                    {efforts.length > 0 && (
                      <Choice label="Effort" id="ns-effort" value={effort} values={efforts} word={effortLabel} className="shrink-0"
                        onChange={(next) => setOptions({ ...options, effort: next })} />
                    )}
                    <Button type="submit" variant="pill" size="icon" className="ml-auto shrink-0"
                      disabled={busy || !machine || !cwd || agent === null || model === null}>
                      {busy
                        ? <LoaderCircle aria-hidden="true" strokeWidth={1.75} className="animate-spin" />
                        : <ArrowUp aria-hidden="true" strokeWidth={2} />}
                      <span className="sr-only">{busy ? 'Starting…' : 'Start session'}</span>
                    </Button>
                  </div>
                </div>
              </div>
            </form>
          )}
        </div>
      </div>
    </>
  )
}

/** The account row, of the picked agent's accounts. `AccountSelect` draws its own visible
 *  "Account" label and the line a pinned session gets; this only seats it in the card. */
function AccountRow({ machine, agent, account, setAccount }: {
  machine: Machine
  agent: string
  account: number | null
  setAccount: (n: number | null) => void
}) {
  if (!hasAccountChoice(machine, agent)) return null
  return (
    <Row tile={<UserRound aria-hidden="true" strokeWidth={1.75} />} className="py-2.5">
      <div className="min-w-0 flex-1">
        <AccountSelect machine={machine} agent={agent} value={account} onChange={setAccount} />
      </div>
    </Row>
  )
}
