// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/MessageView.tsx (MIT)
import { useLayoutEffect, useRef, useState } from 'react'
import type * as React from 'react'
import { Bot } from 'lucide-react'

import { cn } from '@/lib/utils'

import type { AssistantBlock, ConversationItem } from '../model'
import { Steps } from './AssistantConversationContent'
import { CopyMessage } from './CopyMessage'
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

type Group = { type: 'text'; text: string } | { type: 'trace'; blocks: AssistantBlock[] }

/** An assistant item's blocks as prose and traces: consecutive blocks that
 *  are not prose - tool calls, thinking, an unknown block - are one trace. */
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

const PROMPT_LINES = 'line-clamp-[12]'

/** The owner's prompt: a bubble on the right (Happy's user bubble, in its
 *  colours), held to twelve lines with "Show more" when it runs past. */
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
      <div className="flex min-w-0 max-w-[85%] flex-col items-start rounded-xl bg-bubble px-3 py-1.5 text-prose text-bubble-foreground">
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

/** One chat row, in Happy's rhythm (MessageView). The owner's prompt is a
 *  bubble, 6px below what came before; the agent's prose stands on the page
 *  with no mark and no bubble, 10px above and below; its tool calls are
 *  compact rows 2px apart; dividers and events are centred muted text, 8px
 *  above and below. Everything that is not conversation - thinking,
 *  attachments, raw entries - is a folded row.
 *
 *  The spacing is padding, never margin: the chat measures each row as drawn,
 *  and a margin would escape the measurement. `nested` is a row inside a
 *  subagent or a tool's card, which keeps its own spacing and no wrapper. */
export function ConversationItemView({ item, nested = false }: {
  item: ConversationItem
  nested?: boolean
}) {
  let body: React.ReactNode
  let space = 'py-0.5'
  switch (item.kind) {
    case 'user':
      body = <CopyMessage text={stripAnsi(item.text)} what="message"><Prompt text={item.text} /></CopyMessage>
      space = 'pb-3 pt-1.5'
      break
    case 'assistant':
      body = (
        <div className="flex min-w-0 flex-col">
          {groupBlocks(visibleBlocks(item.blocks)).map((group, index) => group.type === 'text'
            ? <CopyMessage key={index} text={group.text} what="message" className="py-2.5"><Markdown text={group.text} /></CopyMessage>
            : <Trace key={index} blocks={group.blocks} renderItem={renderNested} />)}
        </div>
      )
      space = ''
      break
    case 'divider':
      body = <Divider label={item.label} />
      space = 'py-2'
      break
    case 'summary':
      body = <SummaryConversationContent text={item.text} />
      break
    case 'attachment':
      body = <RawJson title={item.label} note="attachment" value={item.raw} />
      break
    case 'subagent':
      body = (
        <Fold
          icon={Bot}
          summary={
            <span className="min-w-0 flex-1 truncate text-body text-muted-foreground">
              <span className="font-medium">Subagent</span>
              {item.agentType ? <> <span translate="no">{item.agentType}</span></> : null}
            </span>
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
      )
      break
    case 'raw':
      body = <RawJson title={entryType(item.raw)} note={item.reason} value={item.raw} />
      break
  }
  if (nested) return body
  return <div className={cn('min-w-0', space)}>{body}</div>
}
