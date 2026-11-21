// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/message/AssistantMessageSchema.ts (MIT)
import { z } from "zod";
import { TextContentSchema } from "../content/TextContentSchema.ts";
import { ThinkingContentSchema } from "../content/ThinkingContentSchema.ts";
import { ToolResultContentSchema } from "../content/ToolResultContentSchema.ts";
import { ToolUseContentSchema } from "../content/ToolUseContentSchema.ts";

// The last arm keeps a block type this file does not know (it renders as raw JSON).
const AssistantMessageContentSchema = z.union([
  ThinkingContentSchema,
  TextContentSchema,
  ToolUseContentSchema,
  ToolResultContentSchema,
  z.looseObject({ type: z.string() }),
]);

export type AssistantMessageContent = z.infer<typeof AssistantMessageContentSchema>;

export const AssistantMessageSchema = z.looseObject({
  id: z.string().optional(),
  type: z.string().optional(),
  role: z.string().optional(),
  model: z.string().optional(),
  content: z.array(AssistantMessageContentSchema),
  stop_reason: z.string().nullable().optional(),
  usage: z.looseObject({}).optional(),
});
