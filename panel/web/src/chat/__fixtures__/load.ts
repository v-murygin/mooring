// Test support: a JSONL fixture as the chat stream would deliver it.
import type { ChatFrameEntry, FileDescriptor } from '../model'

/** One entry per line with its true byte offsets (`end` includes the newline).
 *  An unterminated last line is kept, as the tailer would deliver it once its
 *  newline arrived. */
export function entriesFromJsonl(text: string, file: FileDescriptor): ChatFrameEntry[] {
  const encoder = new TextEncoder()
  const entries: ChatFrameEntry[] = []
  let offset = 0
  const lines = text.split('\n')
  lines.forEach((line, i) => {
    const last = i === lines.length - 1
    if (last && line === '') return
    const end = offset + encoder.encode(line).length + (last ? 0 : 1)
    entries.push({ file, start: offset, end, line })
    offset = end
  })
  return entries
}
