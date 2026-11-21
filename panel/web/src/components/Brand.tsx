import { cn } from '@/lib/utils'

/** The mark: `public/assets/icons/icon.svg` redrawn in one ink.
 *
 *  The tile takes `currentColor` and the chevron and lamp are cut out of it in
 *  the ground colour, so the caller sets the whole mark with one text class:
 *  `text-foreground` in the sidebar's brand row, `text-subtle` for the large
 *  quiet mark on the empty main panel. Grayscale, like everything that is not
 *  a state: the lamp used to be the status magenta, and orange (its successor)
 *  is spent only on "waiting on you", so the mark carries no status colour at
 *  all. Decoration, `aria-hidden`: whatever holds it is named in words. */
export function BrandMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 512 512" aria-hidden="true" className={cn('shrink-0', className)}>
      <rect x="8" y="8" width="496" height="496" rx="112" fill="currentColor" />
      <path
        d="M143 174 L236 256 L143 338"
        fill="none"
        strokeWidth="46"
        strokeLinecap="round"
        strokeLinejoin="round"
        className="stroke-ground"
      />
      <circle cx="353" cy="323" r="38" className="fill-ground" />
      <circle cx="353" cy="323" r="69" fill="none" strokeOpacity=".35" strokeWidth="13" className="stroke-ground" />
    </svg>
  )
}

/** The mark and the "workflow" wordmark on one line: the sidebar's brand row
 *  (768+). Not a link by itself - the sidebar wraps it in its "Sessions home"
 *  link, so the name a reader hears is where it goes. */
export function Brand({ className }: { className?: string }) {
  return (
    <span className={cn('flex items-center gap-2 text-foreground', className)}>
      <BrandMark className="size-7" />
      <span className="text-body font-[650]">workflow</span>
    </span>
  )
}
