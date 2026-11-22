/** The agent version the 0.4.0 features need (spec 2.3). An agent below it
 *  drops the new frames and ignores the new start args, so the panel hides
 *  the live mode switch, attachments, autocomplete and Changes for a session
 *  on its machine rather than sending what nobody answers. */
export const AGENT_FEATURES_VERSION = '0.4.0'

const SEMVER = /^v?(\d+)\.(\d+)\.(\d+)/

function parts(version: string): [number, number, number] | null {
  const m = SEMVER.exec(version.trim())
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null
}

const REQUIRED = parts(AGENT_FEATURES_VERSION)!

/** True for an agent at 0.4.0 or later. An unknown or unreadable version is
 *  treated as old: a machine that never reported one gets the safe side. */
export function supportsFeatures(version: string | null | undefined): boolean {
  if (!version) return false
  const have = parts(version)
  if (!have) return false
  for (let i = 0; i < 3; i++) {
    if (have[i] !== REQUIRED[i]) return have[i] > REQUIRED[i]
  }
  return true
}
