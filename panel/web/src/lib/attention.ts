// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/web/FaviconPermissionIndicator.tsx (MIT)
// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/utils/web/faviconGenerator.ts (MIT)

/** The mark with an orange dot: the tab says "something waits on you" while
 *  the owner is in another tab. */
export const ATTENTION_ICON = '/assets/icons/icon-attention.svg'

type Original = {
  title: string
  icons: { link: HTMLLinkElement; href: string; type: string | null }[]
}

// What the page looked like before the first count, captured once: the title
// and every icon link (index.html has an SVG and a 32px PNG). Restoring puts
// back exactly these, so nothing here has to know what the page started with.
let original: Original | null = null
let shown = 0

function capture(): Original {
  return {
    title: document.title,
    icons: Array.from(document.querySelectorAll<HTMLLinkElement>('link[rel~="icon"]')).map((link) => ({
      link,
      href: link.getAttribute('href') ?? '',
      type: link.getAttribute('type'),
    })),
  }
}

/** Sessions waiting on the owner, outside the page: `(n) <title>` and the
 *  dotted favicon while n > 0, the original title and icons at 0.
 *
 *  A count that has not changed writes nothing - the list repolls every 15 s,
 *  and rewriting an icon link makes some browsers refetch it. */
export function setAttention(count: number): void {
  const n = Math.max(0, Math.floor(count))
  if (n === shown) return
  if (n === 0) {
    clearAttention()
    return
  }
  original ??= capture()
  document.title = `(${n}) ${original.title}`
  if (shown === 0) {
    for (const { link } of original.icons) {
      link.setAttribute('href', ATTENTION_ICON)
      link.setAttribute('type', 'image/svg+xml')
    }
  }
  shown = n
}

/** Back to the page's own title and icons - at a count of 0 and when the list
 *  that drives the count unmounts. A no-op when nothing is shown. */
export function clearAttention(): void {
  if (shown === 0 || !original) return
  document.title = original.title
  for (const { link, href, type } of original.icons) {
    link.setAttribute('href', href)
    if (type === null) link.removeAttribute('type')
    else link.setAttribute('type', type)
  }
  shown = 0
}
