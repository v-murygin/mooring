// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/content/TextContentSchema.ts (MIT)
import { z } from "zod";

export const TextContentSchema = z.looseObject({
  type: z.literal("text"),
  text: z.string(),
});
