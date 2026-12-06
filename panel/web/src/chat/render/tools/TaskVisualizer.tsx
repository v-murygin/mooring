// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/TaskVisualizer.tsx (MIT)
import type { FC } from "react";
import { toneText } from "@/lib/tone";
import { cn } from "@/lib/utils";
import type { SubagentItem, ToolOutput } from "../../items";
import { Fold } from "../RawJson";

const TaskResultSection: FC<{ output: ToolOutput }> = ({ output }) => {
  if (output.text === "") return null;

  return (
    <Fold
      summary={
        <span className={cn("text-meta font-medium", output.is_error ? toneText.bad : "text-muted-foreground")}>
          {output.is_error ? "Error" : "Result"}
        </span>
      }
    >
      {() => (
        <pre className="max-h-64 overflow-y-auto whitespace-pre-wrap break-words font-sans text-meta">{output.text}</pre>
      )}
    </Fold>
  );
};

/** A subagent's card: its type and title, and its result once it ends. Its steps are not
 *  here: they open in the run sheet. */
export const TaskVisualizer: FC<{ item: SubagentItem }> = ({ item }) => {
  return (
    <div className="flex min-w-0 flex-col gap-2">
      {(item.agent_type || item.title) && (
        <div className="flex flex-wrap items-center gap-2 text-meta">
          {item.agent_type ? <span className="machine" translate="no">{item.agent_type}</span> : null}
          {item.title ? <span className="min-w-0 break-words text-muted-foreground">{item.title}</span> : null}
        </div>
      )}

      {item.output && <TaskResultSection output={item.output} />}

      {!item.output && item.status === "running" && <div className="text-meta text-muted-foreground">Running...</div>}
    </div>
  );
};
