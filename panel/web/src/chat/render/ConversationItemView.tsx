// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/MessageView.tsx (MIT)
import { useContext, useLayoutEffect, useRef, useState } from 'react'
import type * as React from 'react'

import { cn } from '@/lib/utils'

import { ForkAtContext } from '../forkAt'
import type { ChatItem } from '../items'
import { Cut, TraceRow } from './AssistantConversationContent'
import { CopyMessage } from './CopyMessage'
import { Divider } from './Divider'
import { Markdown } from './Markdown'
import { SummaryConversationContent } from './SummaryConversationContent'
import { Thinking } from './Thinking'
import { stripAnsi } from './tools/constants'

const PROMPT_LINES = 'line-clamp-[12]'

/** The owner's prompt: a bubble on the right (Happy's user bubble, in its
 *  colours), held to twelve lines with "Show more" when it runs past. An image
 *  the prompt carried is a word: its data never leaves the Mac. */
function Prompt({ text, images }: { text: string; images: number }) {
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
        {images > 0 && (
          <span className="num text-meta text-bubble-foreground/70">
            {images} {images === 1 ? 'image' : 'images'}
          </span>
        )}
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

/** One chat row, in Happy's rhythm (MessageView): the owner's prompt a bubble (with "Fork
 *  from here" beside its Copy key when the prompt has a `fork_at` and the chat can fork),
 *  the agent's prose bare, its tools, subagents, plans and todo lists compact rows, notices
 *  centred muted text, a summary a folded row. A text the agent cut says so. Spacing is
 *  padding, never margin, because each row is measured as drawn. */
export function ConversationItemView({ item }: { item: ChatItem }) {
  const forking = useContext(ForkAtContext)
  let body: React.ReactNode
  let space = 'py-0.5'
  switch (item.kind) {
    case 'user': {
      const at = item.fork_at
      const onFork = forking && at ? () => forking.fork(at) : undefined
      body = (
        <CopyMessage text={stripAnsi(item.text)} what="message" onFork={onFork}>
          <Prompt text={item.text} images={item.images?.length ?? 0} />
        </CopyMessage>
      )
      space = 'pb-3 pt-1.5'
      break
    }
    case 'message':
      body = (
        <CopyMessage text={item.text} what="message">
          <Markdown text={item.text} />
        </CopyMessage>
      )
      space = 'py-2.5'
      break
    case 'thinking':
      // An empty thinking block is a redacted one: nothing to show.
      if (item.text === '') return null
      body = <Thinking id={`thinking:${item.id}`} text={item.text} />
      break
    case 'notice':
      if (item.notice_kind === 'summary') {
        body = <SummaryConversationContent id={`summary:${item.id}`} text={item.text} />
      } else {
        body = <Divider label={item.text} />
        space = 'py-2'
      }
      break
    default:
      body = <TraceRow item={item} />
  }
  // A tool or plan row says it on its own line.
  const cut = (item.kind === 'user' || item.kind === 'message' || item.kind === 'thinking' || item.kind === 'notice')
    && item.truncated === true
  return (
    <div className={cn('min-w-0', space)}>
      {body}
      {cut && <div className="flex justify-end px-2"><Cut what="The agent cut this at its size limit" /></div>}
    </div>
  )
}
