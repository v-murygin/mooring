// Hand-written chat item updates for the web tests: one turn with an item of every kind, a
// subagent run with its own steps, a cut output and a tool that waits for an approval. No
// agent's own format appears here.
import type { ItemUpdate } from '../items'

export const TURN = 'u-1'

/** A prompt, thinking, a reply, and one tool of each kind the panel draws its own way. */
export const TURN_UPDATES: ItemUpdate[] = [
  { op: 'started', id: 'u-1', kind: 'user', text: 'run the tests', fork_at: 'u-1', started_at: '2026-12-01T10:00:00Z' },
  { op: 'started', id: 'm-1/0', kind: 'thinking', turn: TURN, text: 'The suite is in panel/web.' },
  { op: 'started', id: 'm-1/1', kind: 'message', turn: TURN, text: 'Running **the suite** now.' },
  {
    op: 'started', id: 'toolu_bash', kind: 'tool', turn: TURN, name: 'Bash', tool_kind: 'command', title: 'npm test',
    input: { command: 'npm test' }, detail: { command: 'npm test' }, status: 'running',
    started_at: '2026-12-01T10:00:01Z',
  },
  {
    op: 'completed', id: 'toolu_bash', status: 'done', ended_at: '2026-12-01T10:00:03Z',
    output: { text: 'all green', truncated: false, is_error: false },
  },
  {
    op: 'started', id: 'toolu_edit', kind: 'tool', turn: TURN, name: 'Edit', tool_kind: 'edit', title: 'src/app.ts',
    input: { file_path: 'src/app.ts', old_string: 'const a = 1', new_string: 'const a = 2' },
    detail: { path: 'src/app.ts', changes: [{ old: 'const a = 1', new: 'const a = 2' }] }, status: 'done',
    output: { text: 'updated', truncated: false, is_error: false },
  },
  {
    op: 'started', id: 'toolu_read', kind: 'tool', turn: TURN, name: 'Read', tool_kind: 'read', title: 'src/app.ts',
    input: { file_path: 'src/app.ts' }, detail: { path: 'src/app.ts' }, status: 'done',
    output: { text: '     1\tconst a = 2\n     2\texport { a }', truncated: false, is_error: false },
  },
  {
    op: 'started', id: 'toolu_grep', kind: 'tool', turn: TURN, name: 'Grep', tool_kind: 'search', title: 'TODO',
    input: { pattern: 'TODO' }, detail: { pattern: 'TODO', path: null }, status: 'done',
    output: { text: 'src/app.ts:3', truncated: false, is_error: false },
  },
  {
    op: 'started', id: 'toolu_mcp', kind: 'tool', turn: TURN, name: 'mcp__github__create_issue', tool_kind: 'mcp',
    title: 'Open an issue', input: { title: 'Flaky test' }, detail: { server: 'github', tool: 'create_issue' },
    status: 'done', output: { text: 'issue 7', truncated: false, is_error: false },
  },
  {
    op: 'started', id: 'toolu_plan', kind: 'plan', turn: TURN, text: '1. Fix the test\n2. Ship it', status: 'done',
  },
  {
    op: 'started', id: 'toolu_todo', kind: 'todo', turn: TURN,
    todos: [
      { text: 'Fix the test', status: 'completed', active: null },
      { text: 'Ship it', status: 'in_progress', active: 'Shipping it' },
    ],
  },
  { op: 'started', id: 'n-1', kind: 'notice', notice_kind: 'divider', text: 'Conversation compacted' },
  { op: 'started', id: 'n-2', kind: 'notice', notice_kind: 'summary', text: 'The owner asked for green tests.' },
  { op: 'started', id: 'n-3', kind: 'notice', notice_kind: 'error', text: 'API error, retry 1 of 3' },
  { op: 'started', id: 'n-4', kind: 'notice', notice_kind: 'attachment', text: 'file src/app.ts' },
]

/** A subagent run: its call, then `steps` read steps inside it, the last still running and
 *  the second an error. */
export function subagentRun(steps: number, id = 'toolu_task'): ItemUpdate[] {
  const updates: ItemUpdate[] = [
    {
      op: 'started', id, kind: 'subagent', turn: TURN, agent_type: 'Explore', title: 'Explore the repo',
      status: 'running',
    },
  ]
  for (let n = 1; n <= steps; n++) {
    updates.push({
      op: 'started', id: `${id}-r${n}`, kind: 'tool', parent: id, name: 'Read', tool_kind: 'read',
      title: `/repo/file${n}.ts`, input: { file_path: `/repo/file${n}.ts` }, detail: { path: `/repo/file${n}.ts` },
      status: n === steps ? 'running' : n === 2 ? 'error' : 'done',
    })
  }
  return updates
}

/** A command whose output the agent cut at the limit. */
export const CUT_OUTPUT: ItemUpdate = {
  op: 'started', id: 'toolu_cat', kind: 'tool', name: 'Bash', tool_kind: 'command', title: 'cat big.log',
  input: { command: 'cat big.log' }, detail: { command: 'cat big.log' }, status: 'done',
  output: { text: 'x'.repeat(100), truncated: true, is_error: false },
}

/** A command that waits for the owner's approval. */
export const REQUESTED: ItemUpdate = {
  op: 'started', id: 'toolu_rm', kind: 'tool', name: 'Bash', tool_kind: 'command', title: 'rm -rf build',
  input: { command: 'rm -rf build' }, detail: { command: 'rm -rf build' }, status: 'running', request_id: 'req-1',
}
