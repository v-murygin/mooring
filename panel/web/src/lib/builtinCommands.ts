/** Claude Code's own slash commands offered in the composer's `/` list (spec
 *  P4), before the agent's answer arrives and for an agent below 0.4.0.
 *
 *  A vetted list, not every built-in: left out are the ones that change
 *  settings without asking or break the platform's hold on this session -
 *  `/model` and `/effort` (typed, they save the owner's default model:
 *  spike F0, so the platform never types them; the model chip restarts the
 *  session instead), `/login` and `/logout` (the accounts are cswap's),
 *  `/resume` (it swaps the conversation the platform tracks), `/exit` (Stop
 *  does that), `/vim` (it changes how typed keys land), `/theme`,
 *  `/statusline`, `/terminal-setup`, `/ide` and `/install-github-app`.
 *
 *  `interactive` marks a command that opens a menu in the terminal, which
 *  this box cannot answer. */
export type BuiltinCommand = { name: string; description: string; interactive: boolean }

export const BUILTIN_COMMANDS: BuiltinCommand[] = [
  { name: 'add-dir', description: 'Add a working folder to this session', interactive: false },
  { name: 'agents', description: 'Manage subagents', interactive: true },
  { name: 'clear', description: 'Clear the conversation and start fresh', interactive: false },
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
  { name: 'review', description: 'Review a pull request', interactive: false },
  { name: 'rewind', description: 'Go back to an earlier point', interactive: true },
  { name: 'security-review', description: 'Review the pending changes for security issues', interactive: false },
  { name: 'status', description: 'Show the version, account and model', interactive: true },
  { name: 'todos', description: 'List the current todo items', interactive: false },
  { name: 'usage', description: 'Show the plan usage limits', interactive: true },
]

/** The muted line of a command that opens a menu (spec P4). */
export const INTERACTIVE_LINE = 'opens a menu - answer it in the Terminal tab'
