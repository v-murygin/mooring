import { CircleCheck, Folder, FolderSearch, LoaderCircle } from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'

import { ApiError } from '@/api/client'
import { listMachines, type Machine } from '@/api/machines'
import { createSession, type NewSessionBody } from '@/api/sessions'
import { AccountSelect } from '@/components/AccountSwitch'
import { Banner } from '@/components/Banner'
import { Field } from '@/components/Field'
import { FolderPicker } from '@/components/FolderPicker'
import { Lamp } from '@/components/Lamp'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { AppBar, PageShell } from '@/components/PageShell'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select'
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Textarea } from '@/components/ui/textarea'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { cn } from '@/lib/utils'
import { usePoll } from '@/usePoll'

const MODELS = ['opus', 'fable', 'sonnet', 'haiku']
const EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max']
const MODES = ['acceptEdits', 'auto', 'bypassPermissions', 'manual', 'dontAsk', 'plan']

interface Options { model: string; effort: string; permission_mode: string }
const DEFAULTS: Options = { model: 'opus', effort: 'high', permission_mode: 'auto' }

const storageKey = (machineId: number, cwd: string) => `wm-new-session:${machineId}:${cwd}`

function readOptions(key: string): Options {
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return DEFAULTS
    const saved = JSON.parse(raw) as Partial<Options>
    return {
      model: MODELS.includes(saved.model ?? '') ? saved.model! : DEFAULTS.model,
      effort: EFFORTS.includes(saved.effort ?? '') ? saved.effort! : DEFAULTS.effort,
      permission_mode: MODES.includes(saved.permission_mode ?? '')
        ? saved.permission_mode! : DEFAULTS.permission_mode,
    }
  } catch {
    return DEFAULTS
  }
}

function writeOptions(key: string, options: Options): void {
  try {
    localStorage.setItem(key, JSON.stringify(options))
  } catch { /* storage blocked: the options just are not remembered */ }
}

/** A composer option: the label is the accessible name only (the pill shows the
 *  value), so it is `aria-label` rather than a drawn Field label. */
function Choice({ label, id, value, values, onChange }: {
  label: string
  id: string
  value: string
  values: string[]
  onChange: (value: string) => void
}) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger id={id} aria-label={label}
        className="h-8 w-fit max-w-full gap-1.5 rounded-full border-border bg-well px-3 text-body coarse:h-11">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {values.map((v) => <SelectItem key={v} value={v}>{v}</SelectItem>)}
      </SelectContent>
    </Select>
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

function FolderRow({ folder, pressed, onPick }: { folder: string; pressed: boolean; onPick: () => void }) {
  const { parent, leaf } = splitPath(folder)
  return (
    <button type="button" aria-pressed={pressed} aria-label={folder} onClick={onPick}
      className={cn(
        'flex min-h-14 w-full items-center gap-3 rounded-md border bg-surface px-3 py-2 text-left hover:bg-well focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background coarse:min-h-14',
        pressed ? 'border-foreground' : 'border-border',
      )}>
      <Folder aria-hidden="true" strokeWidth={1.75} className="size-5 shrink-0 text-muted-foreground" />
      <span className="machine flex min-w-0 flex-1 flex-col" translate="no">
        <span className="order-2 truncate text-meta text-muted-foreground">{parent}</span>
        <span className="order-1 break-all text-body font-semibold">{leaf}</span>
      </span>
      {pressed && <CircleCheck aria-hidden="true" strokeWidth={1.75} className="size-5 shrink-0" />}
    </button>
  )
}

export function NewSession() {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const { data: machines, error: loadError } = usePoll(listMachines)

  const resumeFrom = params.get('resume_from')
  // A resume fixes the machine and the folder: the transcript lives there.
  const fixed = resumeFrom !== null
  const askedMachine = Number(params.get('machine')) || null
  const [pickedMachine, setPickedMachine] = useState<number | null>(askedMachine)
  const [cwd, setCwd] = useState(fixed ? params.get('cwd') ?? '' : '')
  const [browsing, setBrowsing] = useState(false)
  const [options, setOptions] = useState<Options>(DEFAULTS)
  const [account, setAccount] = useState<number | null>(null)
  const [prompt, setPrompt] = useState(params.get('prompt') ?? '')
  const [title, setTitle] = useState('')
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  const wide = useMediaQuery('(min-width: 768px)')

  const ordered: Machine[] = machines
    ? [...machines].sort((a, b) => Number(b.online) - Number(a.online))
    : []
  const machine = ordered.find((m) => m.id === pickedMachine)
    ?? (fixed ? undefined : ordered.find((m) => m.online))

  const key = machine && cwd ? storageKey(machine.id, cwd) : null
  useEffect(() => {
    if (key) setOptions(readOptions(key))
  }, [key])

  function pickMachine(id: number) {
    setPickedMachine(id)
    setCwd('')
    setBrowsing(false)
    setAccount(null)
  }

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!machine || !cwd) return
    setBusy(true)
    setRefusal(null)
    const body: NewSessionBody = { machine_id: machine.id, cwd, ...options }
    if (prompt.trim()) body.prompt = prompt
    if (title.trim()) body.title = title.trim()
    const active = machine.accounts?.active
    if (account !== null && active != null && account !== active) body.switch_to = account
    if (resumeFrom) body.resume_from = resumeFrom
    try {
      const { session_id } = await createSession(body)
      if (key) writeOptions(key, options)
      navigate(`/sessions/${session_id}`)
    } catch (err) {
      setRefusal(err instanceof Error ? err.message : 'The session was not created')
      setBusy(false)
    }
  }

  const kind = loadError instanceof ApiError && loadError.status === 503 ? 'misconfigured' : 'unreachable'
  const folders = machine?.recent_folders ?? []
  // A detail route: under 768 the tab bar is hidden here, so the AppBar's
  // back chevron is the way out (a standalone PWA has no browser back).
  return (
    <>
      <AppBar back={{ to: '/', label: 'Sessions' }} title="New session" />
      <PageShell underBar>
        <div className="flex flex-col gap-6">
          {loadError && !machines && <Banner kind={kind} />}
          {!machines && !loadError && <Loading what="Loading machines" level="rows" count={3} />}
          {machines && (
            <form onSubmit={submit} className="flex flex-col gap-5">
              <Field label="Prompt" htmlFor="ns-prompt">
                <div className="flex flex-col rounded-xl border border-input bg-surface focus-within:ring-2 focus-within:ring-ring focus-within:ring-offset-2 focus-within:ring-offset-background">
                  <Textarea id="ns-prompt" rows={5} value={prompt} placeholder="What should Claude do?"
                    className="resize-none rounded-xl border-0 bg-transparent focus-visible:ring-0 focus-visible:ring-offset-0"
                    onChange={(e) => setPrompt(e.target.value)} />
                  <div className="flex flex-wrap items-center gap-2 px-3 pb-3">
                    <Choice label="Model" id="ns-model" value={options.model} values={MODELS}
                      onChange={(model) => setOptions({ ...options, model })} />
                    <Choice label="Effort" id="ns-effort" value={options.effort} values={EFFORTS}
                      onChange={(effort) => setOptions({ ...options, effort })} />
                    <Choice label="Permission mode" id="ns-mode" value={options.permission_mode} values={MODES}
                      onChange={(permission_mode) => setOptions({ ...options, permission_mode })} />
                  </div>
                </div>
              </Field>

              <Field label="Machine" htmlFor="ns-machine">
                <Select value={machine ? String(machine.id) : ''} disabled={fixed}
                  onValueChange={(v) => pickMachine(Number(v))}>
                  <SelectTrigger id="ns-machine" aria-label="Machine" className="w-fit max-w-full self-start rounded-full">
                    <SelectValue placeholder="Choose a machine" />
                  </SelectTrigger>
                  <SelectContent>
                    {ordered.map((m) => (
                      <SelectItem key={m.id} value={String(m.id)} disabled={!m.online}>
                        <span className="inline-flex items-center gap-2">
                          <Lamp tone={m.online ? 'good' : 'warn'} hollow={!m.online} />
                          {m.online ? m.name : `${m.name} - offline`}
                        </span>
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>

              {machine && (
                <AccountSelect machine={machine} value={account} onChange={setAccount} />
              )}

              {machine && (
                <div className="flex flex-col gap-2">
                  <span className="text-meta font-medium text-muted-foreground">Folder</span>
                  {fixed ? (
                    <p className="machine break-all text-body" translate="no">{cwd}</p>
                  ) : (
                    <>
                      {folders.length > 0 && (
                        <div className="flex flex-col gap-2">
                          {folders.map((folder) => (
                            <FolderRow key={folder} folder={folder} pressed={cwd === folder}
                              onPick={() => { setCwd(folder); setBrowsing(false) }} />
                          ))}
                        </div>
                      )}
                      <div className="flex flex-wrap items-center gap-2">
                        <Button type="button" variant="outline" onClick={() => setBrowsing((open) => !open)}>
                          <FolderSearch aria-hidden="true" strokeWidth={1.75} />
                          Browse
                        </Button>
                        {cwd && !folders.includes(cwd) && (
                          <span className="machine min-w-0 break-all text-body" translate="no">{cwd}</span>
                        )}
                      </div>
                      {/* A sheet on a phone, an inline panel from 768 up. */}
                      {browsing && wide && (
                        <div className="rounded-lg border border-border bg-surface p-3">
                          <FolderPicker machineId={machine.id} start="~/Development"
                            onPick={(path) => { setCwd(path); setBrowsing(false) }} />
                        </div>
                      )}
                      <Sheet open={browsing && !wide} onOpenChange={setBrowsing}>
                        <SheetContent aria-describedby={undefined}>
                          <SheetHeader><SheetTitle>Choose a folder</SheetTitle></SheetHeader>
                          <FolderPicker machineId={machine.id} start="~/Development"
                            onPick={(path) => { setCwd(path); setBrowsing(false) }} />
                        </SheetContent>
                      </Sheet>
                    </>
                  )}
                </div>
              )}

              <Field label="Title (optional)" htmlFor="ns-title">
                <Input id="ns-title" value={title} autoComplete="off" onChange={(e) => setTitle(e.target.value)} />
              </Field>

              {refusal && <Notice>{refusal}</Notice>}
              <div className="sticky bottom-0 z-10 -mx-4 border-t border-border bg-background/90 px-4 pb-safe pt-3 backdrop-blur-xl md:static md:mx-0 md:border-0 md:bg-transparent md:p-0 md:backdrop-blur-none">
                <Button type="submit" size="lg" className="w-full md:w-auto" disabled={busy || !machine || !cwd}>
                  {busy && <LoaderCircle aria-hidden="true" strokeWidth={1.75} className="animate-spin" />}
                  {busy ? 'Starting…' : 'Start session'}
                </Button>
              </div>
            </form>
          )}
        </div>
      </PageShell>
    </>
  )
}
