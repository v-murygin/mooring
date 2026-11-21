import { useLayoutEffect, useRef, useState } from 'react'
import type * as React from 'react'
import { Bot } from 'lucide-react'

import { cn } from '@/lib/utils'

import type { AssistantBlock, ConversationItem } from '../model'
import { Steps } from './AssistantConversationContent'
import { Divider } from './Divider'
import { Markdown } from './Markdown'
import { Fold, RawJson } from './RawJson'
import { SummaryConversationContent } from './SummaryConversationContent'
import { Trace } from './Trace'
import { stripAnsi } from './tools/constants'

const entryType = (raw: unknown): string =>
  typeof raw === 'object' && raw !== null && 'type' in raw && typeof raw.type === 'string'
    ? raw.type
    : 'line'

const renderNested = (item: ConversationItem) => <ConversationItemView item={item} nested />

/** An empty thinking block draws nothing, so it is not a row. */
const visibleBlocks = (blocks: AssistantBlock[]): AssistantBlock[] =>
  blocks.filter((block) => !(block.type === 'thinking' && block.text === ''))

/** Prose stands on its own; everything else - tool calls, thinking, an
 *  unknown block - is a row of the trace. */
const isTraceBlock = (block: AssistantBlock | undefined): boolean =>
  block !== undefined && block.type !== 'text'

type Group = { type: 'text'; text: string } | { type: 'trace'; blocks: AssistantBlock[] }

/** An assistant item's blocks as prose and traces: consecutive trace blocks
 *  are one trace. */
function groupBlocks(blocks: AssistantBlock[]): Group[] {
  const groups: Group[] = []
  for (const block of blocks) {
    const last = groups.at(-1)
    if (block.type === 'text') groups.push({ type: 'text', text: block.text })
    else if (last?.type === 'trace') last.blocks.push(block)
    else groups.push({ type: 'trace', blocks: [block] })
  }
  return groups
}

const assistantBlocks = (item: ConversationItem | undefined): AssistantBlock[] =>
  item?.kind === 'assistant' ? visibleBlocks(item.blocks) : []

/** The agent's mark in the gutter of a turn's first item: the brand mark at
 *  20px - the tile, its prompt chevron and the lamp (icon.svg, scaled). The
 *  lamp is the one magenta that does not mean "waiting on you" (DESIGN.md,
 *  brand mark). */
function AgentMark({ className }: { className: string }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 512 512" className={cn('absolute left-0 size-5', className)}>
      <rect x="8" y="8" width="496" height="496" rx="112" strokeWidth="16" className="fill-surface stroke-border-strong" />
      <path
        d="M143 174 L236 256 L143 338"
        fill="none"
        strokeWidth="46"
        strokeLinecap="round"
        strokeLinejoin="round"
        className="stroke-foreground"
      />
      <circle cx="353" cy="323" r="44" className="fill-st-blocked" />
    </svg>
  )
}

const PROMPT_LINES = 'line-clamp-[12]'

/** The owner's prompt: a bubble on the right, held to twelve lines with "Show
 *  more" when it runs past. */
function Prompt({ text }: { text: string }) {
  const body = useRef<HTMLParagraphElement>(null)
  const [all, setAll] = useState(false)
  const [over, setOver] = useState(false)
  useLayoutEffect(() => {
    const el = body.current
    if (el && !all) setOver(el.scrollHeight > el.clientHeight + 1)
  }, [text, all])
  return (
    <div className="flex justify-end">
      <div className="flex min-w-0 max-w-[85%] flex-col items-start rounded-xl rounded-br-sm bg-bubble px-3.5 py-2.5 text-body text-bubble-foreground">
        <p ref={body} className={cn('min-w-0 whitespace-pre-wrap break-words', !all && PROMPT_LINES)}>
          <span className="sr-only">You: </span>
          {stripAnsi(text)}
        </p>
        {over && !all && (
          <button
            type="button"
            onClick={() => setAll(true)}
            className="mt-1 rounded-sm text-meta font-medium underline decoration-bubble-foreground/40 underline-offset-2 hover:decoration-bubble-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring coarse:min-h-11"
          >
            Show more
          </button>
        )}
      </div>
    </div>
  )
}

/** One chat row. The owner's prompt is a bubble; the agent's reply is prose
 *  on the page beside its mark, with its tool calls as a trace of folded
 *  one-line rows; everything that is not conversation - thinking,
 *  attachments, raw entries - is folded shut.
 *
 *  `prev` and `next` are the rows around it in the list, for the spacing: a
 *  turn starts 20px below the last one, rows in a turn sit 12px apart, and two
 *  items whose traces meet close up so their trace reads as one. `nested` is a
 *  row inside a subagent, which has no gutter and no spacing of its own. */
export function ConversationItemView({ item, prev, next, nested = false }: {
  item: ConversationItem
  prev?: ConversationItem
  next?: ConversationItem
  nested?: boolean
}) {
  const gutter = !nested && 'pl-8'
  let body: React.ReactNode
  let joinTop = false
  let joinBottom = false
  switch (item.kind) {
    case 'user':
      body = <Prompt text={item.text} />
      break
    case 'assistant': {
      const blocks = visibleBlocks(item.blocks)
      const groups = groupBlocks(blocks)
      joinTop = !nested && isTraceBlock(blocks[0]) && isTraceBlock(assistantBlocks(prev).at(-1))
      joinBottom = !nested && isTraceBlock(blocks.at(-1)) && isTraceBlock(assistantBlocks(next)[0])
      const lead = !nested && prev?.kind !== 'assistant'
      body = (
        <div className={cn('relative flex min-w-0 flex-col gap-3', gutter)}>
          {lead && groups.length > 0 && (
            <AgentMark className={groups[0].type === 'trace' ? 'top-2 coarse:top-3' : 'top-0.5'} />
          )}
          {groups.map((group, index) => group.type === 'text'
            ? <Markdown key={index} text={group.text} />
            : (
              <Trace
                key={index}
                blocks={group.blocks}
                renderItem={renderNested}
                joinTop={joinTop && index === 0}
                joinBottom={joinBottom && index === groups.length - 1}
              />
            ))}
        </div>
      )
      break
    }
    case 'divider':
      body = <Divider label={item.label} />
      break
    case 'summary':
      body = <div className={cn('min-w-0', gutter)}><SummaryConversationContent text={item.text} /></div>
      break
    case 'attachment':
      body = <div className={cn('min-w-0', gutter)}><RawJson title={item.label} note="attachment" value={item.raw} /></div>
      break
    case 'subagent':
      body = (
        <div className={cn('min-w-0', gutter)}>
          <Fold
            icon={Bot}
            summary={
              <>
                <span className="shrink-0 text-meta font-semibold">Subagent</span>
                {item.agentType ? (
                  <span translate="no" className="machine min-w-0 truncate text-meta text-muted-foreground">{item.agentType}</span>
                ) : null}
              </>
            }
            trailing={<Steps count={item.children.length} />}
          >
            {() => (
              <div className="flex min-w-0 flex-col gap-2 border-l border-border-strong pl-3">
                {item.children.map((child) => (
                  <div key={child.key}>{renderNested(child)}</div>
                ))}
              </div>
            )}
          </Fold>
        </div>
      )
      break
    case 'raw':
      body = <div className={cn('min-w-0', gutter)}><RawJson title={entryType(item.raw)} note={item.reason} value={item.raw} /></div>
      break
  }
  if (nested) return body
  return (
    <div className={cn('min-w-0', item.kind === 'user' ? 'pt-3.5' : 'pt-1.5', joinTop && 'pt-0', joinBottom ? 'pb-0' : 'pb-1.5')}>
      {body}
    </div>
  )
}
