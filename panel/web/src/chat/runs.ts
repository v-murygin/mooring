import { createContext } from 'react'

import type { ConversationItem, ToolCall } from './model'

/** One subagent run as the run sheet draws it: a Task/Agent call's children, or a
 *  run from earlier in the session whose call is not loaded. */
export type Run = { key: string; name: string; label: string; agentType: string | null; children: ConversationItem[] }

export const callRunKey = (call: ToolCall): string => `tool:${call.id}`

/** A subagent's steps: its own tool calls, in order (Happy's TaskView). */
export function stepsOf(children: ConversationItem[]): ToolCall[] {
  return children.flatMap((item) => item.kind === 'assistant'
    ? item.blocks.flatMap((block) => (block.type === 'tool' ? [block.call] : []))
    : [])
}

const agentTypeOf = (input: unknown): string | null =>
  typeof input === 'object' && input !== null && 'subagent_type' in input
    && typeof input.subagent_type === 'string' && input.subagent_type !== ''
    ? input.subagent_type
    : null

/** The run with this key, at any depth: a subagent's own Task calls hold runs too.
 *  Looked up on every draw, so an open sheet follows the run as it grows. */
export function findRun(items: ConversationItem[], key: string): Run | null {
  for (const item of items) {
    if (item.kind === 'assistant') {
      for (const block of item.blocks) {
        if (block.type !== 'tool' || block.call.children.length === 0) continue
        const call = block.call
        if (callRunKey(call) === key) {
          return { key, name: call.name, label: call.summary, agentType: agentTypeOf(call.input), children: call.children }
        }
        const inner = findRun(call.children, key)
        if (inner) return inner
      }
    } else if (item.kind === 'subagents') {
      for (const run of item.runs) {
        if (run.key === key) {
          return { key, name: 'Subagent', label: run.agentType ?? '', agentType: run.agentType, children: run.children }
        }
        const inner = findRun(run.children, key)
        if (inner) return inner
      }
    }
  }
  return null
}

/** Opens a run in the chat's run sheet; null outside a chat, where a run cannot open. */
export const RunContext = createContext<((key: string) => void) | null>(null)
