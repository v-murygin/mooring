// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/tool/index.ts (MIT)
import { z } from "zod";
import { CommonToolResultSchema } from "./CommonToolSchema.ts";
import { TodoToolResultSchema } from "./TodoSchema.ts";

// The last arm keeps a result shape this file does not know.
export const ToolUseResultSchema = z.union([
  z.string(),
  TodoToolResultSchema,
  CommonToolResultSchema,
  z.looseObject({}),
]);
