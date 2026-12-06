// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/BashVisualizer.tsx (MIT)
import { cn } from "@/lib/utils";
import { CopyMessage } from "../CopyMessage";
import { Clamp } from "../RawJson";
import { codeMonoClass, stripAnsi } from "./constants";
import { ToolResultStatusBanner } from "./ToolResultStatusBanner";
import type { ToolVisualizerComponent } from "./types";

// The output sits on the terminal fill in both themes, so its text is the
// bubble's foreground - the one light ink the tokens have in either theme. A
// status word never goes on the terminal: the light theme's status colours are
// dark and would not read there, so an error sits under the command, on the panel.
export const BashVisualizer: ToolVisualizerComponent = ({ item }) => {
  const command = item.detail?.command;
  if (typeof command !== "string") return null;
  const output = item.output;

  return (
    <div className="flex min-w-0 flex-col gap-2">
      <CopyMessage text={command} what="command">
        <div className={cn(codeMonoClass, "flex items-start gap-2 text-meta")}>
          <span aria-hidden="true" className="shrink-0 select-none text-muted-foreground">
            $
          </span>
          <span className="min-w-0 whitespace-pre-wrap break-all">{command}</span>
        </div>
      </CopyMessage>

      {output && !output.is_error && output.text !== "" && (
        <Clamp max="max-h-80" fade="from-terminal" className="rounded-md">
          <div className={cn(codeMonoClass, "rounded-md bg-terminal text-meta text-bubble-foreground")}>
            <div className="whitespace-pre-wrap break-words px-3 py-2">{stripAnsi(output.text)}</div>
          </div>
        </Clamp>
      )}

      {output?.is_error && <ToolResultStatusBanner output={{ ...output, text: stripAnsi(output.text) }} />}

      {!output && item.status === "running" && <div className="text-meta text-muted-foreground">Running...</div>}
    </div>
  );
};
