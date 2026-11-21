// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/ProgressEntrySchema.ts (MIT)
import { z } from "zod";
import { BaseEntrySchema } from "./BaseEntrySchema.ts";

export const ProgressEntrySchema = BaseEntrySchema.extend({
  // discriminator
  type: z.literal("progress"),

  data: z.record(z.string(), z.unknown()).optional(),
  toolUseID: z.string().optional(),
  parentToolUseID: z.string().optional(),
});

export type ProgressEntry = z.infer<typeof ProgressEntrySchema>;
