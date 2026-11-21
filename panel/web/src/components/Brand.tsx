import { toneText } from '@/lib/tone'
import { cn } from '@/lib/utils'

/** The mark and the "workflow" wordmark, at the top of the rail (md+ only).
 *
 *  The mark is `public/assets/icons/icon.svg` drawn inline in the theme's own
 *  tokens rather than its fixed dark hexes, so the tile is a card on whichever
 *  ground it sits on. The lamp is the one magenta that does not mean "waiting
 *  on you" - it is literally the lamp (DESIGN.md 5) - and it takes the
 *  `blocked` colour through `toneText`, so no status class is written here.
 *
 *  Not a link: the nav's five links are the whole of the nav, and the Sessions
 *  tile already goes home. */
export function Brand({ className }: { className?: string }) {
  return (
    <div className={cn('flex flex-col items-center gap-1', className)}>
      <svg viewBox="0 0 512 512" aria-hidden="true" className="size-9 shrink-0">
        <rect x="8" y="8" width="496" height="496" rx="112" strokeWidth="8" className="fill-surface stroke-border" />
        <path
          d="M143 174 L236 256 L143 338"
          fill="none"
          strokeWidth="46"
          strokeLinecap="round"
          strokeLinejoin="round"
          className="stroke-foreground"
        />
        <g className={toneText.blocked}>
          <circle cx="353" cy="323" r="38" fill="currentColor" />
          <circle cx="353" cy="323" r="69" fill="none" stroke="currentColor" strokeOpacity=".35" strokeWidth="13" />
        </g>
      </svg>
      <span className="text-caption font-[650] text-foreground">workflow</span>
    </div>
  )
}
