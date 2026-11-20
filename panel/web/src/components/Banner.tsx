import type * as React from 'react'

import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { cn } from '@/lib/utils'
import { toneChip, toneTint, type Tone } from '@/lib/tone'

type BannerKind = 'unreachable' | 'misconfigured' | 'stale'

// Fail visibly rather than serve stale data quietly. Each of these must be
// unmistakable for an empty column: "nothing waiting on you" is the panel's
// most dangerous screen if an error can produce it.
//
// The tone is what changed. Both weights used to come from `Alert`'s two
// variants, so `stale` - a warning that the reading may be wrong - rendered with
// no weight at all. Three kinds, three roles from the one scale, and the
// body stays `text-foreground` on every one of them: that is what holds it above
// 12:1 on its own tint, where the tone colour would not be.
const BANNER: Record<BannerKind, { tone: Tone; title: string; detail: React.ReactNode }> = {
  unreachable: {
    tone: 'bad',
    title: 'core is not answering',
    detail: 'The data in core is unaffected. Actions are disabled until it answers.',
  },
  misconfigured: {
    tone: 'bad',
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
    title: 'Showing older data',
    detail: 'The last refresh did not land. Nothing here is guaranteed current.',
  },
}

/** It owns NO outer margin, on the same rule as `Section` and `PageShell`: the
 *  gap under it belongs to the screen's `space-y-*`, never to the component.
 *
 *  It used to carry `mb-4`, and because a margin cannot know what wrapped it,
 *  the loudest thing the panel ever draws sat at a different height on nearly
 *  every screen - 40px inside Task's and Evidence's `space-y-6` where the two
 *  added up, 28px inside Events' `space-y-3`, 16px on Board and Run where it
 *  sits outside the stack, and Health had written a bare `<div>` around the
 *  banners specifically to stop the section rhythm doubling with it.
 *
 *  A screen that renders a banner outside its `space-y-*` stack now gets no gap
 *  at all, which is the correct pressure: move the banner into the stack. */
export function Banner({ kind }: { kind: BannerKind }) {
  const { tone, title, detail } = BANNER[kind]
  return (
    <Alert className={cn(toneChip[tone], toneTint[tone], 'text-foreground')}>
      <AlertTitle>{title}</AlertTitle>
      <AlertDescription>{detail}</AlertDescription>
    </Alert>
  )
}
