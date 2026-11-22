// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/ShimmerText.web.tsx (MIT)

import { cn } from '@/lib/utils'

/** A working session's title with a light sweep across it (Happy's "it is thinking"): a
 *  gradient clipped to the glyphs, the text untouched, never the only sign. Plain muted text
 *  under reduced motion. */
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
