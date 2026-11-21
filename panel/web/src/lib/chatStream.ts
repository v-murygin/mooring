import { fileKey, type ChatFrameEntry, type FileDescriptor } from '@/chat/model'

/** The fewest milliseconds between two re-attaches asked for while a gap lasts. */
const RESUME_EVERY_MS = 2000

/** One chat stream as the browser keeps it: every transcript line taken, in
 *  the order taken, with no line twice and none missing.
 *
 *  Each file (`main:<id>`, `subagent:<agentId>`) is a byte stream of its own,
 *  and an entry carries its true offsets in it. The first entry of a file is
 *  taken at any `start` - a replay begins mid-file - and after it only an
 *  entry starting exactly where the last one ended. One that starts earlier is
 *  a line already taken (a replay after a re-attach overlaps what came live)
 *  and is dropped. One that starts later means lines were lost on the way: it
 *  and the rest of its frame are dropped, and the stream asks to be attached
 *  again from `since()`, which names the end of every file taken so far, so
 *  the agent sends the missing lines first. Frames already on the wire keep
 *  arriving gapped until that replay does, so the ask repeats at most once
 *  per 2 s while the gap lasts.
 *
 *  `entries()` only grows and keeps each entry object, so a reader can key a
 *  rebuild on its length and H3's per-entry parse cache stays warm. */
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
