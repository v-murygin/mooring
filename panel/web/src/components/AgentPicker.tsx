import { Link } from 'react-router-dom'

import type { Machine } from '@/api/machines'
import { type AgentEntry, agentLabel, agentsOf, gatesWarning, isOff, offLine, signInLine, startable } from '@/lib/agents'

const unusable = (a: AgentEntry) => !startable(a)

/** The agent of a new session, a resume from the history list or a schedule: one radio per
 *  agent the Mac reports, Segmented's look. An agent the owner turned off on the Mac is
 *  disabled with a line that says where to turn it on. A signed-out agent is disabled, and a line under
 *  the choices says where to sign it in, its command linked to the machine's shell; one older
 *  than its minimum version is disabled with a line that says to update it instead. An agent
 *  that runs shell commands without asking carries the warning as its description. `fixed`
 *  shows the one agent a resume must keep. */
export function AgentPicker({ machine, value, onChange, fixed = false }: {
  machine: Pick<Machine, 'id' | 'name' | 'agents'>
  value: string | null
  onChange: (agent: string) => void
  fixed?: boolean
}) {
  const agents = agentsOf(machine).filter((a) => !fixed || a.agent === value)
  const out = fixed ? [] : agents.filter(unusable)
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <div role="radiogroup" aria-label="Agent"
        className="inline-flex max-w-full flex-wrap items-center gap-0.5 self-start rounded-full bg-well p-0.5">
        {agents.map((a) => {
          const off = !fixed && unusable(a)
          return (
            <button
              key={a.agent}
              type="button"
              role="radio"
              aria-checked={a.agent === value}
              disabled={off}
              title={gatesWarning(a.agent, a.capabilities, agentLabel(a.agent, a)) ?? undefined}
              onClick={() => { if (a.agent !== value && !fixed) onChange(a.agent) }}
              className="inline-flex h-8 min-w-0 items-center justify-center whitespace-nowrap rounded-full px-3 text-body font-medium text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background disabled:opacity-50 disabled:hover:text-muted-foreground aria-checked:bg-surface aria-checked:text-foreground aria-checked:shadow-sm aria-checked:ring-1 aria-checked:ring-inset aria-checked:ring-border-strong coarse:h-11"
            >
              {agentLabel(a.agent, a)}
            </button>
          )
        })}
      </div>
      {out.map((a) => {
        if (isOff(a)) {
          return (
            <p key={a.agent} className="text-meta text-muted-foreground text-pretty">
              {offLine(a.agent, a, machine.name)}
            </p>
          )
        }
        if (a.below_min) {
          return (
            <p key={a.agent} className="text-meta text-muted-foreground text-pretty">
              {`Update ${agentLabel(a.agent, a)} on ${machine.name} - it needs ${a.min_version} or later`}
            </p>
          )
        }
        const line = signInLine(a.agent)
        return (
          <p key={a.agent} className="text-meta text-muted-foreground text-pretty">
            {`${agentLabel(a.agent, a)}: Sign in on ${machine.name} first`}
            {line && (
              <>
                {' - run '}
                <Link to={`/machines/${machine.id}/shell`} className="machine underline underline-offset-2" translate="no">
                  {line}
                </Link>
                {' in its shell'}
              </>
            )}
          </p>
        )
      })}
    </div>
  )
}
