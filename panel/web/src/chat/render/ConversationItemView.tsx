// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/MessageView.tsx (MIT)
import { useContext, useLayoutEffect, useRef, useState } from 'react'
import type * as React from 'react'
import { Bot } from 'lucide-react'

import { cn } from '@/lib/utils'

import { ForkAtContext } from '../forkAt'
import type { AssistantBlock, ConversationItem, SubagentRun } from '../model'
import { RunContext, stepsOf } from '../runs'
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

/** The subagent runs whose call is not loaded, as one folded row at the top of
 *  the chat. Opened, one compact line per run in a box held to half the screen; a
 *  line opens its run in the run sheet. */
function UnlinkedRuns({ id, runs }: { id: string; runs: SubagentRun[] }) {
  const openRun = useContext(RunContext)
  const line = 'flex min-h-8 w-full min-w-0 items-center gap-2 rounded-md px-2 text-left coarse:min-h-11'
  return (
    <Fold
      id={id}
      icon={Bot}
      summary={
        <span className="num min-w-0 flex-1 truncate text-body text-muted-foreground">
          {runs.length} subagent {runs.length === 1 ? 'run' : 'runs'} not linked to a call
        </span>
      }
    >
      {() => (
        <ul className="flex max-h-[50vh] min-w-0 flex-col overflow-y-auto overscroll-contain">
          {runs.map((run) => {
            const steps = stepsOf(run.children).length
            const label = (
              <>
                <span className="min-w-0 flex-1 truncate text-meta text-muted-foreground">
                  <span className="font-medium">Subagent</span>
                  {run.agentType ? <> <span translate="no">{run.agentType}</span></> : null}
                </span>
                {steps > 0 && <Steps count={steps} />}
              </>
            )
            return (
              <li key={run.key} className="min-w-0">
                {openRun ? (
                  <button
                    type="button"
                    onClick={() => openRun(run.key)}
                    className={cn(line, 'hover:bg-well focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring active:opacity-70')}
                  >
                    {label}
                  </button>
                ) : <div className={line}>{label}</div>}
              </li>
            )
          })}
        </ul>
      )}
    </Fold>
  )
}

/** One chat row, in Happy's rhythm (MessageView): the owner's prompt a bubble (with "Fork
 *  from here" beside its Copy key when `ForkAtContext` names its conversation), the agent's
 *  prose bare, tool calls compact rows, dividers centred muted text, everything else a
 *  folded row. Spacing is padding, never margin, because each row is measured as drawn. */
export function ConversationItemView({ item }: { item: ConversationItem }) {
  const forking = useContext(ForkAtContext)
  let body: React.ReactNode
  let space = 'py-0.5'
  switch (item.kind) {
    case 'user': {
      const at = item.forkAt
      const onFork = forking && at && at.conversation === forking.conversation
        ? () => forking.fork(at.uuid)
        : undefined
      body = (
        <CopyMessage text={stripAnsi(item.text)} what="message" onFork={onFork}>
          <Prompt text={item.text} />
        </CopyMessage>
      )
      space = 'pb-3 pt-1.5'
      break
    }
    case 'assistant':
      body = (
        <div className="flex min-w-0 flex-col">
          {groupBlocks(visibleBlocks(item.blocks)).map((group, index) => group.type === 'text'
            ? <CopyMessage key={index} text={group.text} what="message" className="py-2.5"><Markdown text={group.text} /></CopyMessage>
            : <Trace key={index} blocks={group.blocks} foldKey={`${item.key}:${index}`} />)}
        </div>
      )
      space = ''
      break
    case 'divider':
      body = <Divider label={item.label} />
      space = 'py-2'
      break
    case 'summary':
      body = <SummaryConversationContent id={item.key} text={item.text} />
      break
    case 'attachment':
      body = <RawJson id={item.key} title={item.label} note="attachment" value={item.raw} />
      break
    case 'subagents':
      body = <UnlinkedRuns id={item.key} runs={item.runs} />
      break
    case 'raw':
      body = <RawJson id={item.key} title={entryType(item.raw)} note={item.reason} value={item.raw} />
      break
  }
  return <div className={cn('min-w-0', space)}>{body}</div>
}
