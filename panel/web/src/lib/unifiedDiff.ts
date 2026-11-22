/** One line of a hunk: `old` and `new` are its numbers on each side, null on
 *  the side it is not on (and on both for a `meta` line such as "No newline at
 *  end of file"). `text` is the line without its one-character prefix. */
export type DiffLine = {
  kind: 'ctx' | 'add' | 'del' | 'meta'
  text: string
  old: number | null
  new: number | null
}

export type Hunk = { header: string; lines: DiffLine[] }

const HEADER = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/

/** The hunks of a unified diff (`git diff` of one file, spec P6). The file's
 *  header (`diff --git`, `index`, `---`, `+++`, mode lines) is dropped; a
 *  hunk ends when its header's line counts are used up, so whatever follows
 *  it outside a hunk is dropped too. A diff cut short keeps the lines it has. */
export function parse(text: string): Hunk[] {
  const hunks: Hunk[] = []
  let hunk: Hunk | null = null
  let oldNo = 0
  let newNo = 0
  let oldLeft = 0
  let newLeft = 0

  for (const line of text.split('\n')) {
    const head = HEADER.exec(line)
    if (head) {
      hunk = { header: line, lines: [] }
      hunks.push(hunk)
      oldNo = Number(head[1])
      newNo = Number(head[3])
      oldLeft = head[2] === undefined ? 1 : Number(head[2])
      newLeft = head[4] === undefined ? 1 : Number(head[4])
      continue
    }
    if (!hunk) continue
    // The marker belongs to the line before it, even the hunk's last one.
    if (line.startsWith('\\')) {
      hunk.lines.push({ kind: 'meta', text: line.slice(1).trim(), old: null, new: null })
      continue
    }
    if (oldLeft <= 0 && newLeft <= 0) {
      hunk = null
      continue
    }
    const sign = line[0]
    const body = line.slice(1)
    if (sign === '+') {
      hunk.lines.push({ kind: 'add', text: body, old: null, new: newNo++ })
      newLeft--
    } else if (sign === '-') {
      hunk.lines.push({ kind: 'del', text: body, old: oldNo++, new: null })
      oldLeft--
    } else {
      // ' ' - or an empty line, as an editor that trims trailing space leaves one.
      hunk.lines.push({ kind: 'ctx', text: body, old: oldNo++, new: newNo++ })
      oldLeft--
      newLeft--
    }
  }
  return hunks
}
