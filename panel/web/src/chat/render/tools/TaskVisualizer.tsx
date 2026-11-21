// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/TaskVisualizer.tsx (MIT)
import type { FC } from "react";
import { z } from "zod";
import { toneText } from "@/lib/tone";
import { cn } from "@/lib/utils";
import { formatDuration } from "../../model";
import { Fold } from "../RawJson";
import { extractOutputInfo } from "./outputInfo";
import type { ToolVisualizerComponent } from "./types";

const inputSchema = z.looseObject({
  prompt: z.string(),
  description: z.string().optional(),
  subagent_type: z.string().optional(),
});

const toolUseResultSchema = z.looseObject({
  totalDurationMs: z.number().optional(),
  totalTokens: z.number().optional(),
  totalToolUseCount: z.number().optional(),
});

type TaskResultSectionProps = {
  output: unknown;
};

const TaskResultSection: FC<TaskResultSectionProps> = ({ output }) => {
  const { text, isError } = extractOutputInfo(output);
  if (text === null) return null;

  return (
    <Fold
      summary={
        <span className={cn("text-meta font-medium", isError ? toneText.bad : "text-muted-foreground")}>
          {isError ? "Error" : "Result"}
        </span>
      }
    >
      {() => (
        <pre className="max-h-64 overflow-y-auto whitespace-pre-wrap break-words font-sans text-meta">{text}</pre>
      )}
    </Fold>
  );
};

export const TaskVisualizer: ToolVisualizerComponent = ({ input, output, toolUseResult }) => {
  const parsedInput = inputSchema.safeParse(input);
  if (!parsedInput.success) return null;

  const parsedResult = toolUseResultSchema.safeParse(toolUseResult);
  const hasSubagentType =
    parsedInput.data.subagent_type !== undefined && parsedInput.data.subagent_type !== "";
  const hasDescription =
    parsedInput.data.description !== undefined && parsedInput.data.description !== "";

  return (
    <div className="flex min-w-0 flex-col gap-2">
      {/* Header with metadata */}
      {(hasSubagentType || hasDescription) && (
        <div className="flex flex-wrap items-center gap-2 text-meta">
          {hasSubagentType ? <span className="machine" translate="no">{parsedInput.data.subagent_type}</span> : null}
          {hasDescription ? (
            <span className="min-w-0 break-words text-muted-foreground">{parsedInput.data.description}</span>
          ) : null}
        </div>
      )}

      {/* Prompt content */}
      <pre className="max-h-64 overflow-y-auto whitespace-pre-wrap break-words rounded-md bg-well p-3 font-sans text-meta">{parsedInput.data.prompt}</pre>

      {/* Stats footer */}
      {parsedResult.success && parsedResult.data.totalDurationMs !== undefined && (
        <div className="num flex flex-wrap items-center gap-3 text-meta text-muted-foreground">
          <span>{formatDuration(parsedResult.data.totalDurationMs)}</span>
          {parsedResult.data.totalTokens !== undefined && (
            <span>{parsedResult.data.totalTokens} tokens</span>
          )}
          {parsedResult.data.totalToolUseCount !== undefined && (
            <span>{parsedResult.data.totalToolUseCount} tool uses</span>
          )}
        </div>
      )}

      {/* Result output */}
      <TaskResultSection output={output} />

      {/* Loading state */}
      {output === undefined && <div className="text-meta text-muted-foreground">Running...</div>}
    </div>
  );
};
