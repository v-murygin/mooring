// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/PrLinkEntrySchema.ts (MIT)
import { z } from "zod";

export const PrLinkEntrySchema = z.looseObject({
  type: z.literal("pr-link"),
  sessionId: z.string().optional(),
  prNumber: z.number().optional(),
  prUrl: z.string().optional(),
  prRepository: z.string().optional(),
  timestamp: z.string().optional(),
});

export type PrLinkEntry = z.infer<typeof PrLinkEntrySchema>;
