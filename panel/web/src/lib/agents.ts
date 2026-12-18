import type { Account, AgentReport } from '@/api/machines'
import { PERMISSION_MODES, modeLabel } from '@/lib/sessionOptions'

/** One agent as the Mac reports it. Every picker and control reads these entries and a
 *  session's own capabilities, never a list of its own. */
export type AgentEntry = AgentReport

/** One of Mooring's mode names. */
export type Mode = string

export const CLAUDE = 'claude'

/** What the panel calls an agent; any other agent is shown by its name. */
export const AGENT_LABELS: Record<string, string> = {
  claude: 'Claude',
  codex: 'Codex',
  hermes: 'Hermes',
  agy: 'Antigravity',
  opencode: 'OpenCode',
}

/** The command that signs an agent in, run in the machine's shell. */
const SIGN_IN: Record<string, string> = {
  claude: 'claude, then /login',
  codex: 'codex login',
  hermes: 'hermes model',
  agy: 'agy acp --login',
  opencode: 'opencode auth login',
}

type WithAgents = { agents?: AgentReport[] | null } | null | undefined
type WithAccounts = { accounts?: Account[] | null } | null | undefined

/** An agent's name for the owner: the label the Mac reported for an agent the owner added,
 *  else Mooring's own, else its id. */
export const agentLabel = (agent: string, entry?: Pick<AgentEntry, 'label'> | null): string =>
  entry?.label ?? AGENT_LABELS[agent] ?? agent

/** Turned off on its Mac by the owner: no new session of it starts there. */
export const isOff = (a: Pick<AgentEntry, 'enabled'>): boolean => a.enabled === false

/** Can start a new session: on, signed in (a sign-in not known reads as in) and not older than
 *  its minimum version. */
export const startable = (a: AgentEntry): boolean =>
  !isOff(a) && a.signed_in !== false && a.below_min !== true

/** The line for an agent the owner turned off on a Mac. */
export const offLine = (agent: string, entry: Pick<AgentEntry, 'label'> | null, machine: string): string =>
  `${agentLabel(agent, entry)} is off on ${machine} - turn it on in Mooring's Agents settings`

export const signInLine = (agent: string): string | null => SIGN_IN[agent] ?? null

/** The agents the Mac reported, in its order; none until it has. */
export function agentsOf(machine: WithAgents): AgentEntry[] {
  return machine?.agents ?? []
}

export function agentEntry(machine: WithAgents, agent: string): AgentEntry | null {
  return agentsOf(machine).find((a) => a.agent === agent) ?? null
}

/** The modes the agent keeps, in Mooring's order; a mode it lacks is never offered. */
export function modesOf(entry: Pick<AgentEntry, 'modes'> | null | undefined): Mode[] {
  const kept = entry?.modes ?? []
  return PERMISSION_MODES.filter((m) => kept.includes(m))
}

/** A mode picker's choices for the agent: its modes, the row's own first when the agent
 *  does not keep it, so a select never shows a value it cannot offer. */
export function modeChoices(entry: Pick<AgentEntry, 'modes'> | null | undefined, current: Mode | null): Mode[] {
  const modes = modesOf(entry)
  return current && !modes.includes(current) ? [current, ...modes] : modes
}

/** A capability flag of a session (`agent.identified`'s) or of an agent's entry; a flag left
 *  out, or capabilities not known yet, read as false. */
export function can(of: { capabilities?: Record<string, boolean> | null } | null | undefined, flag: string): boolean {
  return of?.capabilities?.[flag] === true
}

/** A capability flag of a session: its own (`agent.identified`'s), else its agent's on the Mac
 *  until it has identified. */
export function canSession(
  session: { agent: string; capabilities?: Record<string, boolean> | null },
  machine: WithAgents, flag: string,
): boolean {
  return can({ capabilities: session.capabilities ?? agentEntry(machine, session.agent)?.capabilities }, flag)
}

/** One agent's accounts on the Mac, in its order. */
export function accountsOf(machine: WithAccounts, agent: string): Account[] {
  return (machine?.accounts ?? []).filter((a) => a.agent === agent)
}

/** Two or more accounts of the agent on the Mac: only then is there an account to choose. */
export const hasAccountChoice = (machine: WithAccounts, agent: string): boolean =>
  accountsOf(machine, agent).length >= 2

/** The Account choice shows with a choice, and also while `value` pins an account the Mac no
 *  longer lists, so the owner can unpin it: a stale pin is refused as `unknown_account`. */
export const showsAccountChoice = (machine: WithAccounts, agent: string, value: number | null): boolean =>
  !!machine && (hasAccountChoice(machine, agent)
    || (value !== null && !accountsOf(machine, agent).some((a) => a.id === value)))

/** The account a session of `agent` without one runs on; null with none. */
export function activeAccount(machine: WithAccounts, agent: string): Account | null {
  return accountsOf(machine, agent).find((a) => a.active) ?? null
}

/** The Mac's account switch is cswap's, so only Claude's accounts switch. */
export const switchesAccounts = (agent: string): boolean => agent === CLAUDE

/** A new session's mode: `auto` for Claude and `ask` for any other agent, when the agent
 *  keeps it, else its first mode. The agent is named, not read from the entry: a Mac that has
 *  not reported its agents still has Claude's default. */
export function defaultMode(agent: string, entry: Pick<AgentEntry, 'modes'> | null | undefined): Mode {
  const preferred = agent === CLAUDE ? 'auto' : 'ask'
  const modes = modesOf(entry)
  return modes.includes(preferred) || modes.length === 0 ? preferred : modes[0]
}

/** A mode's name for an agent whose modes only decide about file edits: it runs shell
 *  commands without asking whatever the mode (`gates_commands` false, Hermes). */
const EDIT_MODE_LABELS: Record<string, string> = {
  ask: 'Ask before edits',
  auto_edit: 'Auto edit',
  full: 'Edit without asking',
}

/** What a mode is called for this agent: about file edits when its modes govern only those. */
export function modeWord(mode: string, capabilities: Record<string, boolean> | null | undefined): string {
  const editsOnly = capabilities != null && capabilities.gates_commands !== true
  return (editsOnly ? EDIT_MODE_LABELS[mode] : undefined) ?? modeLabel(mode)
}

/** The line for an agent that runs shell commands without asking (`gates_commands` not
 *  true); null for one that asks, or while its capabilities are not known. */
export function gatesWarning(agent: string, capabilities: Record<string, boolean> | null | undefined,
  label?: string): string | null {
  if (!capabilities || capabilities.gates_commands === true) return null
  return `${label ?? agentLabel(agent)} runs shell commands without asking, in every mode`
}
