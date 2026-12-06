import type { AgentModel, AgentReport } from '@/api/machines'

/** The efforts in the order of their strength. */
const EFFORT_ORDER = ['minimal', 'low', 'medium', 'high', 'xhigh', 'max']

/** The effort a picker starts on when the model takes it. */
const PREFERRED_EFFORT = 'high'

type WithAgents = { agents?: Pick<AgentReport, 'agent' | 'models' | 'default_model'>[] | null } | null | undefined

const entry = (machine: WithAgents, agent: string) => machine?.agents?.find((a) => a.agent === agent)

/** The models the Mac reported for `agent`, in its order; none until it has. Every
 *  model picker reads these for the picked agent and nothing else. */
export function modelsFor(machine: WithAgents, agent: string): AgentModel[] {
  return (entry(machine, agent)?.models ?? []).map((m) => (m.label ? { ...m, label: shortLabel(m.label) } : m))
}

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
