// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/TodoWriteVisualizer.tsx (MIT)
import { Circle, CircleCheck, CircleDot } from "lucide-react";
import type { FC } from "react";
import { toneText } from "@/lib/tone";
import { cn } from "@/lib/utils";
import type { TodoItem, TodoStatus } from "../../items";

const STATUS_WORD = { completed: "done", in_progress: "in progress", pending: "to do" } as const;

const TodoStatusIcon: FC<{ status: TodoStatus }> = ({ status }) => {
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

/** A todo list, each entry with its status. */
export const TodoWriteVisualizer: FC<{ item: TodoItem }> = ({ item }) => (
  <ul className="flex max-h-48 flex-col gap-1.5 overflow-y-auto">
    {item.todos.map((todo, index) => (
      <li
        key={index}
        className={cn("flex items-start gap-2 text-meta", todo.status === "completed" && "text-muted-foreground")}
      >
        <TodoStatusIcon status={todo.status} />
        <span className="sr-only">{STATUS_WORD[todo.status]}: </span>
        <span className={cn("flex-1 break-words", todo.status === "completed" && "line-through")}>{todo.text}</span>
      </li>
    ))}
  </ul>
);
