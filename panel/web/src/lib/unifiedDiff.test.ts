import { describe, expect, it } from 'vitest'

import { parse } from './unifiedDiff'

const TRACKED = [
  'diff --git a/src/app.ts b/src/app.ts',
  'index 1a2b3c4..5d6e7f8 100644',
  '--- a/src/app.ts',
  '+++ b/src/app.ts',
  "@@ -12,4 +12,5 @@ import { cn } from '@/lib/utils'",
  ' const A = 1',
  '-const B = 2',
  '+const B = 3',
  '+const C = 4',
  ' const D = 5',
  '@@ -40,2 +41,2 @@',
  ' end',
  '-old',
  '\\ No newline at end of file',
  '+new',
  '\\ No newline at end of file',
  '',
].join('\n')

describe('unifiedDiff.parse', () => {
  it('splits hunks and drops the file header', () => {
    const hunks = parse(TRACKED)
    expect(hunks.map((h) => h.header)).toEqual([
      "@@ -12,4 +12,5 @@ import { cn } from '@/lib/utils'",
      '@@ -40,2 +41,2 @@',
    ])
    expect(hunks[0].lines.map((l) => l.kind)).toEqual(['ctx', 'del', 'add', 'add', 'ctx'])
    expect(hunks[0].lines.map((l) => l.text)).toEqual(
      ['const A = 1', 'const B = 2', 'const B = 3', 'const C = 4', 'const D = 5'])
  })

  it('numbers the lines on both sides', () => {
    const [first] = parse(TRACKED)
    expect(first.lines.map((l) => [l.old, l.new])).toEqual([
      [12, 12], [13, null], [null, 13], [null, 14], [14, 15],
    ])
  })

  it('keeps the no-newline marker as a meta line without numbers', () => {
    const second = parse(TRACKED)[1]
    expect(second.lines).toEqual([
      { kind: 'ctx', text: 'end', old: 40, new: 41 },
      { kind: 'del', text: 'old', old: 41, new: null },
      { kind: 'meta', text: 'No newline at end of file', old: null, new: null },
      { kind: 'add', text: 'new', old: null, new: 42 },
      { kind: 'meta', text: 'No newline at end of file', old: null, new: null },
    ])
  })

  it('reads an untracked file against /dev/null and a one-line count', () => {
    const hunks = parse([
      'diff --git a/notes.md b/notes.md', 'new file mode 100644', '--- /dev/null', '+++ b/notes.md',
      '@@ -0,0 +1 @@', '+hello', '',
    ].join('\n'))
    expect(hunks).toHaveLength(1)
    expect(hunks[0].lines).toEqual([{ kind: 'add', text: 'hello', old: null, new: 1 }])
  })

  it('takes an empty line inside a hunk as an empty context line', () => {
    const hunks = parse(['@@ -1,3 +1,3 @@', ' a', '', '-b', '+c'].join('\n'))
    expect(hunks[0].lines.map((l) => [l.kind, l.text, l.old, l.new])).toEqual([
      ['ctx', 'a', 1, 1], ['ctx', '', 2, 2], ['del', 'b', 3, null], ['add', 'c', null, 3],
    ])
  })

  it('answers no hunks for a binary file or an empty text', () => {
    expect(parse('Binary files a/icon.png and b/icon.png differ\n')).toEqual([])
    expect(parse('')).toEqual([])
  })

  it('keeps what a cut diff holds', () => {
    const hunks = parse(['@@ -1,10 +1,10 @@', ' a', '-b', '+c', ' d'].join('\n'))
    expect(hunks[0].lines).toHaveLength(4)
  })
})
