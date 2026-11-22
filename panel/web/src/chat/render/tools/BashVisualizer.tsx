// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/BashVisualizer.tsx (MIT)
import { TriangleAlert } from "lucide-react";
import { z } from "zod";
import { toneText } from "@/lib/tone";
import { cn } from "@/lib/utils";
import { CopyMessage } from "../CopyMessage";
import { Clamp } from "../RawJson";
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

// The output sits on the terminal fill in both themes, so its text is the
// bubble's foreground - the one light ink the tokens have in either theme. A
// status word never goes on the terminal: the light theme's status colours are
// dark and would not read there, so the error and interrupted words sit under
// the block, on the panel.
export const BashVisualizer: ToolVisualizerComponent = ({ input, output, toolUseResult }) => {
  const parsedInput = inputSchema.safeParse(input);
  if (!parsedInput.success) return null;

  const parsedResult = toolUseResultSchema.safeParse(toolUseResult);
  // result can be undefined (not yet received) - that's fine, show command only
  const stdout = parsedResult.success ? parsedResult.data.stdout : "";
  const stderr = parsedResult.success ? parsedResult.data.stderr ?? "" : "";

  return (
    <div className="flex min-w-0 flex-col gap-2">
      {/* Command line */}
      <CopyMessage text={parsedInput.data.command} what="command">
        <div className={cn(codeMonoClass, "flex items-start gap-2 text-meta")}>
          <span aria-hidden="true" className="shrink-0 select-none text-muted-foreground">
            $
          </span>
          <span className="min-w-0 whitespace-pre-wrap break-all">{parsedInput.data.command}</span>
        </div>
      </CopyMessage>

      {(stdout || stderr) && (
        <Clamp max="max-h-80" fade="from-terminal" className="rounded-md">
          <div className={cn(codeMonoClass, "rounded-md bg-terminal text-meta text-bubble-foreground")}>
            {stdout && (
              <div className="whitespace-pre-wrap break-words px-3 py-2">{stripAnsi(stdout)}</div>
            )}
            {stderr && (
              <div className="whitespace-pre-wrap break-words border-t border-bubble-foreground/15 px-3 py-2">
                <span className="select-none text-bubble-foreground/70">stderr: </span>
                {stripAnsi(stderr)}
              </div>
            )}
          </div>
        </Clamp>
      )}

      {/* interrupted indicator */}
      {parsedResult.success && parsedResult.data.interrupted && (
        <div className={cn("flex items-center gap-1.5 text-meta font-medium", toneText.warn)}>
          <TriangleAlert aria-hidden="true" strokeWidth={1.75} className="size-3.5 shrink-0" />
          Process interrupted
        </div>
      )}

      {/* No structured result: the plain result text (an error, a denial) */}
      {!parsedResult.success && output !== undefined && (
        <ToolResultStatusBanner output={output} showSuccess />
      )}

      {/* Loading state - result not yet available */}
      {!parsedResult.success && toolUseResult === undefined && output === undefined && (
        <div className="text-meta text-muted-foreground">Running...</div>
      )}
    </div>
  );
};
