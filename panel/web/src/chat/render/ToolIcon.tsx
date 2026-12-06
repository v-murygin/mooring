import {
  FilePen, FileText, Globe, Plug, Search, SquareTerminal, Wrench,
  type LucideIcon,
} from 'lucide-react'

import type { ToolItem, ToolKind } from '../items'

/** A tool's icon in the trace by its `tool_kind` (DESIGN.md, icons): any other tool gets
 *  the wrench. */
const ICONS: Record<ToolKind, LucideIcon> = {
  command: SquareTerminal,
  read: FileText,
  edit: FilePen,
  search: Search,
  fetch: Globe,
  mcp: Plug,
  other: Wrench,
}

export function toolIcon(kind: ToolKind): LucideIcon {
  return ICONS[kind] ?? Wrench
}

/** The name the trace prints: an MCP tool as `<server>/<tool>`, every other tool by its
 *  own name. The full name goes in the row's `title`. */
export function toolLabel(item: ToolItem): string {
  const server = item.detail?.server
  const tool = item.detail?.tool
  return item.tool_kind === 'mcp' && server && tool ? `${server}/${tool}` : item.name
}
