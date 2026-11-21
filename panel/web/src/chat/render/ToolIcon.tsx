import {
  Bot, FilePen, FileText, Globe, ListChecks, MessageCircleQuestion, Plug, Search, SquareTerminal, Wrench,
  type LucideIcon,
} from 'lucide-react'

/** A tool's icon in the trace (DESIGN.md, icons). A tool this map has never
 *  heard of gets the wrench, and every MCP tool the plug. */
const ICONS: Record<string, LucideIcon> = {
  Bash: SquareTerminal,
  Read: FileText,
  Edit: FilePen,
  Write: FilePen,
  MultiEdit: FilePen,
  Grep: Search,
  Glob: Search,
  Task: Bot,
  Agent: Bot,
  TodoWrite: ListChecks,
  WebFetch: Globe,
  WebSearch: Globe,
  AskUserQuestion: MessageCircleQuestion,
}

const MCP = /^mcp__(.+?)__(.+)$/

export function toolIcon(name: string): LucideIcon {
  if (MCP.test(name)) return Plug
  return ICONS[name] ?? Wrench
}

/** The name the trace prints: `mcp__<server>__<tool>` reads as
 *  `<server>/<tool>`, every other name as it is. The full name goes in the
 *  row's `title`. */
export function toolLabel(name: string): string {
  const mcp = MCP.exec(name)
  return mcp ? `${mcp[1]}/${mcp[2]}` : name
}
