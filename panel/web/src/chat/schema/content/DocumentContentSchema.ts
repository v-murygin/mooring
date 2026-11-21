// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/content/DocumentContentSchema.ts (MIT)
import { z } from "zod";

export const DocumentContentSchema = z.looseObject({
  type: z.literal("document"),
  source: z
    .looseObject({
      media_type: z.string().optional(),
      type: z.string(),
      data: z.string().optional(),
    })
    .optional(),
});
