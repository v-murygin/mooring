/** The agent version the 0.4.0 features need. An agent below it
 *  drops the new frames and ignores the new start args, so the panel hides
 *  the live mode switch, attachments, autocomplete and Changes for a session
 *  on its machine rather than sending what nobody answers. */
export const AGENT_FEATURES_VERSION = '0.4.0'

/** The agent version that cuts a fork at a chosen prompt (`fork_at`): below it
 *  the chat has no "Fork from here", and core refuses one. */
export const FORK_AT_VERSION = '0.8.0'

const SEMVER = /^v?(\d+)\.(\d+)\.(\d+)/

function parts(version: string): [number, number, number] | null {
  const m = SEMVER.exec(version.trim())
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null
}

/** True for an agent at `required` (by default 0.4.0) or later. An unknown or
 *  unreadable version is treated as old: a machine that never reported one
 *  gets the safe side. */
export function supportsFeatures(version: string | null | undefined, required = AGENT_FEATURES_VERSION): boolean {
  if (!version) return false
  const have = parts(version)
  const need = parts(required)
  if (!have || !need) return false
  for (let i = 0; i < 3; i++) {
    if (have[i] !== need[i]) return have[i] > need[i]
  }
  return true
}
