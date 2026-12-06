import { Command } from 'cmdk'
import { Check, ChevronsUpDown, Folder, FolderSearch, GitBranch, LoaderCircle, Monitor, UserRound } from 'lucide-react'
import { useEffect, useId, useMemo, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'

import { ApiError } from '@/api/client'
import { listMachines, reachable, reachWord, type Machine } from '@/api/machines'
import {
  createSchedule, previewSchedule, updateSchedule,
  type Overlap, type Recurrence, type Schedule, type ScheduleBody,
} from '@/api/schedules'
import { getSession, type SessionDetail } from '@/api/sessions'
import { AccountSelect } from '@/components/AccountSwitch'
import { AgentPicker } from '@/components/AgentPicker'
import { Banner } from '@/components/Banner'
import { Field } from '@/components/Field'
import { FolderPicker } from '@/components/FolderPicker'
import { ItemGroup } from '@/components/ItemGroup'
import { Lamp } from '@/components/Lamp'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { Toggle } from '@/components/Toggle'
import { WorktreeSwitch } from '@/components/WorktreeSwitch'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select'
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Textarea } from '@/components/ui/textarea'
import { FolderRow, Row } from '@/routes/NewSession'
import { effortsFor, fitEffort, modelChoices, modelsFor, pickModel } from '@/lib/agentModels'
import {
  CLAUDE, activeAccount, agentEntry, agentLabel, agentsOf, defaultMode, modeChoices, modesOf,
} from '@/lib/agents'
import { canonicalRule, DEFAULT_TZ, nextLine } from '@/lib/schedules'
import { DEFAULT_EFFORT, modeLabel, withCurrent } from '@/lib/sessionOptions'
import { toneText } from '@/lib/tone'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { cn, errorText } from '@/lib/utils'
import { usePoll } from '@/usePoll'

type Repeat = 'once' | 'daily' | 'weekdays' | 'days' | 'interval' | 'monthly'

const REPEATS: { value: Repeat; label: string }[] = [
  { value: 'once', label: 'Once' },
  { value: 'daily', label: 'Every day' },
  { value: 'weekdays', label: 'Weekdays' },
  { value: 'days', label: 'Selected days' },
  { value: 'interval', label: 'Every N minutes or hours' },
  { value: 'monthly', label: 'Monthly' },
]
const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const WORKDAYS = [1, 2, 3, 4, 5]
const MONTH_DAYS = [
  ...Array.from({ length: 28 }, (_, i) => ({ value: String(i + 1), label: String(i + 1) })),
  { value: '-1', label: 'Last day' },
]
const OVERLAPS: { value: Overlap; label: string }[] = [
  { value: 'skip', label: 'Skip if the last run is still going' },
  { value: 'wait', label: 'Wait for it' },
  { value: 'parallel', label: 'Run alongside' },
]
const CATCH_UP_HOURS = [0, 1, 3, 6, 12, 24, 48]
/** Core's cap on a schedule's name. */
const NAME_MAX = 80
const DEFAULT_CATCH_UP = 12 * 60
const FULL_ACCESS = 'full'
/** The preview is asked for this long after the last change. */
const PREVIEW_MS = 300

interface When {
  repeat: Repeat
  time: string
  date: string
  days: number[]
  every: string
  unit: 'minutes' | 'hours'
  monthDay: number
}

interface Draft {
  name: string
  prompt: string
  title: string
  machineId: number | null
  cwd: string
  account: number | null
  worktree: boolean
  /** null: Claude when the Mac runs it signed in, else its first signed-in agent. */
  agent: string | null
  /** null: the Mac's default for the agent. Drawn and sent fitted to the Mac's models. */
  model: string | null
  effort: string
  /** null: the agent's default mode. */
  permission_mode: string | null
  when: When
  tz: string
  overlap: Overlap
  catchUp: number
}

/** The default date of a once: today in `tz` while 09:00 there is still
 *  ahead, else tomorrow. Read on the schedule's clock, never the browser's. */
function nextNine(tz: string, now: number = Date.now()): string {
  const parts = (at: number) => Object.fromEntries(
    new Intl.DateTimeFormat('en-CA', {
      timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', hourCycle: 'h23',
    }).formatToParts(at).map((p) => [p.type, p.value]),
  )
  const today = parts(now)
  const at = Number(today.hour) < 9 ? now : now + 24 * 60 * 60 * 1000
  const d = parts(at)
  return `${d.year}-${d.month}-${d.day}`
}

/** The form's fields for a rule; the fields the rule does not use keep their
 *  defaults, so switching Repeat back and forth starts from something sane. */
function whenOf(r: Recurrence | undefined, tz: string): When {
  const base: When = {
    repeat: 'daily', time: '09:00', date: nextNine(tz), days: [1], every: '2', unit: 'hours', monthDay: 1,
  }
  if (!r) return base
  switch (r.kind) {
    case 'once': return { ...base, repeat: 'once', date: r.date, time: r.time }
    case 'daily': {
      const days = [...(r.days ?? [])].sort((a, b) => a - b)
      if (days.length === 0 || days.length === 7) return { ...base, time: r.time }
      if (days.join() === WORKDAYS.join()) return { ...base, repeat: 'weekdays', time: r.time }
      return { ...base, repeat: 'days', days, time: r.time }
    }
    case 'interval': return r.every_minutes % 60 === 0
      ? { ...base, repeat: 'interval', every: String(r.every_minutes / 60), unit: 'hours' }
      : { ...base, repeat: 'interval', every: String(r.every_minutes), unit: 'minutes' }
    case 'monthly': return { ...base, repeat: 'monthly', monthDay: r.day, time: r.time }
  }
}

/** The rule core is sent. Nothing is checked here: core's preview answers
 *  the field's error as the owner types. */
function recurrenceOf(w: When): Recurrence {
  switch (w.repeat) {
    case 'once': return { kind: 'once', date: w.date, time: w.time }
    case 'daily': return { kind: 'daily', time: w.time, days: [] }
    case 'weekdays': return { kind: 'daily', time: w.time, days: WORKDAYS }
    case 'days': return { kind: 'daily', time: w.time, days: [...w.days].sort((a, b) => a - b) }
    case 'interval': return { kind: 'interval', every_minutes: Number(w.every) * (w.unit === 'hours' ? 60 : 1) }
    case 'monthly': return { kind: 'monthly', day: w.monthDay, time: w.time }
  }
}

function draftOf(s?: Schedule): Draft {
  return {
    name: s?.name ?? '',
    prompt: s?.prompt ?? '',
    title: s?.title ?? '',
    machineId: s?.machine_id ?? null,
    cwd: s?.cwd ?? '',
    account: s?.account ?? null,
    worktree: s?.worktree ?? false,
    agent: s?.agent ?? null,
    model: s?.model ?? null,
    effort: s?.effort ?? DEFAULT_EFFORT,
    permission_mode: s?.permission_mode ?? null,
    when: whenOf(s?.recurrence, s?.tz ?? DEFAULT_TZ),
    tz: s?.tz ?? DEFAULT_TZ,
    overlap: s?.overlap ?? 'skip',
    catchUp: s?.catch_up_minutes ?? DEFAULT_CATCH_UP,
  }
}

/** The first `n` characters of `s`, counted as core counts them (code points), so an
 *  emoji at the cut is kept whole or left out, never halved. */
const cut = (s: string, n: number): string => Array.from(s).slice(0, n).join('')

/** A session's settings as a schedule's, mirroring core's
 *  `schedules._from_session`: a worktree session repeats in a new worktree of
 *  its repo, in the same subfolder when its cwd is the worktree path or under
 *  it (`cwd === path || cwd.startsWith(path + '/')`), else in the repo
 *  itself; a fork in another session's worktree (`in_worktree`) the same way;
 *  the name is its title, else its prompt's first 40 characters, cut to 80. */
function draftFromSession(src: SessionDetail['session']): Partial<Draft> {
  const tree = src.worktree ?? src.in_worktree
  const inside = tree && (src.cwd === tree.path || src.cwd.startsWith(`${tree.path}/`))
  const cwd = tree ? tree.repo + (inside ? src.cwd.slice(tree.path.length) : '') : src.cwd
  const prompt = src.start_prompt ?? ''
  return {
    name: cut(src.title?.trim() || cut(prompt.replace(/\s+/g, ' ').trim(), 40), NAME_MAX),
    prompt,
    machineId: src.machine_id,
    cwd,
    worktree: Boolean(tree),
    agent: src.agent,
    model: src.model,
    effort: src.effort ?? DEFAULT_EFFORT,
    permission_mode: src.permission_mode,
  }
}

/** The whole body, or null until the form names a machine, a folder, an agent, a model
 *  and a mode. `account` is the account of the agent each run's session is pinned to, or
 *  null for the agent's active account at the time of the run. */
function bodyOf(d: Draft, machineId: number | null): ScheduleBody | null {
  if (machineId === null || !d.cwd || d.agent === null || d.model === null || d.permission_mode === null) return null
  return {
    name: d.name.trim(),
    machine_id: machineId,
    cwd: d.cwd,
    prompt: d.prompt,
    title: d.title.trim() || null,
    agent: d.agent,
    model: d.model,
    effort: d.effort,
    permission_mode: d.permission_mode,
    account: d.account,
    worktree: d.worktree,
    recurrence: recurrenceOf(d.when),
    tz: d.tz,
    overlap: d.overlap,
    catch_up_minutes: d.catchUp,
  }
}

const SIMPLE = [
  'name', 'machine_id', 'cwd', 'prompt', 'agent', 'model', 'effort', 'permission_mode', 'worktree', 'tz', 'overlap',
  'catch_up_minutes',
] as const

/** Only what differs from the stored schedule. Never `enabled`: a `once`
 *  that has run is stored disabled, and a whole-form save would read as a
 *  pause and cancel its waiting run. Clearing the title or the pinned account
 *  is an explicit null. */
function changesOf(s: Schedule, body: ScheduleBody): Partial<ScheduleBody> {
  const out: Record<string, unknown> = {}
  for (const key of SIMPLE) {
    if (body[key] !== s[key]) out[key] = body[key]
  }
  if ((body.title ?? null) !== s.title) out.title = body.title ?? null
  if ((body.account ?? null) !== s.account) out.account = body.account ?? null
  if (canonicalRule(body.recurrence) !== canonicalRule(s.recurrence)) out.recurrence = body.recurrence
  return out as Partial<ScheduleBody>
}

/** A new schedule leaves out what it does not set: core's defaults stand. */
function createBody(body: ScheduleBody): ScheduleBody {
  const out = { ...body }
  if (out.title === null) delete out.title
  if (out.account === null) delete out.account
  return out
}

/** One labelled control in a card: the label over the control, the
 *  hairline above every row but the first. */
function FormRow({ children }: { children: ReactNode }) {
  return (
    <li className="group/item relative">
      <span aria-hidden="true" data-divider=""
        className="pointer-events-none absolute left-4 right-0 top-0 h-px bg-border group-first/item:hidden" />
      <div className="flex flex-col gap-3 px-4 py-3">{children}</div>
    </li>
  )
}

function Choice({ label, value, options, onChange }: {
  label: string
  value: string
  options: { value: string; label: string }[]
  onChange: (value: string) => void
}) {
  const id = useId()
  return (
    <Field label={label} htmlFor={id}>
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger id={id} className="w-full md:w-80"><SelectValue /></SelectTrigger>
        <SelectContent>
          {options.map((o) => <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>)}
        </SelectContent>
      </Select>
    </Field>
  )
}

function TextField({ label, value, onChange, hint, type = 'text', className }: {
  label: string
  value: string
  onChange: (value: string) => void
  hint?: string
  type?: 'text' | 'time' | 'date' | 'number'
  className?: string
}) {
  const id = useId()
  return (
    <Field label={label} htmlFor={id} hint={hint}>
      <Input id={id} type={type} value={value} autoComplete="off" onChange={(e) => onChange(e.target.value)}
        inputMode={type === 'number' ? 'numeric' : undefined} min={type === 'number' ? 1 : undefined}
        className={cn(type !== 'text' && 'num w-full md:w-48', className)} />
    </Field>
  )
}

/** America/New_York first, then this browser's zone, then every IANA name,
 *  in a searchable list. A stored zone the browser does not list stays
 *  offered. */
function zoneList(current: string): string[] {
  const first = [DEFAULT_TZ]
  const browser = Intl.DateTimeFormat().resolvedOptions().timeZone
  if (browser && browser !== DEFAULT_TZ) first.push(browser)
  const rest = Intl.supportedValuesOf('timeZone').filter((z) => !first.includes(z))
  if (current && !first.includes(current) && !rest.includes(current)) first.push(current)
  return [...first, ...rest]
}

function TimeZonePicker({ value, onChange }: { value: string; onChange: (tz: string) => void }) {
  const id = useId()
  const [open, setOpen] = useState(false)
  const zones = useMemo(() => zoneList(value), [value])
  return (
    <Field label="Time zone" htmlFor={id}>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <Button id={id} type="button" variant="outline" role="combobox" aria-expanded={open}
            className="w-full justify-between bg-surface px-3 text-base font-normal hover:bg-surface md:w-80">
            <span className="truncate" translate="no">{value}</span>
            <ChevronsUpDown aria-hidden="true" strokeWidth={1.75} className="text-muted-foreground" />
          </Button>
        </PopoverTrigger>
        <PopoverContent align="start" className="w-[var(--radix-popover-trigger-width)] min-w-64 p-0">
          <Command label="Time zones">
            <Command.Input placeholder="Search time zones"
              className="h-11 w-full border-b border-border bg-transparent px-3 text-body outline-none placeholder:text-muted-foreground" />
            <Command.List className="max-h-64 overflow-y-auto overscroll-contain p-1">
              <Command.Empty className="px-3 py-4 text-center text-meta text-muted-foreground">No zone matches.</Command.Empty>
              {zones.map((zone) => (
                <Command.Item key={zone} value={zone} onSelect={() => { onChange(zone); setOpen(false) }}
                  className="flex min-h-9 cursor-pointer items-center justify-between gap-2 rounded-md px-3 py-1.5 text-body data-[selected=true]:bg-well coarse:min-h-11">
                  <span className="machine truncate" translate="no">{zone}</span>
                  {zone === value && <Check aria-hidden="true" strokeWidth={2} className="size-4 shrink-0" />}
                </Command.Item>
              ))}
            </Command.List>
          </Command>
        </PopoverContent>
      </Popover>
    </Field>
  )
}

type Preview = { describe: string; upcoming: string[] } | { error: string } | null

/** The schedule form: a new schedule (`/schedules/new`, prefilled by `?from=<id>`) or the
 *  edit form on a schedule's page, with a live preview from core's `/preview` 300 ms after
 *  the last change. Times are on the schedule's own clock. While the rule is the stored one
 *  the stored `upcoming` shows (a preview anchors at now). An edit sends only what changed. */
export function ScheduleForm({ schedule, upcoming, onSaved }: {
  schedule?: Schedule
  upcoming?: string[]
  onSaved?: (saved: Schedule) => void
}) {
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const from = schedule ? null : Number(params.get('from')) || null
  const { data: machines, error: loadError } = usePoll(listMachines)
  const [draft, setDraft] = useState<Draft>(() => draftOf(schedule))
  const set = <K extends keyof Draft>(key: K, value: Draft[K]) => setDraft((d) => ({ ...d, [key]: value }))
  const setWhen = (patch: Partial<When>) => setDraft((d) => ({ ...d, when: { ...d.when, ...patch } }))
  // A once's date the owner gave (a stored once, or one typed) stays when the zone changes;
  // the form's own default moves to the new zone's next 09:00.
  const ownDate = useRef(schedule?.recurrence.kind === 'once')
  const setZone = (tz: string) => setDraft((d) => ({
    ...d, tz, when: ownDate.current ? d.when : { ...d.when, date: nextNine(tz) },
  }))
  const [browsing, setBrowsing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  const [preview, setPreview] = useState<Preview>(null)
  const wide = useMediaQuery('(min-width: 768px)')

  const [source, setSource] = useState<'loading' | 'done' | { error: string }>(from === null ? 'done' : 'loading')
  useEffect(() => {
    if (from === null) return
    let live = true
    getSession(from).then(({ session }) => {
      if (!live) return
      setDraft((d) => ({ ...d, ...draftFromSession(session) }))
      setSource('done')
    }, (err: unknown) => {
      if (live) setSource({ error: errorText(err, 'core did not answer') })
    })
    return () => { live = false }
  }, [from])

  // The rule as a key: a new object every render must not ask again.
  const ruleKey = JSON.stringify([recurrenceOf(draft.when), draft.tz])
  useEffect(() => {
    let live = true
    const timer = window.setTimeout(() => {
      const [rule, tz] = JSON.parse(ruleKey) as [Recurrence, string]
      previewSchedule(rule, tz).then(
        (answer) => { if (live) setPreview(answer) },
        (err: unknown) => { if (live) setPreview({ error: errorText(err, 'core did not answer') }) },
      )
    }, PREVIEW_MS)
    return () => {
      live = false
      window.clearTimeout(timer)
    }
  }, [ruleKey])

  const ordered: Machine[] = machines ? [...machines].sort((a, b) => Number(reachable(b)) - Number(reachable(a))) : []
  const machineId = draft.machineId ?? ordered.find(reachable)?.id ?? null
  const machine = ordered.find((m) => m.id === machineId)
  // The agent: the chosen one while the Mac reports it, the stored one while the machine is
  // the stored one (a Mac that has not reported its agents still keeps its schedule's), else
  // Claude when signed in, else the Mac's first signed-in agent.
  const reported = agentsOf(machine)
  const usable = reported.filter((a) => a.signed_in !== false && a.below_min !== true).map((a) => a.agent)
  const stored = schedule !== undefined && machineId === schedule.machine_id && draft.agent === schedule.agent
  const agent = draft.agent !== null && (stored || reported.some((a) => a.agent === draft.agent)) ? draft.agent
    : usable.includes(CLAUDE) ? CLAUDE : usable[0] ?? null
  const entry = agent === null ? null : agentEntry(machine, agent)
  // The Mac's own models for the agent. A new schedule draws and sends one it offers; an
  // edit keeps the stored model and effort as they are, listed or not, until the owner
  // changes them, so Save sends only what changed (core refuses a model the Mac no longer
  // offers).
  const models = agent === null ? [] : modelsFor(machine, agent)
  const keepModel = stored && draft.model === schedule.model
  const model = keepModel ? draft.model : agent === null ? null : pickModel(machine, agent, draft.model)
  const efforts = agent === null || model === null ? [] : effortsFor(machine, agent, model)
  const effort = keepModel && draft.effort === schedule.effort ? draft.effort : fitEffort(efforts, draft.effort)
  // A mode the agent keeps stands; another, or none, is the agent's default.
  const mode = draft.permission_mode !== null && (entry === null || modesOf(entry).includes(draft.permission_mode))
    ? draft.permission_mode : defaultMode(agent ?? CLAUDE, entry)
  const body = bodyOf({ ...draft, agent, model, effort, permission_mode: mode }, machineId)
  const changes = schedule && body ? changesOf(schedule, body) : null
  const dirty = changes !== null && Object.keys(changes).length > 0
  // An empty day list is core's "every day": not what Selected days means.
  const noDays = draft.when.repeat === 'days' && draft.when.days.length === 0
  const ready = body !== null && body.name !== '' && body.prompt.trim() !== '' && !noDays && (!schedule || dirty)
  const storedRule = schedule !== undefined && draft.tz === schedule.tz
    && canonicalRule(recurrenceOf(draft.when)) === canonicalRule(schedule.recurrence)
  const shown: Preview = storedRule ? { describe: schedule.describe, upcoming: upcoming ?? [] } : preview

  function pickMachine(id: number) {
    setDraft((d) => ({ ...d, machineId: id, cwd: '', account: null }))
    setBrowsing(false)
  }

  function pickAgent(next: string) {
    setDraft((d) => ({ ...d, agent: next, model: null, permission_mode: null, account: null }))
  }

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!ready || !body) return
    setBusy(true)
    setRefusal(null)
    try {
      if (schedule) {
        onSaved?.(await updateSchedule(schedule.id, changes ?? {}))
        setBusy(false)
      } else {
        const created = await createSchedule(createBody(body))
        navigate(`/schedules/${created.id}`)
      }
    } catch (err) {
      setRefusal(errorText(err, 'The schedule was not saved'))
      setBusy(false)
    }
  }

  const kind = loadError instanceof ApiError && loadError.status === 503 ? 'misconfigured' : 'unreachable'
  if (loadError && !machines) return <Banner kind={kind} />
  if (!machines) return <Loading what="Loading machines" level="rows" count={3} />
  if (typeof source === 'object') return <Notice>{source.error}</Notice>
  if (source === 'loading') return <Loading what="Reading the session" level="block" />

  const folders = machine?.recent_folders ?? []
  const w = draft.when
  const timed = w.repeat !== 'interval'
  const catchUps = CATCH_UP_HOURS.map((h) => ({ value: String(h * 60), label: h === 0 ? 'Skip missed runs' : `${h} h` }))
  if (!catchUps.some((c) => Number(c.value) === draft.catchUp)) {
    catchUps.unshift({ value: String(draft.catchUp), label: `${draft.catchUp} min` })
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-6">
      <ItemGroup title="What">
        <FormRow>
          <TextField label="Name" value={draft.name} onChange={(v) => set('name', v)} />
        </FormRow>
        <FormRow>
          <PromptField agent={agent ?? CLAUDE} value={draft.prompt} onChange={(v) => set('prompt', v)} />
        </FormRow>
        <FormRow>
          <TextField label="Title" value={draft.title} onChange={(v) => set('title', v)}
            hint="Optional. Without one, each run is named after the schedule and its time." />
        </FormRow>
      </ItemGroup>

      <ItemGroup title="Where">
        <Row tile={<Monitor aria-hidden="true" strokeWidth={1.75} />}>
          <Select value={machine ? String(machine.id) : ''} onValueChange={(v) => pickMachine(Number(v))}>
            <SelectTrigger aria-label="Machine"
              className="h-auto min-h-11 flex-1 rounded-none border-0 bg-transparent p-0 text-body focus-visible:ring-0 focus-visible:ring-offset-0">
              <SelectValue placeholder="Choose a machine" />
            </SelectTrigger>
            <SelectContent>
              {ordered.map((m) => (
                <SelectItem key={m.id} value={String(m.id)}>
                  <span className="inline-flex items-center gap-2">
                    <Lamp tone={reachable(m) ? 'good' : m.asleep ? 'idle' : 'warn'} hollow={!reachable(m)} />
                    {reachable(m) ? m.name : `${m.name} - ${reachWord(m)}`}
                  </span>
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Row>
        {machine && (
          <>
            {folders.map((folder) => (
              <FolderRow key={folder} folder={folder} pressed={draft.cwd === folder}
                onPick={() => { set('cwd', folder); setBrowsing(false) }} />
            ))}
            {draft.cwd && !folders.includes(draft.cwd) && (
              <Row tile={<Folder aria-hidden="true" strokeWidth={1.75} />}>
                <p className="machine min-w-0 flex-1 break-all py-1.5 text-body" translate="no">{draft.cwd}</p>
                <Check aria-hidden="true" strokeWidth={2} className="size-4 shrink-0" />
              </Row>
            )}
            <li className="group/item relative flex items-center">
              <span aria-hidden="true" data-divider=""
                className="pointer-events-none absolute left-14 right-0 top-0 h-px bg-border group-first/item:hidden" />
              <button type="button" onClick={() => setBrowsing((open) => !open)}
                className="flex min-h-11 w-full items-center gap-3 px-4 text-left text-body font-medium transition-colors duration-[80ms] hover:bg-well/50 active:bg-well focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring coarse:min-h-12">
                <span className="flex size-7 shrink-0 items-center justify-center rounded-md bg-well text-foreground [&_svg]:size-4">
                  <FolderSearch aria-hidden="true" strokeWidth={1.75} />
                </span>
                Browse
              </button>
            </li>
            {browsing && wide && (
              <li className="border-t border-border p-3">
                <FolderPicker machineId={machine.id} start="~/Development"
                  onPick={(path) => { set('cwd', path); setBrowsing(false) }} />
              </li>
            )}
            {agent !== null && activeAccount(machine, agent) && (
              <Row tile={<UserRound aria-hidden="true" strokeWidth={1.75} />} className="py-2.5">
                <div className="min-w-0 flex-1">
                  <AccountSelect machine={machine} agent={agent} value={draft.account} onChange={(n) => set('account', n)} />
                </div>
              </Row>
            )}
            <Row tile={<GitBranch aria-hidden="true" strokeWidth={1.75} />} className="py-0">
              <WorktreeSwitch checked={draft.worktree} onChange={(v) => set('worktree', v)} />
            </Row>
          </>
        )}
      </ItemGroup>
      {browsing && !wide && machine && (
        <Sheet open onOpenChange={setBrowsing}>
          <SheetContent aria-describedby={undefined}>
            <SheetHeader><SheetTitle>Choose a folder</SheetTitle></SheetHeader>
            <FolderPicker machineId={machine.id} start="~/Development"
              onPick={(path) => { set('cwd', path); setBrowsing(false) }} />
          </SheetContent>
        </Sheet>
      )}

      <ItemGroup title="How">
        {machine && reported.length > 0 && (
          <FormRow>
            <AgentPicker machine={machine} value={agent} onChange={pickAgent} />
          </FormRow>
        )}
        <FormRow>
          {model === null ? (
            <Notice tone="warn">{`${machine?.name ?? 'The Mac'} has not reported its models yet - wait for its agent to start`}</Notice>
          ) : (
            <Choice label="Model" value={model} onChange={(v) => set('model', v)}
              options={modelChoices(models, model)} />
          )}
        </FormRow>
        {efforts.length > 0 && (
          <FormRow>
            <Choice label="Effort" value={effort} onChange={(v) => set('effort', v)}
              options={withCurrent(efforts, effort).map((v) => ({ value: v, label: v }))} />
          </FormRow>
        )}
        <FormRow>
          <Choice label="Permission mode" value={mode} onChange={(v) => set('permission_mode', v)}
            options={modeChoices(entry, mode).map((v) => ({ value: v, label: modeLabel(v) }))} />
          {mode === FULL_ACCESS && (
            <Notice tone="warn">Runs unattended with every permission granted</Notice>
          )}
        </FormRow>
      </ItemGroup>

      <ItemGroup title="When" footer={<PreviewLine preview={shown} tz={draft.tz} />}>
        <FormRow>
          <Choice label="Repeat" value={w.repeat} options={REPEATS} onChange={(v) => setWhen({ repeat: v as Repeat })} />
        </FormRow>
        {w.repeat === 'days' && (
          <FormRow>
            <div role="group" aria-label="Days" className="flex flex-wrap gap-2">
              {WEEKDAYS.map((label, i) => {
                const day = i + 1
                const on = w.days.includes(day)
                return (
                  <Toggle key={label} size="sm" pressed={on}
                    onToggle={() => setWhen({ days: on ? w.days.filter((d) => d !== day) : [...w.days, day] })}>
                    {label}
                  </Toggle>
                )
              })}
            </div>
            {noDays && <p className={cn('text-meta', toneText.bad)}>Pick at least one day</p>}
          </FormRow>
        )}
        {w.repeat === 'interval' && (
          <FormRow>
            <div className="flex flex-wrap gap-3">
              <TextField label="Every" type="number" value={w.every} onChange={(v) => setWhen({ every: v })}
                className="md:w-32" />
              <Choice label="Unit" value={w.unit} onChange={(v) => setWhen({ unit: v as When['unit'] })}
                options={[{ value: 'minutes', label: 'minutes' }, { value: 'hours', label: 'hours' }]} />
            </div>
          </FormRow>
        )}
        {w.repeat === 'monthly' && (
          <FormRow>
            <Choice label="Day of month" value={String(w.monthDay)} options={MONTH_DAYS}
              onChange={(v) => setWhen({ monthDay: Number(v) })} />
          </FormRow>
        )}
        {w.repeat === 'once' && (
          <FormRow>
            <TextField label="Date" type="date" value={w.date} onChange={(v) => { ownDate.current = true; setWhen({ date: v }) }} />
          </FormRow>
        )}
        {timed && (
          <FormRow>
            <TextField label="Time" type="time" value={w.time} onChange={(v) => setWhen({ time: v })} />
          </FormRow>
        )}
        <FormRow>
          <TimeZonePicker value={draft.tz} onChange={setZone} />
        </FormRow>
      </ItemGroup>

      <ItemGroup title="If it cannot run">
        <FormRow>
          <Choice label="Overlap" value={draft.overlap} options={OVERLAPS} onChange={(v) => set('overlap', v as Overlap)} />
        </FormRow>
        <FormRow>
          <Choice label="Run when the Mac is back within" value={String(draft.catchUp)} options={catchUps}
            onChange={(v) => set('catchUp', Number(v))} />
        </FormRow>
      </ItemGroup>

      {/* Sticky on a phone while there is something to save, as New
          session's dock is. */}
      <div data-sticky-dock className={cn(
        'z-10 -mx-4 flex flex-col gap-3 px-4 md:static md:mx-0 md:px-0',
        (!schedule || dirty) && 'max-md:sticky max-md:bottom-0 max-md:border-t-hairline max-md:border-border max-md:bg-background/90 max-md:pb-[max(env(safe-area-inset-bottom),0.75rem)] max-md:pt-3 max-md:backdrop-blur-xl',
      )}>
        {refusal && <Notice>{refusal}</Notice>}
        <div className="flex justify-end">
          <Button type="submit" variant="pill" disabled={busy || !ready} className="min-w-24">
            {busy && <LoaderCircle aria-hidden="true" strokeWidth={1.75} className="animate-spin" />}
            Save
          </Button>
        </div>
      </div>
    </form>
  )
}

function PromptField({ agent, value, onChange }: { agent: string; value: string; onChange: (v: string) => void }) {
  const id = useId()
  return (
    <Field label="Prompt" htmlFor={id}>
      <Textarea id={id} rows={4} value={value} placeholder={`What should ${agentLabel(agent)} do each time?`}
        onChange={(e) => onChange(e.target.value)} />
    </Field>
  )
}

/** "Next (New York time): Mon Nov 23 09:00, ..." on the schedule's clock,
 *  under the rule's words; or core's refusal of the rule as it stands. */
function PreviewLine({ preview, tz }: { preview: Preview; tz: string }) {
  return (
    <div aria-live="polite" className="flex min-h-10 flex-col gap-0.5">
      {preview && 'error' in preview && <span className={toneText.bad}>{preview.error}</span>}
      {preview && 'describe' in preview && (
        <>
          <span className="text-foreground">{preview.describe}</span>
          {preview.upcoming.length > 0 && <span className="num">{nextLine(preview.upcoming, tz)}</span>}
        </>
      )}
    </div>
  )
}
