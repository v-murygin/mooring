import type * as React from 'react'

import type { AssistantBlock, ConversationItem } from '../model'
import { AssistantConversationContent } from './AssistantConversationContent'

/** The tool calls, thinking and unknown blocks of one assistant item, as one
 *  trace: a list of rows joined by a hairline through the icon column.
 *
 *  The line is drawn per row - the top half from the row above, the bottom
 *  half to the row below - so it runs on through an opened row's detail.
 *  `joinTop` and `joinBottom` carry it past the first and last row, into the
 *  trace of the item above or below when two items' traces meet (an agent
 *  turn is one item per message, and a message is often one tool call).
 *
 *  The icon column's centre is the row's padding plus half its tile, 1.125rem;
 *  the row's centre is half its minimum height, 1.125rem and 1.375rem under a
 *  coarse pointer. The tile is positioned, so it paints over the line. */
export function Trace({ blocks, renderItem, joinTop = false, joinBottom = false }: {
  blocks: AssistantBlock[]
  renderItem: (item: ConversationItem) => React.ReactNode
  joinTop?: boolean
  joinBottom?: boolean
}) {
  return (
    <ul className="flex min-w-0 flex-col">
      {blocks.map((block, index) => (
        <li key={block.type === 'tool' ? block.call.id : index} className="relative min-w-0">
          {(index > 0 || joinTop) && (
            <span
              aria-hidden="true"
              className="absolute left-[1.125rem] top-0 h-[1.125rem] w-px -translate-x-1/2 bg-border coarse:h-[1.375rem]"
            />
          )}
          {(index < blocks.length - 1 || joinBottom) && (
            <span
              aria-hidden="true"
              className="absolute bottom-0 left-[1.125rem] top-[1.125rem] w-px -translate-x-1/2 bg-border coarse:top-[1.375rem]"
            />
          )}
          <AssistantConversationContent content={block} renderItem={renderItem} />
        </li>
      ))}
    </ul>
  )
}
