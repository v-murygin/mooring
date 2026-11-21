// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/AssistantConversationContent.tsx (MIT)
import { Wrench } from "lucide-react";
import { type FC, type ReactNode, useState } from "react";
import { Toggle } from "@/components/Toggle";
import { toneRail, toneText } from "@/lib/tone";
import { cn } from "@/lib/utils";
import type { AssistantBlock, ConversationItem, ToolCall } from "../model";
import { Markdown, CodeBlock } from "./Markdown";
import { Fold, JsonBlock, RawJson } from "./RawJson";
import { Thinking } from "./Thinking";
import { ToolInputOneLine } from "./ToolInputOneLine";
import { getToolVisualizer } from "./tools";
import { codeMonoClass } from "./tools/constants";

type ToolUseViewMode = "visual" | "raw";

type RenderItem = (item: ConversationItem) => ReactNode;

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

// `ToolCall.result` is `{ output, toolUseResult }` (model.ts).
const resultOf = (call: ToolCall): { output: unknown; toolUseResult: unknown } | undefined =>
  isRecord(call.result) ? { output: call.result.output, toolUseResult: call.result.toolUseResult } : undefined;

// The size the agent's tailer recorded when it cut the result.
const truncatedSize = (call: ToolCall): string => {
  const result = resultOf(call);
  const length = [result?.output, result?.toolUseResult]
    .map((part) => (isRecord(part) && typeof part.length === "number" ? part.length : undefined))
    .find((n) => n !== undefined);
  return length === undefined ? "truncated" : `truncated (${length} characters)`;
};

const ToolUseContent: FC<{ call: ToolCall; renderItem: RenderItem }> = ({ call, renderItem }) => {
  const Visualizer = getToolVisualizer(call.name);
  const [viewMode, setViewMode] = useState<ToolUseViewMode>(Visualizer ? "visual" : "raw");

  const result = resultOf(call);
  const input = isRecord(call.input) ? call.input : {};

  // The visualizers hold no hooks, so each is called as a function: a null means
  // it could not read this input, and the card falls back to raw.
  const visualizerElement =
    Visualizer && viewMode === "visual"
      ? Visualizer({
          toolUseId: call.id,
          input: call.input,
          output: result?.output,
          toolUseResult: result?.toolUseResult,
        })
      : null;

  const effectiveMode =
    viewMode === "visual" && Visualizer && visualizerElement === null ? "raw" : viewMode;

  const tone = call.status === "running" ? "running" : call.status === "error" ? "bad" : undefined;

  return (
    <Fold
      className={cn("rounded-lg border border-border bg-surface px-3 py-2", tone && toneRail[tone])}
      summary={
        <span className="flex min-w-0 flex-1 items-center gap-2 text-meta">
          <Wrench aria-hidden="true" className="size-3.5 shrink-0 text-muted-foreground" />
          <span className="machine shrink-0 font-medium">{call.name}</span>
          <span className={cn(codeMonoClass, "min-w-0 flex-1 truncate text-muted-foreground")}>
            {call.summary !== "" ? call.summary : <ToolInputOneLine input={input} />}
          </span>
          {call.status === "running" && <span className={cn("shrink-0", toneText.running)}>running</span>}
          {call.status === "error" && <span className={cn("shrink-0", toneText.bad)}>error</span>}
          {call.truncated && <span className={cn("shrink-0", toneText.warn)}>{truncatedSize(call)}</span>}
        </span>
      }
    >
      {() => (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="machine min-w-0 break-all text-eyebrow text-muted-foreground">{call.id}</span>
            {Visualizer && (
              <span className="ml-auto">
                <Toggle
                  size="sm"
                  pressed={effectiveMode === "raw"}
                  onToggle={() => setViewMode(effectiveMode === "raw" ? "visual" : "raw")}
                >
                  Raw
                </Toggle>
              </span>
            )}
          </div>

          {effectiveMode === "visual" && visualizerElement}

          {effectiveMode === "raw" && (
            <>
              <div className="space-y-1">
                <div className="text-eyebrow font-medium text-muted-foreground">Input</div>
                <CodeBlock code={JSON.stringify(call.input, null, 2) ?? ""} language="json" />
              </div>
              {result && isRecord(result.output) && (
                <div className="space-y-1">
                  <div className="text-eyebrow font-medium text-muted-foreground">Result</div>
                  <JsonBlock value={result.output.content ?? null} />
                </div>
              )}
            </>
          )}

          {call.children.length > 0 && (
            <div className="space-y-3 border-l-2 border-border pl-3">
              <div className="text-eyebrow font-medium uppercase tracking-wide text-muted-foreground">
                Subagent
              </div>
              {call.children.map((child) => (
                <div key={child.key}>{renderItem(child)}</div>
              ))}
            </div>
          )}
        </div>
      )}
    </Fold>
  );
};

export const AssistantConversationContent: FC<{
  content: AssistantBlock;
  renderItem: RenderItem;
}> = ({ content, renderItem }) => {
  if (content.type === "text") {
    return <Markdown text={content.text} />;
  }

  if (content.type === "thinking") {
    if (content.text === "") {
      return null;
    }
    return <Thinking text={content.text} />;
  }

  if (content.type === "tool") {
    return <ToolUseContent call={content.call} renderItem={renderItem} />;
  }

  const type = isRecord(content.raw) && typeof content.raw.type === "string" ? content.raw.type : "block";
  return <RawJson title={type} note="unknown block" value={content.raw} />;
};
