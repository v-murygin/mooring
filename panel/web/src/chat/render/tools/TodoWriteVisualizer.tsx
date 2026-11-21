// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/TodoWriteVisualizer.tsx (MIT)
import { CheckCircle2Icon, CircleDotIcon, CircleIcon, ListTodoIcon } from "lucide-react";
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
      return <CheckCircle2Icon aria-hidden="true" className={cn("size-3.5 flex-shrink-0", toneText.good)} />;
    case "in_progress":
      return <CircleDotIcon aria-hidden="true" className={cn("size-3.5 flex-shrink-0", toneText.running)} />;
    case "pending":
      return <CircleIcon aria-hidden="true" className="size-3.5 flex-shrink-0 text-muted-foreground" />;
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
    <div className="space-y-2 rounded-md border border-border p-2">
      {/* Header */}
      <div className="flex items-center gap-2 text-meta text-muted-foreground">
        <ListTodoIcon aria-hidden="true" className="size-3.5" />
        <span className="font-medium">Tasks</span>
        <span className="machine ml-auto">
          {completedCount}/{totalCount}
        </span>
      </div>

      {/* Todo list */}
      <ul className="max-h-48 space-y-1 overflow-y-auto">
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
