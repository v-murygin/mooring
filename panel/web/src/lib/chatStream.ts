import { fileKey, type ChatFrameEntry, type FileDescriptor } from '@/chat/model'

/** The fewest milliseconds between two re-attaches asked for while a gap lasts. */
const RESUME_EVERY_MS = 2000

/** One chat stream as the browser keeps it: every transcript line, in order, none twice
 *  and none missing.
 *
 *  Each file is a byte stream with true offsets. A file's first entry is taken at any
 *  `start`; after it only one starting exactly where the last ended. An earlier start is a
 *  duplicate and dropped; a later one is a gap: the rest of the frame is dropped and the
 *  stream asks to re-attach from `since()`, at most once per 2 s while the gap lasts.
 *  `entries()` only grows and keeps each entry object. */
export class ChatStream {
  private readonly resume: (since: Record<string, number>) => void
  private readonly now: () => number
  private readonly ends = new Map<string, number>()
  private readonly gapped = new Set<string>()
  private readonly taken: ChatFrameEntry[] = []
  private lastResume = -Infinity

  constructor(opts: { resume: (since: Record<string, number>) => void; now?: () => number }) {
    this.resume = opts.resume
    this.now = opts.now ?? Date.now
  }

  push(frame: { file: FileDescriptor; entries: Array<{ start: number; end: number; line: string }> }): void {
    const key = fileKey(frame.file)
    for (const { start, end, line } of frame.entries) {
      const lastEnd = this.ends.get(key)
      if (lastEnd !== undefined && start < lastEnd) continue
      if (lastEnd !== undefined && start > lastEnd) {
        this.gap(key)
        return
      }
      this.gapped.delete(key)
      this.ends.set(key, end)
      this.taken.push({ file: frame.file, start, end, line })
    }
  }

  since(): Record<string, number> {
    return Object.fromEntries(this.ends)
  }

  entries(): ChatFrameEntry[] {
    return this.taken
  }

  private gap(key: string): void {
    const t = this.now()
    // One ask covers every file, since `since()` names them all: while any gap
    // is open, the next ask waits out the interval.
    const waiting = this.gapped.size > 0 && t - this.lastResume < RESUME_EVERY_MS
    this.gapped.add(key)
    if (waiting) return
    this.lastResume = t
    this.resume(this.since())
  }
}
