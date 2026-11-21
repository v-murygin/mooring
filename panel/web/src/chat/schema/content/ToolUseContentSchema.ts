// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/content/ToolUseContentSchema.ts (MIT)
import { z } from "zod";

export const ToolUseContentSchema = z.looseObject({
  type: z.literal("tool_use"),
  id: z.string(),
  name: z.string(),
  input: z.record(z.string(), z.unknown()).optional(),
});

export type ToolUseContent = z.infer<typeof ToolUseContentSchema>;
