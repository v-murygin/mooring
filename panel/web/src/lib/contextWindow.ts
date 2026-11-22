/** What the composer knows about Claude model ids: the alias a chip prints
 *  and the context window the gauge divides by (spike S8). */

/** The aliases a session can be started or restarted with (New session's list). */
export const MODELS = ['opus', 'fable', 'sonnet', 'haiku']

const DEFAULT_WINDOW = 200_000
const MILLION = 1_000_000

/** Every allowlisted model reports a 1M window (spike S8, `/context`). */
const WINDOWS: Record<string, number> = {
  'claude-opus-5-5': MILLION,
  'claude-fable-5-2': MILLION,
  'claude-sonnet-5-5': MILLION,
  'claude-haiku-5-5': MILLION,
}

const ONE_M = /\[1m\]$/i

/** A transcript's model id as the chip prints it: `claude-opus-5-5` -> `opus`;
 *  an alias stays itself; an id this does not know prints raw. */
export function modelAlias(id: string | null): string | null {
  if (id === null || id === '') return null
  const bare = id.replace(ONE_M, '')
  if (MODELS.includes(bare)) return bare
  const family = /^claude-([a-z]+)(?:-|$)/.exec(bare)?.[1]
  return family !== undefined && MODELS.includes(family) ? family : id
}

/** The window the context gauge measures against: 1M when the row's model
 *  (the launch value) or the live id carries `[1m]`, else the S8 table for
 *  the live id, else 200k. */
export function contextWindow(liveModel: string | null, rowModel: string | null): number {
  if ((rowModel !== null && ONE_M.test(rowModel)) || (liveModel !== null && ONE_M.test(liveModel))) {
    return MILLION
  }
  return (liveModel !== null ? WINDOWS[liveModel] : undefined) ?? DEFAULT_WINDOW
}
