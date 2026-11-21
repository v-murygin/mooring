import type * as React from 'react'
import { History, KeyRound, WifiOff, type LucideIcon } from 'lucide-react'

import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { cn } from '@/lib/utils'
import { toneRail, toneText, toneTint, type Tone } from '@/lib/tone'

type BannerKind = 'unreachable' | 'misconfigured' | 'stale'

// Fail visibly rather than serve stale data quietly. Each of these must be
// unmistakable for an empty list: "nothing waiting on you" is the panel's
// most dangerous screen if an error can produce it.
//
// The tone is what changed. Both weights used to come from `Alert`'s two
// variants, so `stale` - a warning that the reading may be wrong - rendered with
// no weight at all. Three kinds, three roles from the one scale, and the
// body stays `text-foreground` on every one of them: that is what holds it above
// 11:1 on its own tint, where the tone colour would not be. The icon is the
// shape that tells bad from warn without the colour.
const BANNER: Record<BannerKind, {
  tone: Tone; icon: LucideIcon; title: string; detail: React.ReactNode
}> = {
  unreachable: {
    tone: 'bad',
    icon: WifiOff,
    title: 'core is not answering',
    detail: 'The data in core is unaffected. Actions are disabled until it answers.',
  },
  misconfigured: {
    tone: 'bad',
    icon: KeyRound,
    title: 'Panel misconfigured',
    detail: (
      <>
        core rejected this panel&apos;s token, so nothing here is a reading of its
        data. Check <span className="machine">WM_PANEL_TOKEN</span> and reload.
      </>
    ),
  },
  stale: {
    tone: 'warn',
    icon: History,
    title: 'Showing older data',
    detail: 'The last refresh did not land. Nothing here is guaranteed current.',
  },
}

/** It owns NO outer margin, on the same rule as `Section` and `PageShell`: the
 *  gap under it belongs to the screen's `space-y-*`, never to the component.
 *
 *  A margin cannot know what wrapped it. With one, the loudest thing the panel
 *  draws would sit at a different height on every screen: added to a
 *  `space-y-6` stack it doubles the gap, outside a stack it is the only gap.
 *
 *  A screen that renders a banner outside its `space-y-*` stack now gets no gap
 *  at all, which is the correct pressure: move the banner into the stack. */
export function Banner({ kind }: { kind: BannerKind }) {
  const { tone, icon: Icon, title, detail } = BANNER[kind]
  return (
    <Alert
      className={cn(
        'flex items-start gap-3 rounded-lg border-0 px-4 py-3 text-body text-foreground',
        toneRail[tone],
        toneTint[tone],
      )}
    >
      <span className={cn('mt-0.5 shrink-0', toneText[tone])}>
        <Icon aria-hidden="true" strokeWidth={1.75} className="size-4" />
      </span>
      <div className="flex min-w-0 flex-col gap-0.5">
        <AlertTitle className="mb-0 text-body font-semibold leading-snug">{title}</AlertTitle>
        <AlertDescription className="text-meta text-foreground">{detail}</AlertDescription>
      </div>
    </Alert>
  )
}
