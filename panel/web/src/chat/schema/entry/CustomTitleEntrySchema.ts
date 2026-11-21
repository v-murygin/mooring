// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/CustomTitleEntrySchema.ts (MIT)
import { z } from "zod";

export const CustomTitleEntrySchema = z.looseObject({
  type: z.literal("custom-title"),
  customTitle: z.string(),
  sessionId: z.string().optional(),
});

export type CustomTitleEntry = z.infer<typeof CustomTitleEntrySchema>;
