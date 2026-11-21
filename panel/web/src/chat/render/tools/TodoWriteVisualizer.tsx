// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/TodoWriteVisualizer.tsx (MIT)
import { Circle, CircleCheck, CircleDot, ListChecks } from "lucide-react";
import type { FC } from "react";
import { z } from "zod";
import { toneText } from "@/lib/tone";
import { cn } from "@/lib/utils";
import { ToolResultStatusBanner } from "./ToolResultStatusBanner";
import type { ToolVisualizerComponent } from "./types";

const todoItemSchema = z.looseObject({
  content: z.string(),
  status: z.enum(["pending", "in_progress", "completed"]),
});

const inputSchema = z.looseObject({
  todos: z.array(todoItemSchema),
});

const STATUS_WORD = { completed: "done", in_progress: "in progress", pending: "to do" } as const;

const TodoStatusIcon: FC<{ status: z.infer<typeof todoItemSchema>["status"] }> = ({ status }) => {
  switch (status) {
    case "completed":
      return <CircleCheck aria-hidden="true" strokeWidth={1.75} className={cn("mt-0.5 size-3.5 shrink-0", toneText.good)} />;
    case "in_progress":
      return <CircleDot aria-hidden="true" strokeWidth={1.75} className={cn("mt-0.5 size-3.5 shrink-0", toneText.running)} />;
    case "pending":
      return <Circle aria-hidden="true" strokeWidth={1.75} className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />;
    default:
      status satisfies never;
      return null;
  }
};

export const TodoWriteVisualizer: ToolVisualizerComponent = ({ input, output }) => {
  const parsedInput = inputSchema.safeParse(input);
  if (!parsedInput.success) return null;

  const { todos } = parsedInput.data;
  const completedCount = todos.filter((t) => t.status === "completed").length;
  const totalCount = todos.length;

  return (
    <div className="flex min-w-0 flex-col gap-2">
      {/* Header */}
      <div className="flex items-center gap-2 text-meta text-muted-foreground">
        <ListChecks aria-hidden="true" strokeWidth={1.75} className="size-3.5" />
        <span className="font-medium">Tasks</span>
        <span className="num ml-auto">
          {completedCount}/{totalCount}
        </span>
      </div>

      {/* Todo list */}
      <ul className="flex max-h-48 flex-col gap-1.5 overflow-y-auto">
        {todos.map((todo) => (
          <li
            key={`${todo.content}-${todo.status}`}
            className={cn(
              "flex items-start gap-2 text-meta",
              todo.status === "completed" && "text-muted-foreground",
            )}
          >
            <TodoStatusIcon status={todo.status} />
            <span className="sr-only">{STATUS_WORD[todo.status]}: </span>
            <span
              className={cn("flex-1 break-words", todo.status === "completed" && "line-through")}
            >
              {todo.content}
            </span>
          </li>
        ))}
      </ul>

      {/* Result status */}
      <ToolResultStatusBanner output={output} />
    </div>
  );
};
