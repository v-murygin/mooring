/** The names of the choices a session starts or resumes with besides its model. Which modes
 *  an agent offers, and its default one, come from its entry (`lib/agents`); the models and
 *  their efforts are the Mac's own (`lib/agentModels`). */

/** Mooring's permission modes, in the order every picker shows them: the names the stored
 *  sessions, core, schedules and the bot use, whatever the agent calls them. */
export const PERMISSION_MODES = ['ask', 'auto_edit', 'plan', 'auto', 'allowed_only', 'full']

export const MODE_LABELS: Record<string, string> = {
  ask: 'Ask',
  auto_edit: 'Auto edit',
  plan: 'Plan',
  auto: 'Auto',
  allowed_only: 'Allowed only',
  full: 'Full access',
}

/** A mode's label, or the mode itself for one this list does not know. */
export const modeLabel = (mode: string): string => MODE_LABELS[mode] ?? mode

/** The effort a picker starts on for a source that has none (an external row). */
export const DEFAULT_EFFORT = 'high'

/** The list with the row's own value first when the list does not hold it,
 *  so a select never shows a value it cannot offer. */
export function withCurrent(options: string[], current: string | null): string[] {
  return current && !options.includes(current) ? [current, ...options] : options
}
