// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/app/(app)/session/[id]/info.tsx (MIT)

import { useState } from 'react'
import type * as React from 'react'
import { Laptop, Monitor, Square, TriangleAlert } from 'lucide-react'

import { stopSession, type SessionDetail } from '@/api/sessions'
import { accountLabel, type Machine } from '@/api/machines'
import { AccountSwitch } from '@/components/AccountSwitch'
import { Age } from '@/components/Age'
import { Confirm } from '@/components/Confirm'
import { Item, ItemGroup } from '@/components/ItemGroup'
import { HandoffDialog } from '@/components/HandoffDialog'
import { ProjectAvatar } from '@/components/ProjectAvatar'
import { ReportView } from '@/components/ReportView'
import { CommandNote } from '@/components/SessionActions'
import { SessionInfoExtras } from '@/components/SessionInfoExtras'
import { SessionName } from '@/components/SessionName'
import { modelEffort, projectName, sessionTitle } from '@/components/SessionHeader'
import { Timeline } from '@/components/Timeline'
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import type { CommandFollow } from '@/components/useCommandFollow'
import { accountsOf, activeAccount, agentEntry, agentLabel, canSession, gatesWarning, hasAccountChoice, switchesAccounts } from '@/lib/agents'
import { supportsFeatures } from '@/lib/agentVersion'
import type { SessionSocket } from '@/lib/sessionSocket'
import { PR_LABEL, prTone } from '@/lib/pr'
import { toneText } from '@/lib/tone'
import { cn } from '@/lib/utils'

/** A group's title one level under "Session info" - ItemGroup's own look. */
function GroupTitle({ children }: { children: React.ReactNode }) {
  return <h3 className="text-meta font-medium text-muted-foreground text-balance">{children}</h3>
}

/** The session's account, of its agent: the one it is pinned to, else the agent's active one
 *  on the Mac, which it follows; `-` while neither is known. */
function sessionAccount(pinned: number | null, agent: string, machine: Machine | null): string {
  const number = pinned ?? activeAccount(machine, agent)?.id ?? null
  if (number === null) return '-'
  const found = accountsOf(machine, agent).find((a) => a.id === number)
  const name = found ? accountLabel(found) : `#${number}`
  return pinned === null ? `${name}, the Mac's active account` : `${name}, pinned`
}

/** Session info (Happy's session info screen): ONE body as a Sheet below 1280 and an
 *  `aside "Session details"` column from 1280; closing the sheet hands focus to
 *  `returnFocus`. Stop session lives only here (Interrupt only stops the turn); its
 *  follow-up shows here while open and under the header while shut. "Continue on the Mac" is
 *  offered on a live platform session whose agent reopens a conversation in a terminal
 *  (`continue_on_mac`), none yet waiting for a turn to end (`HandoffDialog`; `socket` is the
 *  one it interrupts through); a sent stop is followed as Stop is. An agent that runs shell
 *  commands without asking (`gates_commands` not true) is warned of. The accounts are the
 *  session agent's. Below agent 0.4.0 a muted line says why the newer actions are hidden. */
export function SessionInfo({ detail, machine, onChanged, stop, socket = null, placement, open, onOpenChange, returnFocus }: {
  detail: SessionDetail
  machine: Machine | null
  onChanged: () => unknown
  stop: CommandFollow
  socket?: SessionSocket | null
  placement: 'sheet' | 'column'
  open: boolean
  onOpenChange: (open: boolean) => void
  returnFocus?: React.RefObject<HTMLElement | null>
}) {
  const s = detail.session
  const [confirmStop, setConfirmStop] = useState(false)
  const [handingOff, setHandingOff] = useState(false)
  const { busy, outcome, follow } = stop
  const ended = s.state === 'ended'
  const stoppable = !ended && s.origin !== 'external'
  const continuable = s.origin === 'platform' && s.state !== 'ended' && s.state !== 'starting'
    && canSession(s, machine, 'continue_on_mac') && !s.handoff_pending && !s.stopping
  const agentName = agentLabel(s.agent)
  const warning = gatesWarning(s.agent, s.capabilities ?? agentEntry(machine, s.agent)?.capabilities)

  const body = (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col items-center gap-1.5 text-center">
        <ProjectAvatar seed={`${s.machine_id}:${s.cwd}`} name={projectName(s)} size={56} faded={ended || !s.online} />
        <div className="mt-1 flex w-full justify-center"><SessionName session={s} onRenamed={onChanged} /></div>
        <p className="text-meta text-muted-foreground">
          <span className="machine" translate="no">cs-{s.id}</span>
          <span aria-hidden="true"> · </span>
          <span className="sr-only">, </span>
          {s.origin}
        </p>
        {warning && (
          <p className="flex items-start gap-1.5 text-caption text-muted-foreground">
            <TriangleAlert aria-hidden="true" strokeWidth={1.75} className={cn('mt-0.5 size-3.5 shrink-0', toneText.warn)} />
            {warning}
          </p>
        )}
      </div>

      <div className="flex flex-col gap-2">
        <ItemGroup title={<GroupTitle>Actions</GroupTitle>}>
          {stoppable && (
            <Item
              icon={<Square />}
              title="Stop session"
              destructive
              disabled={busy !== null}
              onClick={() => setConfirmStop(true)}
            />
          )}
          {continuable && (
            <Item icon={<Laptop />} title="Continue on the Mac" disabled={busy !== null}
              onClick={() => setHandingOff(true)} />
          )}
          <Item icon={<Monitor />} title={`Open ${s.machine_name}`} to={`/machines?machine=${s.machine_id}`} chevron />
          <SessionInfoExtras
            session={s}
            machine={machine}
            onChanged={onChanged}
            // A sheet covers the tab it opens: it closes. The column stays.
            onTab={placement === 'sheet' ? () => onOpenChange(false) : undefined}
          />
        </ItemGroup>
        <CommandNote busy={busy} outcome={outcome} className="px-4" />
        {machine && !supportsFeatures(machine.agent_version) && (
          <p className="px-4 text-meta text-muted-foreground text-pretty">
            Update the agent on {machine.name} for live mode switch, attachments, autocomplete and Changes
          </p>
        )}
      </div>

      {machine && (
        // Claude with a choice lists every account with its Switch; any other session shows
        // the account it runs on and its limits, as information.
        <AccountSwitch machine={machine} agent={s.agent} onSwitched={onChanged} rows
          only={switchesAccounts(s.agent) && hasAccountChoice(machine, s.agent)
            ? undefined : (s.account ?? activeAccount(machine, s.agent)?.id ?? -1)}
          title={<GroupTitle>Account</GroupTitle>} />
      )}

      {/* An ended session's report is the ended dock's preview, opened in place
          there; saying it twice on one screen is noise. */}
      {!ended && <ReportView session={s} />}

      <ItemGroup title={<GroupTitle>Session</GroupTitle>}>
        <Item title="Origin" detail={s.origin} />
        <Item title="Agent" detail={agentName} />
        <Item
          title="Machine"
          detail={(
            <>
              {s.machine_name}
              {!s.online && <span className={cn('ml-2', toneText.warn)}>offline</span>}
            </>
          )}
        />
        <Item title="Account" detail={sessionAccount(s.account, s.agent, machine)} />
        <Item title="Project" detail={projectName(s)} />
        {/* Node titles, so the copy buttons are named by `aria-label`:
            "Copy folder path", "Copy session id". */}
        <Item
          title={<>Folder</>}
          aria-label="folder path"
          subtitle={<span className="machine break-all" translate="no">{s.cwd}</span>}
          copy={s.cwd}
        />
        <Item
          title={<>Id</>}
          aria-label="session id"
          detail={<span className="machine" translate="no">cs-{s.id}</span>}
          copy={`cs-${s.id}`}
        />
        {s.pr && s.pr_status && (
          <Item
            title="Pull request"
            detail={(
              <a
                href={s.pr.url}
                target="_blank"
                rel="noreferrer"
                className={cn('hover:underline', toneText[prTone(s.pr_status)])}
              >
                #{s.pr.number} · {PR_LABEL[s.pr_status]}
              </a>
            )}
          />
        )}
        <Item title="Model" detail={modelEffort(s)} />
        <Item title="Permission mode" detail={s.permission_mode ?? '-'} />
        <Item title="Generation" detail={String(s.generation)} />
      </ItemGroup>

      <ItemGroup title={<GroupTitle>Dates</GroupTitle>}>
        <Item title="Started" detail={<Age iso={s.created_at} />} />
        <Item title="Last activity" detail={<Age iso={s.last_activity_at} />} />
        {ended && s.end_reason && <Item title="Ended" detail={s.end_reason} />}
      </ItemGroup>

      <Timeline events={detail.events} />

      {handingOff && (
        <HandoffDialog
          session={s}
          socket={socket}
          onCancel={() => setHandingOff(false)}
          onSent={(result) => {
            setHandingOff(false)
            if ('command_id' in result) void follow('Continuing on the Mac', async () => result)
            else void onChanged()
          }}
        />
      )}

      {confirmStop && (
        <Confirm
          title={`Stop ${sessionTitle(s)}?`}
          detail={`Ends the ${agentName} session in cs-${s.id} on ${s.machine_name}. Resume starts it again.`}
          confirmLabel="Stop"
          destructive
          onConfirm={() => {
            setConfirmStop(false)
            void follow('Stopping', () => stopSession(s.id))
          }}
          onCancel={() => setConfirmStop(false)}
        />
      )}
    </div>
  )

  if (placement === 'column') {
    if (!open) return null
    return (
      <aside
        aria-label="Session details"
        className="min-h-0 min-w-0 overflow-y-auto overscroll-contain border-l-hairline border-border bg-sidebar px-4 pb-6 pt-safe [grid-area:info]"
      >
        <h2 className="flex min-h-[3.25rem] items-center px-1 text-body font-semibold">Session info</h2>
        {body}
      </aside>
    )
  }

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent
        aria-describedby={undefined}
        onCloseAutoFocus={(e) => {
          const target = returnFocus?.current
          if (target) {
            e.preventDefault()
            target.focus()
          }
        }}
      >
        <SheetHeader>
          <SheetTitle>Session info</SheetTitle>
        </SheetHeader>
        {body}
      </SheetContent>
    </Sheet>
  )
}
