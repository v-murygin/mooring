// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/tool/TodoSchema.ts (MIT)
import { z } from "zod";

const TodoSchema = z.looseObject({
  content: z.string(),
  status: z.string(),
  priority: z.string().optional(),
  id: z.string().optional(),
});

export const TodoToolResultSchema = z.union([
  z.looseObject({
    oldTodos: z.array(TodoSchema),
    newTodos: z.array(TodoSchema).optional(),
  }),
  z.looseObject({
    oldTodos: z.array(TodoSchema).optional(),
    newTodos: z.array(TodoSchema),
  }),
]);
