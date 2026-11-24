// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/AssistantConversationContent.tsx (MIT)
// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/tools/ToolView.tsx (MIT)
import { CircleAlert } from "lucide-react";
import { type FC, useState } from "react";
import { Toggle } from "@/components/Toggle";
import { toneText } from "@/lib/tone";
import { cn } from "@/lib/utils";
import { useNow, useSessionRunning } from "../clock";
import { formatDuration, type AssistantBlock, type ToolCall } from "../model";
import { Markdown, CodeBlock } from "./Markdown";
import { Fold, JsonBlock, RawJson } from "./RawJson";
import { Thinking } from "./Thinking";
import { toolIcon, toolLabel } from "./ToolIcon";
import { ToolInputOneLine } from "./ToolInputOneLine";
import { RunSummary } from "./RunSummary";
import { getToolVisualizer } from "./tools";
import { codeMonoClass } from "./tools/constants";
import { callRunKey, stepsOf } from "../runs";

type ToolUseViewMode = "visual" | "raw";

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

const timeOf = (at: string | undefined): number | null => {
  const ms = at === undefined ? Number.NaN : Date.parse(at);
  return Number.isNaN(ms) ? null : ms;
};

// The whole seconds since a running call began: "12s", then "4m 10s".
const elapsed = (ms: number): string => {
  const seconds = Math.floor(ms / 1000);
  return seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
};

const TIME = "num shrink-0 text-caption text-muted-foreground";

// Happy's live counter: one shared tick, and a clock behind the Mac's never
// counts below zero.
const Elapsed: FC<{ since: number }> = ({ since }) => (
  <span className={TIME}>{elapsed(Math.max(0, useNow() - since))}</span>
);

// The call's time, from its entry's timestamp to its result's: it includes any
// wait for a permission answer. A running call counts while the session runs;
// a finished one shows its time from a second up.
const ToolTime: FC<{ call: ToolCall }> = ({ call }) => {
  const running = useSessionRunning();
  const start = timeOf(call.startedAt);
  if (start === null) return null;
  if (call.status === "running") return running ? <Elapsed since={start} /> : null;
  const end = timeOf(call.endedAt);
  if (end === null || end - start < 1000) return null;
  return <span className={TIME}>{formatDuration(end - start)}</span>;
};

// The row's right side (Happy's compact row). Running is a 12px turning ring in
// the running colour (a still dot when motion is reduced) and the word for a
// screen reader, after the seconds so far. An error is the alert icon and the
// word; a cut result says so with its size; done shows only its time.
const ToolStatus: FC<{ call: ToolCall }> = ({ call }) => (
  <>
    <ToolTime call={call} />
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

// A Task/Agent call's subagent run is never drawn inside its row: the row
// carries its step count and, under it, the last steps (`RunSummary`), and the
// whole run opens in the run sheet, so a row never grows by hundreds of steps.
const ToolUseContent: FC<{ call: ToolCall }> = ({ call }) => {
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
  const steps = stepsOf(call.children).length;

  // The row is the activity label - the tool's name and its key argument, as
  // "Read src/App.tsx" - on one muted line. The card's header strip repeats it
  // whole, wrapped, with the call's id under it and the Raw switch beside it.
  return (
    <>
      <Fold
        id={`tool:${call.id}`}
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
            {steps > 0 && <Steps count={steps} />}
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
          </>
        )}
      </Fold>
      {call.children.length > 0 && <RunSummary runKey={callRunKey(call)} items={call.children} />}
    </>
  );
};

/** One block of an assistant item. `foldId` keys its fold in the chat's fold
 *  store; a tool call's fold is keyed by the call's own id. */
export const AssistantConversationContent: FC<{
  content: AssistantBlock;
  foldId?: string;
}> = ({ content, foldId }) => {
  if (content.type === "text") {
    return <Markdown text={content.text} />;
  }

  if (content.type === "thinking") {
    if (content.text === "") {
      return null;
    }
    return <Thinking id={foldId} text={content.text} />;
  }

  if (content.type === "tool") {
    return <ToolUseContent call={content.call} />;
  }

  const type = isRecord(content.raw) && typeof content.raw.type === "string" ? content.raw.type : "block";
  return <RawJson id={foldId} title={type} note="unknown block" value={content.raw} />;
};
