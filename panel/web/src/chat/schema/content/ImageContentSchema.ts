// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/content/ImageContentSchema.ts (MIT)
import { z } from "zod";

// `source` is optional: the agent's tailer replaces a base64 image with
// `{type: "image", placeholder: true, media_type, size}` before it is sent.
export const ImageContentSchema = z.looseObject({
  type: z.literal("image"),
  source: z
    .looseObject({
      type: z.string(),
      data: z.string().optional(),
      media_type: z.string().optional(),
    })
    .optional(),
  placeholder: z.boolean().optional(),
  media_type: z.string().optional(),
  size: z.number().optional(),
});
