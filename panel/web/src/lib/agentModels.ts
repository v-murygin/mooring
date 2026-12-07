import type { AgentModel, AgentReport } from '@/api/machines'

/** The efforts in the order of their strength. */
const EFFORT_ORDER = ['minimal', 'low', 'medium', 'high', 'xhigh', 'max']

/** The effort a picker starts on when the model takes it. */
const PREFERRED_EFFORT = 'high'

type WithAgents = { agents?: Pick<AgentReport, 'agent' | 'models' | 'default_model'>[] | null } | null | undefined

const entry = (machine: WithAgents, agent: string) => machine?.agents?.find((a) => a.agent === agent)

/** The value of an agent's alias for its own default model ("Default" in Claude Code). */
const DEFAULT_ALIAS = 'default'

/** The models the Mac reported for `agent`, in its order; none until it has. Every
 *  model picker reads these for the picked agent and nothing else. The default alias is left
 *  out while the Mac names the model it stands for as the default: it would be the same model
 *  twice. */
export function modelsFor(machine: WithAgents, agent: string): AgentModel[] {
  const found = entry(machine, agent)
  const twin = found?.default_model !== undefined && found.default_model !== null && found.default_model !== DEFAULT_ALIAS
  return (found?.models ?? [])
    .filter((m) => !(twin && m.value === DEFAULT_ALIAS))
    .map((m) => (m.label ? { ...m, label: shortLabel(m.label) } : m))
}

/** "Opus 4.8": a family name and a version. */
const VERSIONED = /^(.+?)\s+(\d+(?:\.\d+)*)$/

function newer(a: string, b: string): boolean {
  const x = a.split('.').map(Number)
  const y = b.split('.').map(Number)
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    if ((x[i] ?? 0) !== (y[i] ?? 0)) return (x[i] ?? 0) > (y[i] ?? 0)
  }
  return false
}

/** The models split for a picker: the newest of each family ("Opus 5.5", "Sonnet 5.5") and
 *  every model whose label is not "<family> <version>", then the older versions of a family,
 *  which a picker folds away. Both keep the Mac's order. */
export function splitOlder<T extends { label: string }>(models: T[]): { current: T[]; older: T[] } {
  const newest = new Map<string, string>()
  for (const m of models) {
    const match = VERSIONED.exec(m.label)
    if (!match) continue
    const [, family, version] = match
    const best = newest.get(family)
    if (best === undefined || newer(version, best)) newest.set(family, version)
  }
  const current: T[] = []
  const older: T[] = []
  for (const m of models) {
    const match = VERSIONED.exec(m.label)
    if (match && newest.get(match[1]) !== match[2]) older.push(m)
    else current.push(m)
  }
  return { current, older }
}

const EFFORT_LABELS: Record<string, string> = {
  none: 'None',
  minimal: 'Minimal',
  low: 'Low',
  medium: 'Medium',
  high: 'High',
  xhigh: 'Extra high',
  max: 'Max',
  ultra: 'Ultra',
  default: 'Default',
}

/** What an effort level is called on screen. */
export const effortLabel = (effort: string): string => EFFORT_LABELS[effort] ?? effort

/** A model's name without the agent's " (recommended)": the chip has no room for it. */
function shortLabel(label: string): string {
  return label.replace(/\s*\(recommended\)$/i, '')
}

/** The effort levels `model` takes on the Mac; none for a model without any, or one
 *  the Mac does not list. */
export function effortsFor(machine: WithAgents, agent: string, model: string): string[] {
  return modelsFor(machine, agent).find((m) => m.value === model)?.efforts ?? []
}

/** The Mac's own default model for `agent`, else its first; null with none. */
export function defaultModel(machine: WithAgents, agent: string): string | null {
  const found = entry(machine, agent)
  return found?.default_model ?? found?.models[0]?.value ?? null
}

/** `wanted` when the Mac offers it, else the Mac's default; null while the Mac has
 *  reported no models (core refuses a start then). */
export function pickModel(machine: WithAgents, agent: string, wanted: string | null): string | null {
  if (wanted !== null && modelsFor(machine, agent).some((m) => m.value === wanted)) return wanted
  return defaultModel(machine, agent)
}

/** The models as a picker's choices, the row's own value first when the Mac does not
 *  list it, so a select never shows a value it cannot offer. */
export function modelChoices(models: AgentModel[], current: string | null): { value: string; label: string }[] {
  const choices = models.map((m) => ({ value: m.value, label: m.label || m.value }))
  return current && !models.some((m) => m.value === current) ? [{ value: current, label: current }, ...choices] : choices
}

/** `current` when `efforts` lists it, else high, else the strongest listed effort below
 *  high, else the first listed (every one is stronger); any value stands when there is no
 *  list (core does not check an effort then). The same rule as the Telegram bot's. */
export function fitEffort(efforts: string[], current: string): string {
  if (efforts.length === 0 || efforts.includes(current)) return current
  if (efforts.includes(PREFERRED_EFFORT)) return PREFERRED_EFFORT
  const cap = EFFORT_ORDER.indexOf(PREFERRED_EFFORT)
  const below = efforts.filter((e) => EFFORT_ORDER.indexOf(e) !== -1 && EFFORT_ORDER.indexOf(e) <= cap)
  if (below.length === 0) return efforts[0]
  return below.reduce((a, b) => (EFFORT_ORDER.indexOf(b) > EFFORT_ORDER.indexOf(a) ? b : a))
}
