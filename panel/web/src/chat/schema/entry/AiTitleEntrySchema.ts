// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/AiTitleEntrySchema.ts (MIT)
import { z } from "zod";

export const AiTitleEntrySchema = z.looseObject({
  type: z.literal("ai-title"),
  aiTitle: z.string(),
  sessionId: z.string().optional(),
});

export type AiTitleEntry = z.infer<typeof AiTitleEntrySchema>;
