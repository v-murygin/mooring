import { useEffect, useState, type FormEvent } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'

import { ApiError } from '@/api/client'
import { listMachines, type Machine } from '@/api/machines'
import { createSession, type NewSessionBody } from '@/api/sessions'
import { AccountSelect } from '@/components/AccountSwitch'
import { Banner } from '@/components/Banner'
import { Field } from '@/components/Field'
import { FolderPicker } from '@/components/FolderPicker'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { PageHeader, PageShell } from '@/components/PageShell'
import { Toggle } from '@/components/Toggle'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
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

function Choice({ label, id, value, values, onChange }: {
  label: string
  id: string
  value: string
  values: string[]
  onChange: (value: string) => void
}) {
  return (
    <Field label={label} htmlFor={id}>
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger id={id} aria-label={label}><SelectValue /></SelectTrigger>
        <SelectContent>
          {values.map((v) => <SelectItem key={v} value={v}>{v}</SelectItem>)}
        </SelectContent>
      </Select>
    </Field>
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
  return (
    <PageShell>
      <div className="space-y-6">
        <PageHeader title="New session" />
        {loadError && !machines && <Banner kind={kind} />}
        {!machines && !loadError && <Loading />}
        {machines && (
          <form onSubmit={submit} className="space-y-4">
            <Field label="Machine" htmlFor="ns-machine">
              <Select value={machine ? String(machine.id) : ''} disabled={fixed}
                onValueChange={(v) => pickMachine(Number(v))}>
                <SelectTrigger id="ns-machine" aria-label="Machine"><SelectValue placeholder="Choose a machine" /></SelectTrigger>
                <SelectContent>
                  {ordered.map((m) => (
                    <SelectItem key={m.id} value={String(m.id)} disabled={!m.online}>
                      {m.online ? m.name : `${m.name} - offline`}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>

            {machine && (
              <AccountSelect machine={machine} value={account} onChange={setAccount} />
            )}

            {machine && (
              <div className="space-y-2">
                <span className="text-body text-muted-foreground">Folder</span>
                {fixed ? (
                  <p className="machine break-words text-body">{cwd}</p>
                ) : (
                  <>
                    {folders.length > 0 && (
                      <div className="flex flex-wrap gap-2">
                        {folders.map((folder) => (
                          <Toggle key={folder} size="sm" pressed={cwd === folder}
                            onToggle={() => { setCwd(folder); setBrowsing(false) }}>
                            <span className="machine">{folder}</span>
                          </Toggle>
                        ))}
                      </div>
                    )}
                    <div className="flex flex-wrap items-center gap-2">
                      <Button type="button" variant="outline" size="sm"
                        onClick={() => setBrowsing((open) => !open)}>
                        Browse
                      </Button>
                      {cwd && !folders.includes(cwd) && <span className="machine break-words text-body">{cwd}</span>}
                    </div>
                    {browsing && (
                      <FolderPicker machineId={machine.id} start="~/Development"
                        onPick={(path) => { setCwd(path); setBrowsing(false) }} />
                    )}
                  </>
                )}
              </div>
            )}

            <div className="grid gap-4 sm:grid-cols-3">
              <Choice label="Model" id="ns-model" value={options.model} values={MODELS}
                onChange={(model) => setOptions({ ...options, model })} />
              <Choice label="Effort" id="ns-effort" value={options.effort} values={EFFORTS}
                onChange={(effort) => setOptions({ ...options, effort })} />
              <Choice label="Permission mode" id="ns-mode" value={options.permission_mode} values={MODES}
                onChange={(permission_mode) => setOptions({ ...options, permission_mode })} />
            </div>

            <Field label="Prompt" htmlFor="ns-prompt">
              <Textarea id="ns-prompt" rows={5} value={prompt} onChange={(e) => setPrompt(e.target.value)} />
            </Field>
            <Field label="Title (optional)" htmlFor="ns-title">
              <Input id="ns-title" value={title} autoComplete="off" onChange={(e) => setTitle(e.target.value)} />
            </Field>

            {refusal && <Notice>{refusal}</Notice>}
            <Button type="submit" disabled={busy || !machine || !cwd}>Start session</Button>
          </form>
        )}
      </div>
    </PageShell>
  )
}
