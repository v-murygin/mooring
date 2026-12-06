// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/agentInputPrimaryAction.ts (MIT)

export type PrimaryAction = 'send' | 'interrupt' | 'idle'

/** What the composer's one round button does right now: `interrupt` when the agent works,
 *  the box is empty and the Mac is reachable; `send` when there is text and the Mac is
 *  reachable (typing never turns the button into an abort); `idle` otherwise. */
export function primaryAction({ hasText, offline, working }: {
  hasText: boolean
  offline: boolean
  working: boolean
}): PrimaryAction {
  if (working && !hasText && !offline) return 'interrupt'
  if (hasText && !offline) return 'send'
  return 'idle'
}
