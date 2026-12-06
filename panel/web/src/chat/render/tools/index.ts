// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/index.ts (MIT)
import type { ToolKind } from "../../items";
import { BashVisualizer } from "./BashVisualizer";
import { EditVisualizer } from "./EditVisualizer";
import { ReadVisualizer } from "./ReadVisualizer";
import type { ToolVisualizerComponent } from "./types";

// A tool's card by its `tool_kind`; the other kinds show their input and output.
const TOOL_VISUALIZERS: Partial<Record<ToolKind, ToolVisualizerComponent>> = {
  command: BashVisualizer,
  edit: EditVisualizer,
  read: ReadVisualizer,
};

export const getToolVisualizer = (kind: ToolKind): ToolVisualizerComponent | undefined => {
  return TOOL_VISUALIZERS[kind];
};
