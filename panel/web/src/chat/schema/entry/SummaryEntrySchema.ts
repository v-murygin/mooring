// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/SummaryEntrySchema.ts (MIT)
import { z } from "zod";

export const SummaryEntrySchema = z.looseObject({
  type: z.literal("summary"),
  summary: z.string(),
  leafUuid: z.string().optional(),
});

export type SummaryEntry = z.infer<typeof SummaryEntrySchema>;
