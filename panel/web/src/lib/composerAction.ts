// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/agentInputPrimaryAction.ts (MIT)

export type PrimaryAction = 'send' | 'interrupt' | 'idle'

/** What the composer's one round button does right now: `interrupt` when the agent works,
 *  the box is empty, the viewer writes and the Mac is reachable (an open dialog does not stop
 *  it); `send` when there is text, no dialog and the same conditions (typing never turns the
 *  button into an abort); `idle` otherwise. */
export function primaryAction({ hasText, writer, dialog, offline, working }: {
  hasText: boolean
  writer: boolean
  dialog: boolean
  offline: boolean
  working: boolean
}): PrimaryAction {
  if (working && writer && !hasText && !offline) return 'interrupt'
  if (hasText && writer && !dialog && !offline) return 'send'
  return 'idle'
}
