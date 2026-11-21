// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/message/UserMessageSchema.ts (MIT)
import { z } from "zod";
import { DocumentContentSchema } from "../content/DocumentContentSchema.ts";
import { ImageContentSchema } from "../content/ImageContentSchema.ts";
import { TextContentSchema } from "../content/TextContentSchema.ts";
import { ToolResultContentSchema } from "../content/ToolResultContentSchema.ts";

// The last arm keeps a block type this file does not know (it renders as raw JSON).
const UserMessageContentSchema = z.union([
  z.string(),
  TextContentSchema,
  ToolResultContentSchema,
  ImageContentSchema,
  DocumentContentSchema,
  z.looseObject({ type: z.string() }),
]);

export type UserMessageContent = z.infer<typeof UserMessageContentSchema>;

export const UserMessageSchema = z.looseObject({
  role: z.string().optional(),
  content: z.union([z.string(), z.array(UserMessageContentSchema)]),
});
