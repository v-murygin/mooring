/** Claude Code's own slash commands offered in the composer's `/` list, before the agent's
 *  answer arrives and for an agent below 0.4.0. Left out: what changes settings unasked or
 *  breaks the platform's hold on the session (`/model` and `/effort` save the Mac's default,
 *  `/login`, `/logout`, `/resume`, `/exit`, `/vim`, `/theme`, `/statusline`,
 *  `/terminal-setup`, `/ide`, `/install-github-app`). `interactive` opens a terminal menu. */
export type BuiltinCommand = { name: string; description: string; interactive: boolean }

export const BUILTIN_COMMANDS: BuiltinCommand[] = [
  { name: 'add-dir', description: 'Add a working folder to this session', interactive: false },
  { name: 'agents', description: 'Manage subagents', interactive: true },
  { name: 'clear', description: 'Clear the conversation and start fresh', interactive: false },
  { name: 'code-review', description: 'Review the current diff or a PR for bugs', interactive: false },
  { name: 'compact', description: 'Summarize the conversation to free context', interactive: false },
  { name: 'config', description: 'Open the settings', interactive: true },
  { name: 'context', description: 'Show what fills the context window', interactive: false },
  { name: 'cost', description: 'Show what this session has used', interactive: false },
  { name: 'doctor', description: 'Check the Claude Code install', interactive: true },
  { name: 'export', description: 'Export the conversation', interactive: true },
  { name: 'help', description: 'List the commands', interactive: true },
  { name: 'hooks', description: 'Manage hooks', interactive: true },
  { name: 'init', description: 'Write a CLAUDE.md for this folder', interactive: false },
  { name: 'mcp', description: 'Manage MCP servers', interactive: true },
  { name: 'memory', description: 'Edit the memory files', interactive: true },
  { name: 'permissions', description: 'Manage tool permissions', interactive: true },
  { name: 'plugin', description: 'Manage plugins', interactive: true },
  { name: 'pr-comments', description: 'Read the comments on a pull request', interactive: false },
  { name: 'review', description: 'Same as /code-review', interactive: false },
  { name: 'rewind', description: 'Go back to an earlier point', interactive: true },
  { name: 'security-review', description: 'Review the pending changes for security issues', interactive: false },
  { name: 'status', description: 'Show the version, account and model', interactive: true },
  { name: 'todos', description: 'List the current todo items', interactive: false },
  { name: 'usage', description: 'Show the plan usage limits', interactive: true },
]

/** The muted line of a command that opens a menu. */
export const INTERACTIVE_LINE = 'opens a menu - answer it in the Terminal tab'
