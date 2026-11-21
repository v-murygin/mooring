// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/agentInputPrimaryAction.ts (MIT)

export type PrimaryAction = 'send' | 'interrupt' | 'idle'

/** What the composer's one round button does right now.
 *
 *  - `interrupt` when the agent is working, the box is empty, the viewer is the
 *    writer and the Mac is reachable. An open dialog does NOT stop it: a blocked
 *    send must not suppress Stop - an agent stuck in a menu is exactly the one
 *    with no other way out.
 *  - `send` when there is text, the viewer is the writer, no dialog is open
 *    (the guarded message box's rule) and the Mac is reachable. As soon as the
 *    owner starts a follow-up, sending wins over interrupting, so typing never
 *    turns the button into one that aborts work.
 *  - `idle` otherwise: a disabled Send. */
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
