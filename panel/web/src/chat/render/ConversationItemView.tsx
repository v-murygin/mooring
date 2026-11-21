import { PanelCard } from '@/components/Surface'

import type { ConversationItem } from '../model'
import { AssistantConversationContent } from './AssistantConversationContent'
import { Divider } from './Divider'
import { Fold, RawJson } from './RawJson'
import { SummaryConversationContent } from './SummaryConversationContent'
import { stripAnsi } from './tools/constants'

const entryType = (raw: unknown): string =>
  typeof raw === 'object' && raw !== null && 'type' in raw && typeof raw.type === 'string'
    ? raw.type
    : 'line'

const renderItem = (item: ConversationItem) => <ConversationItemView item={item} />

/** One chat row. The owner's prompt is a card; the agent's reply is prose on
 *  the page with its tool calls as folded one-line cards; everything that is
 *  not conversation - thinking, attachments, raw entries - is folded shut. */
export function ConversationItemView({ item }: { item: ConversationItem }) {
  switch (item.kind) {
    case 'user':
      return (
        <div className="flex justify-end">
          <PanelCard className="min-w-0 max-w-[85%] whitespace-pre-wrap break-words text-body">
            <span className="sr-only">You: </span>
            {stripAnsi(item.text)}
          </PanelCard>
        </div>
      )
    case 'assistant':
      return (
        <div className="min-w-0 space-y-2">
          {item.blocks.map((block, index) => (
            <AssistantConversationContent key={index} content={block} renderItem={renderItem} />
          ))}
        </div>
      )
    case 'divider':
      return <Divider label={item.label} />
    case 'summary':
      return <SummaryConversationContent text={item.text} />
    case 'attachment':
      return <RawJson title={item.label} note="attachment" value={item.raw} />
    case 'subagent':
      return (
        <Fold
          className="rounded-lg border border-border bg-surface px-3 py-2"
          summary={
            <span className="min-w-0 truncate text-meta">
              Subagent{item.agentType ? <span className="machine"> {item.agentType}</span> : null}
              <span className="text-muted-foreground"> - {item.children.length} items</span>
            </span>
          }
        >
          {() => (
            <div className="space-y-3">
              {item.children.map((child) => (
                <div key={child.key}>{renderItem(child)}</div>
              ))}
            </div>
          )}
        </Fold>
      )
    case 'raw':
      return <RawJson title={entryType(item.raw)} note={item.reason} value={item.raw} />
  }
}
