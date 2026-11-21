import type * as React from 'react'
import { History, KeyRound, WifiOff, type LucideIcon } from 'lucide-react'

import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { cn } from '@/lib/utils'
import { toneText, type Tone } from '@/lib/tone'

type BannerKind = 'unreachable' | 'misconfigured' | 'stale'

// Fail visibly rather than serve stale data quietly. Each of these must be
// unmistakable for an empty list: "nothing waiting on you" is the panel's
// most dangerous screen if an error can produce it.
//
// Three kinds, three roles from the one scale. The drawing is Happy's
// connection line: a slim `card` strip, the icon and the title in the tone,
// the body in `text-foreground` beside it. The title is status text on
// `--card` (>= 4.66:1 for every tone, DESIGN.md 2.2), and the icon is the
// shape that tells bad from warn without the colour. `stale` - a warning that
// the reading may be wrong - carries the same weight as the other two: an
// error must never be mistakable for an empty list.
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
      className="flex items-start gap-2.5 rounded-md border-0 bg-card px-3 py-2 text-meta text-foreground"
    >
      <span className={cn('mt-0.5 shrink-0', toneText[tone])}>
        <Icon aria-hidden="true" strokeWidth={1.75} className="size-4" />
      </span>
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5">
        <AlertTitle className={cn('mb-0 text-meta font-semibold leading-snug', toneText[tone])}>{title}</AlertTitle>
        <AlertDescription className="text-meta text-foreground">{detail}</AlertDescription>
      </div>
    </Alert>
  )
}
