// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/index.ts (MIT)
import { BashVisualizer } from "./BashVisualizer";
import { EditVisualizer } from "./EditVisualizer";
import { ReadVisualizer } from "./ReadVisualizer";
import { TaskVisualizer } from "./TaskVisualizer";
import { TodoWriteVisualizer } from "./TodoWriteVisualizer";
import type { ToolVisualizerComponent } from "./types";

const TOOL_VISUALIZERS: Record<string, ToolVisualizerComponent> = {
  Bash: BashVisualizer,
  Edit: EditVisualizer,
  Read: ReadVisualizer,
  Task: TaskVisualizer,
  Agent: TaskVisualizer,
  TodoWrite: TodoWriteVisualizer,
};

export const getToolVisualizer = (toolName: string): ToolVisualizerComponent | undefined => {
  return TOOL_VISUALIZERS[toolName];
};
