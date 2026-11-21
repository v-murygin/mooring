// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/AssistantConversationContent.tsx (MIT)
// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/tools/ToolView.tsx (MIT)
import { CircleAlert } from "lucide-react";
import { type FC, type ReactNode, useState } from "react";
import { Toggle } from "@/components/Toggle";
import { toneText } from "@/lib/tone";
import { cn } from "@/lib/utils";
import type { AssistantBlock, ConversationItem, ToolCall } from "../model";
import { Markdown, CodeBlock } from "./Markdown";
import { Fold, JsonBlock, RawJson } from "./RawJson";
import { Thinking } from "./Thinking";
import { toolIcon, toolLabel } from "./ToolIcon";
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

/** "N steps": how much a subagent did, beside its row. */
export const Steps: FC<{ count: number }> = ({ count }) => (
  <span className="num shrink-0 text-caption text-muted-foreground">
    {count} {count === 1 ? "step" : "steps"}
  </span>
);

// The row's right side (Happy's compact row). Running is a 12px turning ring in
// the running colour (a still dot when motion is reduced) and the word for a
// screen reader; Happy also prints the seconds since the call began, but a
// ToolCall carries no time of its own, so none is shown. An error is the alert
// icon and the word; a cut result says so with its size; done says nothing.
const ToolStatus: FC<{ call: ToolCall }> = ({ call }) => (
  <>
    {call.status === "running" && (
      <span className={cn("flex shrink-0 items-center", toneText.running)}>
        <span aria-hidden="true" className="size-3 animate-spin rounded-full border-2 border-current border-t-transparent motion-reduce:hidden" />
        <span aria-hidden="true" className="hidden size-2 rounded-full bg-current motion-reduce:block" />
        <span className="sr-only">running</span>
      </span>
    )}
    {call.status === "error" && (
      <span className={cn("flex shrink-0 items-center gap-1 text-meta font-medium", toneText.bad)}>
        <CircleAlert aria-hidden="true" strokeWidth={1.75} className="size-4" />
        error
      </span>
    )}
    {call.truncated && <span className={cn("shrink-0 text-meta", toneText.warn)}>{truncatedSize(call)}</span>}
  </>
);

const ToolUseContent: FC<{ call: ToolCall; renderItem: RenderItem }> = ({ call, renderItem }) => {
  const Visualizer = getToolVisualizer(call.name);
  const [viewMode, setViewMode] = useState<ToolUseViewMode>(Visualizer ? "visual" : "raw");

  const result = resultOf(call);
  const input = isRecord(call.input) ? call.input : {};

  // The visualizers hold no hooks, so each is called as a function: a null means
  // it could not read this input, and the row falls back to raw.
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

  const argument = call.summary !== "" ? call.summary : <ToolInputOneLine input={input} />;

  // The row is the activity label - the tool's name and its key argument, as
  // "Read src/App.tsx" - on one muted line. The card's header strip repeats it
  // whole, wrapped, with the call's id under it and the Raw switch beside it.
  return (
    <Fold
      icon={toolIcon(call.name)}
      summary={
        <span className="min-w-0 flex-1 truncate text-body text-muted-foreground">
          <span title={call.name} translate="no" className="font-medium">
            {toolLabel(call.name)}
          </span>{" "}
          <span translate="no">{argument}</span>
        </span>
      }
      trailing={
        <>
          {call.children.length > 0 && <Steps count={call.children.length} />}
          <ToolStatus call={call} />
        </>
      }
      title={
        <div className="flex min-w-0 flex-col gap-0.5">
          <span className="min-w-0 break-words">
            <span translate="no" className="font-semibold">{toolLabel(call.name)}</span>{" "}
            <span translate="no" className={cn(codeMonoClass, "break-all text-muted-foreground")}>{argument}</span>
          </span>
          <span translate="no" className="machine min-w-0 break-all text-caption text-muted-foreground">{call.id}</span>
        </div>
      }
      action={
        Visualizer && (
          <Toggle
            size="sm"
            pressed={effectiveMode === "raw"}
            onToggle={() => setViewMode(effectiveMode === "raw" ? "visual" : "raw")}
          >
            Raw
          </Toggle>
        )
      }
    >
      {() => (
        <>
          {effectiveMode === "visual" && visualizerElement}

          {effectiveMode === "raw" && (
            <>
              <div className="flex flex-col gap-1">
                <div className="text-caption text-muted-foreground">Input</div>
                <CodeBlock code={JSON.stringify(call.input, null, 2) ?? ""} language="json" />
              </div>
              {result && isRecord(result.output) && (
                <div className="flex flex-col gap-1">
                  <div className="text-caption text-muted-foreground">Result</div>
                  <JsonBlock value={result.output.content ?? null} />
                </div>
              )}
            </>
          )}

          {call.children.length > 0 && (
            <div className="flex min-w-0 flex-col gap-2 border-l border-border-strong pl-3">
              {call.children.map((child) => (
                <div key={child.key}>{renderItem(child)}</div>
              ))}
            </div>
          )}
        </>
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
