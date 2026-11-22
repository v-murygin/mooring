/** Claude Code's permission modes as the composer's mode chip says them
 *  (spec P2), and the ones Shift+Tab can reach (spike S1). */

export const MODE_WORDS: Record<string, string> = {
  manual: 'Ask first',
  acceptEdits: 'Accept edits',
  plan: 'Plan',
  auto: 'Auto',
  bypassPermissions: 'Bypass',
  dontAsk: "Don't ask",
}

/** The effort levels a session can be restarted with (New session's list). */
export const EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max']

/** The cycle is the same from every start mode; only a bypass start adds
 *  `--allow-dangerously-skip-permissions`, which puts Bypass in it. `dontAsk`
 *  is a start mode only - the first press leaves it for good. */
const CYCLE = ['manual', 'acceptEdits', 'plan', 'auto']
const BYPASS_CYCLE = ['manual', 'acceptEdits', 'plan', 'bypassPermissions', 'auto']

/** The modes Shift+Tab reaches in a session launched in `launchMode`, in
 *  cycle order. */
export function reachableModes(launchMode: string | null): string[] {
  return launchMode === 'bypassPermissions' ? BYPASS_CYCLE : CYCLE
}

/** A mode's word, or the mode itself for one this list does not know. */
export const modeWord = (mode: string): string => MODE_WORDS[mode] ?? mode
