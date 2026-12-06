// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/types.ts (MIT)
import type { ReactElement } from "react";
import type { ToolItem } from "../../items";

// A plain function and not an FC: the tool card calls it directly to see
// whether it returned null (a tool whose `detail` it cannot draw).
export type ToolVisualizerComponent = (props: { item: ToolItem }) => ReactElement | null;
