// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/app/(app)/session/[id]/info.tsx (MIT)

import { useState } from 'react'
import type * as React from 'react'
import { Monitor, Square } from 'lucide-react'

import { stopSession, type SessionDetail } from '@/api/sessions'
import type { Machine } from '@/api/machines'
import { AccountSwitch } from '@/components/AccountSwitch'
import { Age } from '@/components/Age'
import { Confirm } from '@/components/Confirm'
import { Item, ItemGroup } from '@/components/ItemGroup'
import { ProjectAvatar } from '@/components/ProjectAvatar'
import { ReportView } from '@/components/ReportView'
import { CommandNote } from '@/components/SessionActions'
import { SessionInfoExtras } from '@/components/SessionInfoExtras'
import { modelEffort, projectName, sessionTitle } from '@/components/SessionHeader'
import { Timeline } from '@/components/Timeline'
import { Sheet, SheetContent, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import type { CommandFollow } from '@/components/useCommandFollow'
import { supportsFeatures } from '@/lib/agentVersion'
import { toneText } from '@/lib/tone'
import { cn } from '@/lib/utils'

/** A group's title one level under "Session info" - ItemGroup's own look. */
function GroupTitle({ children }: { children: React.ReactNode }) {
  return <h3 className="text-meta font-medium text-muted-foreground text-balance">{children}</h3>
}

/** Session info (spec 6.3, Happy's session info screen): ONE body in two
 *  placements - a Sheet titled "Session info" below 1280, the
 *  `aside "Session details"` column from 1280. The column is drawn only while
 *  `open`; the sheet opens and shuts on `open`, and on closing hands focus to
 *  `returnFocus` (the header's info button), whichever control opened it.
 *
 *  Stop session lives here and nowhere else: it ends the session, where the
 *  composer's Interrupt only stops the turn. Resume is the ended dock's. The
 *  Stop follow-up (`stop`) is the Session frame's: it says the outcome under
 *  the header while Session info is shut, and here, under the Actions it
 *  belongs to, while it is open - so closing the sheet while the machine is
 *  answering hides nothing.
 *
 *  A machine whose agent is below 0.4.0 gets one muted line under the Actions
 *  (spec 2.3): the live mode switch, attachments, autocomplete and Changes
 *  are hidden there, and this says why. */
export function SessionInfo({ detail, machine, onChanged, stop, placement, open, onOpenChange, returnFocus }: {
  detail: SessionDetail
  machine: Machine | null
  onChanged: () => unknown
  stop: CommandFollow
  placement: 'sheet' | 'column'
  open: boolean
  onOpenChange: (open: boolean) => void
  returnFocus?: React.RefObject<HTMLElement | null>
}) {
  const s = detail.session
  const [confirmStop, setConfirmStop] = useState(false)
  const { busy, outcome, follow } = stop
  const ended = s.state === 'ended'
  const stoppable = !ended && s.origin !== 'external'

  const body = (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col items-center gap-1.5 text-center">
        <ProjectAvatar seed={`${s.machine_id}:${s.cwd}`} name={projectName(s)} size={56} faded={ended || !s.online} />
        <p className="mt-1 min-w-0 break-words text-lead font-semibold text-balance">{sessionTitle(s)}</p>
        <p className="text-meta text-muted-foreground">
          <span className="machine" translate="no">cs-{s.id}</span>
          <span aria-hidden="true"> · </span>
          <span className="sr-only">, </span>
          {s.origin}
        </p>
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

      {machine?.accounts && (
        <AccountSwitch machine={machine} onSwitched={onChanged} rows title={<GroupTitle>Account</GroupTitle>} />
      )}

      {/* An ended session's report is the ended dock's preview, opened in place
          there; saying it twice on one screen is noise. */}
      {!ended && <ReportView session={s} />}

      <ItemGroup title={<GroupTitle>Session</GroupTitle>}>
        <Item title="Origin" detail={s.origin} />
        <Item
          title="Machine"
          detail={(
            <>
              {s.machine_name}
              {!s.online && <span className={cn('ml-2', toneText.warn)}>offline</span>}
            </>
          )}
        />
        <Item title="Account" detail={s.account === null ? '-' : `#${s.account}`} />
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

      {confirmStop && (
        <Confirm
          title={`Stop ${sessionTitle(s)}?`}
          detail={`Ends the Claude Code session in cs-${s.id} on ${s.machine_name}. Resume starts it again.`}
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
