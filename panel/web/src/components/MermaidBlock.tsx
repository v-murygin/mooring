import { useEffect, useState, type ReactNode } from 'react'

import { Button } from '@/components/ui/button'

/** Over this many characters a diagram is not drawn (spec P15) - and mermaid
 *  is not even loaded. Mermaid's own `maxTextSize` is set to the same. */
export const MAX_DIAGRAM_CHARS = 20000

/** The smallest a diagram is drawn, as a share of its natural width. */
const MIN_SCALE = 0.6

type Theme = 'neutral' | 'dark'
type Drawn = { svg: string } | { error: true }

/* Sanitized SVG per (theme, code), so a diagram scrolled past and back, or
   drawn twice in one transcript, renders once. Bounded: a long-lived tab
   reading many transcripts does not keep every drawing. */
const drawn = new Map<string, Drawn>()
const KEEP = 100

/* At most one render at a time: mermaid draws through one shared document
   node and is slow on a big chart, so a transcript full of diagrams queues
   instead of stalling the page all at once. */
let queue: Promise<unknown> = Promise.resolve()
let nextId = 0

/** One diagram. Rejects when the libraries cannot be loaded or set up; a
 *  render that mermaid refuses resolves as `{error: true}`. */
async function draw(code: string, theme: Theme): Promise<Drawn> {
  // Both libraries are loaded on the first diagram only: they are their own
  // chunks and the main bundle never carries them.
  const [{ default: mermaid }, { default: DOMPurify }] = await Promise.all([
    import('mermaid'),
    import('dompurify'),
  ])
  mermaid.initialize({
    startOnLoad: false,
    securityLevel: 'strict',
    htmlLabels: false,
    flowchart: { htmlLabels: false },
    maxTextSize: MAX_DIAGRAM_CHARS,
    maxEdges: 500,
    theme,
  })
  const id = `wm-mermaid-${++nextId}`
  try {
    const { svg } = await mermaid.render(id, code)
    const clean = DOMPurify.sanitize(svg, {
      USE_PROFILES: { svg: true, svgFilters: true },
      FORBID_TAGS: ['foreignObject', 'script'],
      FORBID_ATTR: ['href', 'xlink:href'],
      RETURN_DOM: true,
    }) as HTMLElement // RETURN_DOM answers the <body> holding the result
    // Mermaid shrinks a diagram to fit its column, which on a phone makes it
    // unreadably small. Below MIN_SCALE of its natural width it stops
    // shrinking, and the card scrolls sideways instead.
    const el = clean.querySelector('svg')
    const natural = parseFloat(el?.style.maxWidth ?? '')
    if (el && natural > 0) el.style.minWidth = `${Math.round(natural * MIN_SCALE)}px`
    return { svg: clean.innerHTML }
  } catch {
    return { error: true }
  } finally {
    // A failed render can leave mermaid's scratch node in the body.
    document.getElementById(`d${id}`)?.remove()
  }
}

function render(code: string, theme: Theme): Promise<Drawn> {
  const key = `${theme}\u0000${code}`
  const known = drawn.get(key)
  if (known) return Promise.resolve(known)
  const next = queue.then(() => draw(code, theme))
  queue = next.catch(() => {})
  // Only what mermaid itself answered is remembered. A failed chunk load (offline,
  // an expired Access session, a deploy that replaced the chunk) or a failed
  // initialize shows the note this once and is tried again on the next mount.
  return next.then((result) => {
    drawn.set(key, result)
    if (drawn.size > KEEP) drawn.delete(drawn.keys().next().value!)
    return result
  }, (): Drawn => ({ error: true }))
}

const themeNow = (): Theme => (document.documentElement.classList.contains('dark') ? 'dark' : 'neutral')

/** The panel's theme as mermaid names it, following the `dark` class on
 *  `<html>` (lib/theme.ts puts it there), so a theme switch redraws. */
function usePanelTheme(): Theme {
  const [theme, setTheme] = useState(themeNow)
  useEffect(() => {
    const observer = new MutationObserver(() => setTheme(themeNow()))
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
    return () => observer.disconnect()
  }, [])
  return theme
}

/** A ```mermaid fence drawn as a diagram card (spec P15), with "Show source"
 *  for the code. `source` is that code as the chat draws any fence; it is also
 *  what shows, with a muted note, when the diagram cannot or may not be drawn.
 *
 *  The SVG is mermaid's own in `strict` mode (no click handlers, no HTML
 *  labels), then sanitized by DOMPurify with no `foreignObject`, script or
 *  links, before it is put in the page. */
export function MermaidBlock({ code, source }: { code: string; source: ReactNode }) {
  const theme = usePanelTheme()
  const tooLarge = code.length > MAX_DIAGRAM_CHARS
  const [current, setCurrent] = useState<Drawn | null>(null)
  const [showSource, setShowSource] = useState(false)

  useEffect(() => {
    if (tooLarge) return
    let live = true
    void render(code, theme).then((d) => {
      if (live) setCurrent(d)
    })
    return () => { live = false }
  }, [code, theme, tooLarge])

  const note = (text: string) => (
    <div className="flex min-w-0 flex-col gap-1.5">
      {source}
      <p className="text-meta text-muted-foreground">{text}</p>
    </div>
  )
  if (tooLarge) return note('Diagram too large to draw')
  // While a theme switch redraws, the previous drawing stays up.
  if (current && 'error' in current) return note('Could not draw this diagram')

  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <div className="min-w-0 overflow-x-auto rounded-lg bg-surface p-3">
        {current ? (
          <div role="img" aria-label="Diagram" className="[&_svg]:mx-auto" dangerouslySetInnerHTML={{ __html: current.svg }} />
        ) : (
          <p className="text-meta text-muted-foreground">Drawing the diagram</p>
        )}
      </div>
      <div>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          aria-expanded={showSource}
          onClick={() => setShowSource((v) => !v)}
          className="text-muted-foreground coarse:min-h-11"
        >
          {showSource ? 'Hide source' : 'Show source'}
        </Button>
      </div>
      {showSource && source}
    </div>
  )
}
