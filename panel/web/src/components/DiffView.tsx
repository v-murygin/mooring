import { useMemo, useState } from 'react'

import type { FileDiff } from '@/api/sessions'
import { Notice } from '@/components/Notice'
import { Button } from '@/components/ui/button'
import { parse, type DiffLine, type Hunk } from '@/lib/unifiedDiff'
import { toneText, toneTint } from '@/lib/tone'
import { cn } from '@/lib/utils'

type Kind = DiffLine['kind']

// The chat's diff look (EditVisualizer): the good and bad tints on the whole
// line, the sign in the tone, the words for a reader only.
const TINT: Record<Kind, string> = { add: toneTint.good, del: toneTint.bad, ctx: '', meta: '' }
const SIGN: Record<Kind, string> = { add: '+', del: '-', ctx: ' ', meta: '' }
const SIGN_TONE: Record<Kind, string> = { add: toneText.good, del: toneText.bad, ctx: '', meta: '' }
const WORD: Record<Kind, string> = { add: 'added', del: 'removed', ctx: '', meta: '' }

/** Lines drawn before "Show all": a 512 KiB diff is tens of thousands of
 *  rows, and drawing them all at once freezes a phone for seconds. */
const FIRST_LINES = 2000

/** The hunks cut to their first `max` lines (headers do not count). */
function firstLines(hunks: Hunk[], max: number): Hunk[] {
  const out: Hunk[] = []
  let left = max
  for (const hunk of hunks) {
    if (left <= 0) break
    out.push(hunk.lines.length <= left ? hunk : { ...hunk, lines: hunk.lines.slice(0, left) })
    left -= hunk.lines.length
  }
  return out
}

/** One file's diff from the agent (spec P6): unified hunks with the line
 *  numbers of both sides, mono, scrolled sideways inside the block and never
 *  the page. A binary file has no text to show; a diff the agent cut at
 *  512 KiB shows what it holds and says so. A long diff draws its first 2000
 *  lines and offers the rest. Line numbers are for the eye; a reader hears
 *  "added:" / "removed:" and the line. */
export function DiffView({ diff }: { diff: FileDiff }) {
  const all = useMemo(() => (diff.binary ? [] : parse(diff.text)), [diff])
  const total = useMemo(() => all.reduce((n, h) => n + h.lines.length, 0), [all])
  const [showAll, setShowAll] = useState(false)
  const cut = !showAll && total > FIRST_LINES
  const hunks = cut ? firstLines(all, FIRST_LINES) : all

  if (diff.binary) {
    return <p className="px-4 py-3 text-meta text-muted-foreground">Binary file - no text to show</p>
  }
  return (
    <div className="flex min-w-0 flex-col gap-2">
      {hunks.length === 0 ? (
        <p className="px-4 py-3 text-meta text-muted-foreground">No text changes</p>
      ) : (
        <div className="overflow-x-auto py-1 font-mono text-meta" translate="no">
          {hunks.map((hunk, h) => (
            <div key={h} className="min-w-max">
              <div className="whitespace-pre px-3 py-1 text-muted-foreground">{hunk.header}</div>
              {hunk.lines.map((line, i) => (
                <div key={i} className={cn('flex whitespace-pre', TINT[line.kind])}>
                  <span aria-hidden="true" className="num w-10 shrink-0 select-none pr-1 text-right text-muted-foreground">
                    {line.old}
                  </span>
                  <span aria-hidden="true" className="num w-10 shrink-0 select-none pr-1 text-right text-muted-foreground">
                    {line.new}
                  </span>
                  <span aria-hidden="true" className={cn('w-5 shrink-0 select-none text-center', SIGN_TONE[line.kind])}>
                    {SIGN[line.kind]}
                  </span>
                  {WORD[line.kind] && <span className="sr-only">{WORD[line.kind]}: </span>}
                  <span className={cn('pr-3', line.kind === 'meta' && 'italic text-muted-foreground')}>
                    {line.text}
                  </span>
                </div>
              ))}
            </div>
          ))}
        </div>
      )}
      {cut && (
        <div className="px-3">
          <Button variant="ghost" size="sm" onClick={() => setShowAll(true)}>Show all {total} lines</Button>
        </div>
      )}
      {diff.truncated && (
        <div className="px-3 pb-2">
          <Notice tone="idle">Diff cut at 512 KB - open it in the terminal</Notice>
        </div>
      )}
    </div>
  )
}
