// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/tools/ToolView.tsx (MIT)
import type { AssistantBlock } from '../model'
import { AssistantConversationContent } from './AssistantConversationContent'

/** The tool calls, thinking and unknown blocks of one assistant item, as a
 *  stack of compact activity rows (Happy's ToolView): no connector between
 *  them, each row 2px above and below, so two items whose rows meet read as one
 *  run at the same 4px rhythm. Padding, not margin: the chat's rows are
 *  measured as drawn, and a margin would escape the measurement. `foldKey`
 *  keys the folds of its blocks that are not tool calls. */
export function Trace({ blocks, foldKey }: { blocks: AssistantBlock[]; foldKey: string }) {
  return (
    <ul className="flex min-w-0 flex-col">
      {blocks.map((block, index) => (
        <li key={block.type === 'tool' ? block.call.id : index} className="min-w-0 py-0.5">
          <AssistantConversationContent content={block} foldId={`${foldKey}:${index}`} />
        </li>
      ))}
    </ul>
  )
}
