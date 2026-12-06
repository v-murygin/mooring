// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/AssistantConversationContent.tsx (MIT)
// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/tools/ToolView.tsx (MIT)
import { Bot, CircleAlert, ClipboardList, ListChecks } from "lucide-react";
import { type FC, type ReactNode, useContext, useState } from "react";
import { Toggle } from "@/components/Toggle";
import { toneText } from "@/lib/tone";
import { cn } from "@/lib/utils";
import { formatDuration, useNow, useSessionRunning } from "../clock";
import type { ChatItem, PlanItem, SubagentItem, TodoItem, ToolItem } from "../items";
import { ItemsContext, stepsOf } from "../runs";
import { CodeBlock, Markdown } from "./Markdown";
import { Fold } from "./RawJson";
import { RunSummary } from "./RunSummary";
import { toolIcon, toolLabel } from "./ToolIcon";
import { ToolInputOneLine } from "./ToolInputOneLine";
import { getToolVisualizer } from "./tools";
import { codeMonoClass } from "./tools/constants";
import { TaskVisualizer } from "./tools/TaskVisualizer";
import { TodoWriteVisualizer } from "./tools/TodoWriteVisualizer";

type ToolUseViewMode = "visual" | "raw";

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** "N steps": how much a subagent did, beside its row. */
export const Steps: FC<{ count: number }> = ({ count }) => (
  <span className="num shrink-0 text-caption text-muted-foreground">
    {count} {count === 1 ? "step" : "steps"}
  </span>
);

/** The agent cut a text at its limit: said beside the row or under the text. */
export const Cut: FC<{ what?: string }> = ({ what = "truncated" }) => (
  <span className={cn("shrink-0 text-meta", toneText.warn)}>{what}</span>
);

const timeOf = (at: string | undefined): number | null => {
  const ms = at === undefined ? Number.NaN : Date.parse(at);
  return Number.isNaN(ms) ? null : ms;
};

// The whole seconds since a running item began: "12s", then "4m 10s".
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

type Timed = { status?: ChatItem["status"]; started_at?: string; ended_at?: string };

// The item's time, from its start to its end: it includes any wait for a permission
// answer. A running item counts while the session runs; a finished one shows its time
// from a second up.
const ItemTime: FC<{ item: Timed }> = ({ item }) => {
  const running = useSessionRunning();
  const start = timeOf(item.started_at);
  if (start === null) return null;
  if (item.status === "running") return running ? <Elapsed since={start} /> : null;
  const end = timeOf(item.ended_at);
  if (end === null || end - start < 1000) return null;
  return <span className={TIME}>{formatDuration(end - start)}</span>;
};

// The row's right side (Happy's compact row). Running is a 12px turning ring in
// the running colour (a still dot when motion is reduced) and the word for a
// screen reader, after the seconds so far. An error is the alert icon and the
// word, a cancelled item the word; a cut output says so; done shows only its time.
const ItemStatus: FC<{ item: Timed; cut: boolean }> = ({ item, cut }) => (
  <>
    <ItemTime item={item} />
    {item.status === "running" && (
      <span className={cn("flex shrink-0 items-center", toneText.running)}>
        <span aria-hidden="true" className="size-3 animate-spin rounded-full border-2 border-current border-t-transparent motion-reduce:hidden" />
        <span aria-hidden="true" className="hidden size-2 rounded-full bg-current motion-reduce:block" />
        <span className="sr-only">running</span>
      </span>
    )}
    {item.status === "error" && (
      <span className={cn("flex shrink-0 items-center gap-1 text-meta font-medium", toneText.bad)}>
        <CircleAlert aria-hidden="true" strokeWidth={1.75} className="size-4" />
        error
      </span>
    )}
    {item.status === "cancelled" && <span className="shrink-0 text-meta text-muted-foreground">cancelled</span>}
    {cut && <Cut />}
  </>
);

/** A tool call: one muted line with its name and title, as "Read src/App.tsx", opening into
 *  a card. The card draws the tool by its `tool_kind` (`tools/index.ts`); a tool with no
 *  view of its own, or one whose `detail` its view cannot draw, shows its input and output,
 *  as the Raw switch does for every tool. */
export const ToolRow: FC<{ item: ToolItem }> = ({ item }) => {
  const Visualizer = getToolVisualizer(item.tool_kind);
  const [viewMode, setViewMode] = useState<ToolUseViewMode>(Visualizer ? "visual" : "raw");

  // The visualizers hold no hooks, so each is called as a function: a null means
  // it could not draw this detail, and the card falls back to raw.
  const visualizerElement = Visualizer && viewMode === "visual" ? Visualizer({ item }) : null;
  const effectiveMode = viewMode === "visual" && Visualizer && visualizerElement === null ? "raw" : viewMode;

  const label = toolLabel(item);
  const argument = item.title !== "" ? item.title : isRecord(item.input) ? <ToolInputOneLine input={item.input} /> : null;
  const cut = item.truncated === true || item.output?.truncated === true;

  return (
    <Fold
      id={`tool:${item.id}`}
      icon={toolIcon(item.tool_kind)}
      summary={
        <span className="min-w-0 flex-1 truncate text-body text-muted-foreground">
          <span title={item.name} translate="no" className="font-medium">{label}</span>{" "}
          <span translate="no">{argument}</span>
        </span>
      }
      trailing={<ItemStatus item={item} cut={cut} />}
      title={
        <div className="flex min-w-0 flex-col gap-0.5">
          <span className="min-w-0 break-words">
            <span translate="no" className="font-semibold">{label}</span>{" "}
            <span translate="no" className={cn(codeMonoClass, "break-all text-muted-foreground")}>{argument}</span>
          </span>
          <span translate="no" className="machine min-w-0 break-all text-caption text-muted-foreground">{item.id}</span>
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
                <CodeBlock code={JSON.stringify(item.input ?? null, null, 2) ?? ""} language="json" />
              </div>
              {item.output && (
                <div className="flex flex-col gap-1">
                  <div className={cn("text-caption", item.output.is_error ? toneText.bad : "text-muted-foreground")}>
                    {item.output.is_error ? "Error" : "Output"}
                  </div>
                  <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-words rounded-md bg-well p-3 font-mono text-meta">
                    {item.output.text}
                  </pre>
                </div>
              )}
            </>
          )}

          {cut && <Cut what="The agent cut this at its size limit" />}
        </>
      )}
    </Fold>
  );
};

/** A subagent: its row carries its step count and, under it, its last steps
 *  (`RunSummary`); the whole run opens in the run sheet, so a row never grows by hundreds
 *  of steps. */
export const SubagentRow: FC<{ item: SubagentItem }> = ({ item }) => {
  const store = useContext(ItemsContext);
  const children = store?.children(item.id) ?? [];
  const steps = stepsOf(children).length;
  return (
    <>
      <Fold
        id={`subagent:${item.id}`}
        icon={Bot}
        summary={
          <span className="min-w-0 flex-1 truncate text-body text-muted-foreground">
            <span translate="no" className="font-medium">{item.agent_type || "Subagent"}</span>
            {item.title ? <> <span translate="no">{item.title}</span></> : null}
          </span>
        }
        trailing={
          <>
            {steps > 0 && <Steps count={steps} />}
            <ItemStatus item={item} cut={item.output?.truncated === true} />
          </>
        }
      >
        {() => <TaskVisualizer item={item} />}
      </Fold>
      {children.length > 0 && <RunSummary runId={item.id} items={children} />}
    </>
  );
};

/** A plan the agent proposes, as Markdown in its card. */
export const PlanRow: FC<{ item: PlanItem }> = ({ item }) => (
  <Fold
    id={`plan:${item.id}`}
    icon={ClipboardList}
    summary={<span className="min-w-0 flex-1 truncate text-body text-muted-foreground font-medium">Plan</span>}
    trailing={<ItemStatus item={item} cut={item.truncated === true} />}
  >
    {() => <Markdown text={item.text} />}
  </Fold>
);

/** A todo list: done of all on its row, the list in its card. */
export const TodoRow: FC<{ item: TodoItem }> = ({ item }) => {
  const done = item.todos.filter((t) => t.status === "completed").length;
  return (
    <Fold
      id={`todo:${item.id}`}
      icon={ListChecks}
      summary={<span className="min-w-0 flex-1 truncate text-body text-muted-foreground font-medium">Tasks</span>}
      trailing={<span className="num shrink-0 text-caption text-muted-foreground">{done}/{item.todos.length}</span>}
    >
      {() => <TodoWriteVisualizer item={item} />}
    </Fold>
  );
};

/** The trace rows of an agent's work: tools, subagents, plans and todo lists. */
export function TraceRow({ item }: { item: ChatItem }): ReactNode {
  switch (item.kind) {
    case "tool": return <ToolRow item={item} />;
    case "subagent": return <SubagentRow item={item} />;
    case "plan": return <PlanRow item={item} />;
    case "todo": return <TodoRow item={item} />;
    default: return null;
  }
}
