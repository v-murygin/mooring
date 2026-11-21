// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/types.ts (MIT)
import type { ReactElement } from "react";

export type ToolVisualizerProps = {
  toolUseId: string;
  input: unknown;
  // The paired `tool_result` block, undefined while the call runs.
  output: unknown;
  // The result entry's `toolUseResult`, undefined while the call runs.
  toolUseResult: unknown;
};

// A plain function and not an FC: the tool card calls it directly to see
// whether it returned null (an input it cannot read).
export type ToolVisualizerComponent = (props: ToolVisualizerProps) => ReactElement | null;
