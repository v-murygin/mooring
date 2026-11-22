import { useCallback, useEffect, useState } from 'react'

import {
  addPushSubscription, getPushConfig, listPushSubscriptions, removePushSubscription, sendTestPush,
  type PushSubscriptionRow,
} from '@/api/push'
import { ApiError } from '@/api/client'
import { Age } from '@/components/Age'
import { Confirm } from '@/components/Confirm'
import { Item, ItemGroup } from '@/components/ItemGroup'
import { Notice } from '@/components/Notice'
import { Button } from '@/components/ui/button'
import * as push from '@/lib/push'
import { cn } from '@/lib/utils'

/** Why the switch cannot be turned on here, in the owner's words (spec P13). */
const BLOCKED: Record<Exclude<push.PushSupport, 'ok'>, string> = {
  unsupported: 'This browser has no web push',
  'install-first': 'Add the panel to the Home Screen, open it from there, then turn this on',
  denied: 'Notifications are blocked for this site in the browser settings',
}
const NOT_CONFIGURED = 'Push is not configured on this panel'

type Message = { tone: 'bad' | 'warn' | 'idle'; text: string }

const failure = (err: unknown, fallback: string): Message => ({
  tone: 'bad',
  text: err instanceof Error && err.message ? err.message : fallback,
})

/** The switch's look: a track and a knob. The row it sits in is the button
 *  and says on or off with `aria-pressed`; this is drawn only. */
function Knob({ on }: { on: boolean }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        'relative inline-flex h-6 w-10 shrink-0 rounded-full transition-colors duration-150 motion-reduce:transition-none',
        on ? 'bg-primary' : 'bg-border-strong',
      )}
    >
      <span
        className={cn(
          'absolute top-0.5 size-5 rounded-full bg-background shadow-sm transition-transform duration-150 motion-reduce:transition-none',
          on ? 'translate-x-[1.125rem]' : 'translate-x-0.5',
        )}
      />
    </span>
  )
}

const deviceName = (row: PushSubscriptionRow) => row.label ?? row.endpoint_host ?? 'Unknown device'

/** Settings > Notifications on this device (spec P13): the switch for this
 *  browser, a test push, and every device core pushes to.
 *
 *  "This device" is the browser's own subscription matched to the `{id}` core
 *  answered when it was stored (`lib/push` keeps that pair): core's list names
 *  only an endpoint's host, never the endpoint. The switch is on only when the
 *  browser holds that subscription AND core still lists its id - a device
 *  removed from another screen, or dropped after twenty failures, reads off
 *  here and turning it on stores it again.
 *
 *  The link heals itself: a browser subscription with no stored pair, or a
 *  pair for another endpoint (the worker renewed the subscription, or site
 *  data was cleared), is stored again with this device's label on load. A
 *  device removed elsewhere is not re-added by this - its stored endpoint
 *  still matches. While core's list cannot be read, a linked device counts
 *  as on, so it can always be turned off. */
export function PushSettings() {
  const [publicKey, setPublicKey] = useState<string | null | undefined>(undefined)
  const [rows, setRows] = useState<PushSubscriptionRow[] | null>(null)
  const [browserSub, setBrowserSub] = useState<PushSubscription | null>(null)
  const [support, setSupport] = useState<push.PushSupport>(push.pushSupport)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<Message | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [removing, setRemoving] = useState<PushSubscriptionRow | null>(null)

  const refresh = useCallback(async () => {
    const [config, list, sub] = await Promise.allSettled([
      getPushConfig(), listPushSubscriptions(), push.currentSubscription(),
    ])
    const current = sub.status === 'fulfilled' ? sub.value : null
    let listed = list.status === 'fulfilled' ? list.value : null
    if (current && push.loadThisDevice()?.endpoint !== current.endpoint) {
      try {
        const { id } = await addPushSubscription(current.toJSON(), push.deviceLabel(navigator.userAgent))
        push.saveThisDevice({ id, endpoint: current.endpoint })
        listed = await listPushSubscriptions()
      } catch { /* best effort: the next load tries again */ }
    }
    if (config.status === 'fulfilled') setPublicKey(config.value.public_key)
    if (listed !== null) setRows(listed)
    setBrowserSub(current)
    setSupport(push.pushSupport())
    const failed = config.status === 'rejected' ? config : list.status === 'rejected' ? list : null
    setLoadError(failed ? failure(failed.reason, 'Could not load push settings').text : null)
  }, [])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const stored = push.loadThisDevice()
  const thisId = browserSub && stored?.endpoint === browserSub.endpoint ? stored.id : null
  const on = thisId !== null && (rows === null || rows.some((r) => r.id === thisId))
  const blocked = publicKey === null ? NOT_CONFIGURED : support !== 'ok' ? BLOCKED[support] : null
  // Off stays possible when blocked or unloaded: a device that is on can always be turned off.
  const switchable = !busy && (on || (publicKey !== undefined && rows !== null && blocked === null))

  async function act(work: () => Promise<Message | null>) {
    setBusy(true)
    setMessage(null)
    try {
      setMessage(await work())
    } finally {
      await refresh()
      setBusy(false)
    }
  }

  async function turnOff(id: number): Promise<void> {
    await removePushSubscription(id).catch((err: unknown) => {
      // Already gone from core is what was asked for.
      if (!(err instanceof ApiError && err.status === 404)) throw err
    })
    await push.unsubscribe()
    push.forgetThisDevice()
  }

  const toggle = () => act(async () => {
    if (on && thisId !== null) {
      try {
        await turnOff(thisId)
        return null
      } catch (err) {
        return failure(err, 'Could not turn push off')
      }
    }
    if (!publicKey) return null
    let sub: PushSubscription
    try {
      sub = await push.subscribe(publicKey)
    } catch (err) {
      const reason = err instanceof Error ? err.message : ''
      if (reason === 'denied') return null // the blocked line says it
      if (reason === 'dismissed') return { tone: 'warn', text: 'Notifications were not allowed' }
      return failure(err, 'This browser refused the subscription')
    }
    try {
      const { id } = await addPushSubscription(sub.toJSON(), push.deviceLabel(navigator.userAgent))
      push.saveThisDevice({ id, endpoint: sub.endpoint })
      return null
    } catch (err) {
      return failure(err, 'Could not store the subscription')
    }
  })

  const test = () => act(async () => {
    if (!browserSub) return null
    try {
      const result = await sendTestPush(browserSub.endpoint)
      if (result === 'ok') return { tone: 'idle', text: 'Test sent - it should arrive in a few seconds' }
      if (result === 'gone') return { tone: 'warn', text: 'The push service no longer knows this device - turn push off and on again' }
      return { tone: 'bad', text: 'The push service refused the test' }
    } catch (err) {
      return failure(err, 'Could not send the test')
    }
  })

  const remove = (row: PushSubscriptionRow) => act(async () => {
    try {
      if (row.id === thisId) await turnOff(row.id)
      else await removePushSubscription(row.id)
      return null
    } catch (err) {
      return failure(err, 'Could not remove the device')
    }
  })

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-1.5">
        <ItemGroup>
          <Item
            title="Push notifications on this device"
            right={<Knob on={on} />}
            aria-pressed={on}
            disabled={!switchable}
            onClick={() => void toggle()}
          />
          {on && <Item title="Send a test" disabled={busy} onClick={() => void test()} />}
        </ItemGroup>
        {blocked !== null && !on && (
          <p className="px-4 text-meta text-muted-foreground text-pretty">{blocked}</p>
        )}
      </div>
      {loadError && <Notice>{loadError}</Notice>}
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      {rows !== null && (
        <ItemGroup title="Devices">
          {rows.length === 0 ? (
            <Item title="No devices yet" subtitle="Turn push on on a phone or a computer to add it here" />
          ) : (
            rows.map((row) => (
              <Item
                key={row.id}
                title={row.id === thisId ? `${deviceName(row)} (this device)` : deviceName(row)}
                subtitle={
                  <>
                    added <Age iso={row.created_at} /> ago
                    {' · '}
                    {row.last_ok_at ? <>last delivered <Age iso={row.last_ok_at} /> ago</> : 'nothing delivered yet'}
                    {row.failures > 0 && ` · ${row.failures} failed`}
                  </>
                }
                right={
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    disabled={busy}
                    aria-label={`Remove ${deviceName(row)}`}
                    onClick={() => setRemoving(row)}
                  >
                    Remove
                  </Button>
                }
              />
            ))
          )}
        </ItemGroup>
      )}
      {removing && (
        <Confirm
          title={`Remove ${deviceName(removing)}?`}
          detail="It stops getting push notifications. Turn push on again on that device to add it back."
          confirmLabel="Remove"
          destructive
          onCancel={() => setRemoving(null)}
          onConfirm={() => {
            const row = removing
            setRemoving(null)
            void remove(row)
          }}
        />
      )}
    </div>
  )
}
