/** The choices a session starts or resumes with, and the panel's defaults
 *  for a source that has none (an external row). New session, Resume and Fork
 *  all offer these. */
export const MODELS = ['opus', 'fable', 'sonnet', 'haiku']
export const EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max']
export const PERMISSION_MODES = ['acceptEdits', 'auto', 'bypassPermissions', 'manual', 'dontAsk', 'plan']

export const DEFAULT_OPTIONS = { model: 'opus', effort: 'high', permission_mode: 'auto' }

/** The list with the row's own value first when the list does not hold it,
 *  so a select never shows a value it cannot offer. */
export function withCurrent(options: string[], current: string | null): string[] {
  return current && !options.includes(current) ? [current, ...options] : options
}
