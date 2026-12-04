import { useState } from 'react'
import { CircleCheck, CircleX, type LucideIcon } from 'lucide-react'

import { StateChip } from '@/components/StateChip'
import type { LampMotion } from '@/components/Lamp'
import { statusLabel, statusTone } from '@/lib/tone'

// The state language: what the lamp does for each word. A word this map
// has never heard of gets a still solid lamp on idle and prints verbatim. A
// silent Mac is Happy's faded dot beside the warn word; the WifiOff
// glyph is the list row's and the dock's, where the Mac itself is the news.
const LAMP: Record<string, { motion?: LampMotion; hollow?: boolean; faded?: boolean; icon?: LucideIcon }> = {
  starting: { motion: 'breathe', hollow: true },
  running: { motion: 'breathe' },
  ended: { hollow: true },
  'unknown - machine offline': { hollow: true, faded: true },
  'unknown - machine asleep': { hollow: true, faded: true },
  done: { icon: CircleCheck },
  failed: { icon: CircleX },
}

/** A status word, in the chip every state word in the panel uses. The word is
 *  `statusLabel`'s reading of it; the raw value stays in `data-state` for
 *  anything that matches on it.
 *
 *  A chip that turns to `needs_input` while mounted pings its lamp once - the
 *  arrival is the moment worth a movement. One already waiting when the page
 *  loads does not: nothing arrived, the owner just looked. */
export function StatusChip({ status }: { status: string }) {
  const [seen, setSeen] = useState(status)
  const [arrived, setArrived] = useState(false)
  // Caught during render, as Disclosure catches its rising edge, so the ping is
  // in the first paint of the new state rather than one frame late.
  if (status !== seen) {
    setSeen(status)
    setArrived(status === 'needs_input')
  }
  const lamp = LAMP[status] ?? {}
  return (
    <StateChip
      data-state={status}
      label={statusLabel(status)}
      tone={statusTone(status)}
      icon={lamp.icon}
      motion={arrived ? 'ping' : lamp.motion}
      hollow={lamp.hollow}
      faded={lamp.faded}
    />
  )
}
