import { useState } from 'react'

import { denyJoin, listJoinRequests, type JoinRequest } from '@/api/joins'
import { ApproveJoinDialog } from '@/components/ApproveJoinDialog'
import { Item, ItemGroup } from '@/components/ItemGroup'
import { Notice } from '@/components/Notice'
import { Button } from '@/components/ui/button'
import { errorText } from '@/lib/utils'
import { usePoll } from '@/usePoll'

const minutesLeft = (iso: string) => Math.max(1, Math.ceil((Date.parse(iso) - Date.now()) / 60_000))

/** Macs that asked to connect and wait for the owner. The group exists only while a request
 *  is pending. The code is what the owner compares with the Mac's own screen, so it is shown
 *  in the machine style on every row, and two rows with one name get a warning to compare
 *  them. Deny acts at once (the Mac can ask again); Approve asks for the name first.
 *  `onChanged` runs after either, so the machine list refreshes with it. */
export function JoinRequests({ onChanged }: { onChanged: () => void }) {
  const { data, error, refresh } = usePoll(listJoinRequests)
  const [approving, setApproving] = useState<JoinRequest | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const [ended, setEnded] = useState<string | null>(null)
  const [denying, setDenying] = useState<string | null>(null)

  const requests = data ?? []
  if (requests.length === 0 && !error && !ended) return null

  const seen = new Set<string>()
  const twice = new Set<string>()
  for (const r of requests) {
    const key = r.name.toLowerCase()
    if (seen.has(key)) twice.add(r.name)
    seen.add(key)
  }

  async function deny(request: JoinRequest) {
    if (denying) return
    setFailed(null)
    setDenying(request.id)
    try {
      await denyJoin(request.id)
      await refresh()
      onChanged()
    } catch (err) {
      setFailed(errorText(err, 'The request was not denied'))
    } finally {
      setDenying(null)
    }
  }

  return (
    <div className="flex flex-col gap-2">
      {twice.size > 0 && (
        <Notice tone="warn">
          {`Two Macs ask to connect as ${[...twice].join(', ')}. Compare the codes before you approve.`}
        </Notice>
      )}
      {error && <Notice tone="warn">Could not check for Macs waiting to connect</Notice>}
      {ended && <Notice tone="warn">{ended}</Notice>}
      {requests.length > 0 && <ItemGroup title="Waiting to connect" footer="Approve only if the Mac shows the same code.">
        {requests.map((r) => (
          <Item
            key={r.id}
            title={<>New Mac <strong translate="no">{r.name}</strong> wants to connect</>}
            subtitle={<>
              Code <span className="machine">{r.fingerprint}</span> · {r.hostname ?? 'unknown host'}
              {' '}· agent {r.agent_version ?? '-'} · ends in {minutesLeft(r.expires_at)} min
            </>}
            right={
              <span className="flex items-center gap-1">
                <Button variant="pill" size="sm" onClick={() => setApproving(r)}>Approve</Button>
                <Button variant="ghost" size="sm" disabled={denying !== null}
                  onClick={() => void deny(r)}>Deny</Button>
              </span>
            }
          />
        ))}
      </ItemGroup>}
      {failed && <Notice>{failed}</Notice>}
      {approving && (
        <ApproveJoinDialog
          request={approving}
          onCancel={() => setApproving(null)}
          onApproved={() => { setApproving(null); setEnded(null); void refresh(); onChanged() }}
          onEnded={(message) => { setApproving(null); setEnded(message); void refresh(); onChanged() }}
        />
      )}
    </div>
  )
}
