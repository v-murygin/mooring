// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/BashVisualizer.tsx (MIT)
import { z } from "zod";
import { toneText } from "@/lib/tone";
import { cn } from "@/lib/utils";
import { codeMonoClass, stripAnsi } from "./constants";
import { ToolResultStatusBanner } from "./ToolResultStatusBanner";
import type { ToolVisualizerComponent } from "./types";

const inputSchema = z.looseObject({
  command: z.string(),
  description: z.string().optional(),
});

const toolUseResultSchema = z.looseObject({
  stdout: z.string(),
  stderr: z.string().optional(),
  interrupted: z.boolean().optional(),
});

export const BashVisualizer: ToolVisualizerComponent = ({ input, output, toolUseResult }) => {
  const parsedInput = inputSchema.safeParse(input);
  if (!parsedInput.success) return null;

  const parsedResult = toolUseResultSchema.safeParse(toolUseResult);
  // result can be undefined (not yet received) - that's fine, show command only

  return (
    <div
      className={cn(
        codeMonoClass,
        "overflow-hidden rounded-md border border-border bg-well text-meta",
      )}
    >
      {/* Command line */}
      <div className="flex items-start gap-2 border-b border-border px-2 py-1">
        <span aria-hidden="true" className="flex-shrink-0 select-none text-muted-foreground">
          $
        </span>
        <span className="whitespace-pre-wrap break-all">{parsedInput.data.command}</span>
      </div>

      {/* stdout */}
      {parsedResult.success && parsedResult.data.stdout && (
        <div className="max-h-96 overflow-y-auto whitespace-pre-wrap break-words px-2 py-1">
          {stripAnsi(parsedResult.data.stdout)}
        </div>
      )}

      {/* stderr */}
      {parsedResult.success && parsedResult.data.stderr && (
        <div className="max-h-48 overflow-y-auto whitespace-pre-wrap break-words border-t border-border px-2 py-1">
          <span className="sr-only">stderr: </span>
          {stripAnsi(parsedResult.data.stderr)}
        </div>
      )}

      {/* interrupted indicator */}
      {parsedResult.success && parsedResult.data.interrupted && (
        <div className={cn("border-t border-border px-2 py-1", toneText.warn)}>
          Process interrupted
        </div>
      )}

      {/* No structured result: the plain result text (an error, a denial) */}
      {!parsedResult.success && output !== undefined && (
        <div className="border-t border-border px-2 py-1">
          <ToolResultStatusBanner output={output} showSuccess />
        </div>
      )}

      {/* Loading state - result not yet available */}
      {!parsedResult.success && toolUseResult === undefined && output === undefined && (
        <div className="px-2 py-1 text-muted-foreground">Running...</div>
      )}
    </div>
  );
};
