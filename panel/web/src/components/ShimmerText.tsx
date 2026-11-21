// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/ShimmerText.web.tsx (MIT)

import { cn } from '@/lib/utils'

/** A working session's title: a light sweep across the text, Happy's "it is
 *  thinking" instead of a chip or a badge.
 *
 *  A gradient clipped to the glyphs (muted -> foreground -> muted, 300% wide,
 *  moved by `animate-shimmer`). The text itself is untouched, so anything that
 *  reads the title reads it here too. The shimmer is never the only sign: the
 *  caller writes the state word beside it (`sr-only` "running" on a row).
 *
 *  Under reduced motion it is plain muted text - no gradient, no movement - so
 *  a still frame of the sweep never sits half-highlighted. */
export function ShimmerText({ children, className }: { children: string; className?: string }) {
  return (
    <span
      data-shimmer=""
      className={cn(
        'motion-safe:animate-shimmer motion-safe:bg-[linear-gradient(110deg,hsl(var(--muted-foreground))_35%,hsl(var(--foreground))_50%,hsl(var(--muted-foreground))_65%)] motion-safe:bg-[length:300%_100%] motion-safe:bg-no-repeat motion-safe:bg-clip-text motion-safe:text-transparent motion-reduce:text-muted-foreground',
        className,
      )}
    >
      {children}
    </span>
  )
}
