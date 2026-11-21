// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/content/ToolResultContentSchema.ts (MIT)
import { z } from "zod";
import { ImageContentSchema } from "./ImageContentSchema.ts";
import { TextContentSchema } from "./TextContentSchema.ts";
import { ToolReferenceContentSchema } from "./ToolReferenceContentSchema.ts";

// `truncated` and `length` are set by the agent's tailer when it cut `content`
// (`length` is the original content length in characters).
export const ToolResultContentSchema = z.looseObject({
  type: z.literal("tool_result"),
  tool_use_id: z.string(),
  content: z
    .union([
      z.string(),
      z.array(
        z.union([
          TextContentSchema,
          ImageContentSchema,
          ToolReferenceContentSchema,
          z.looseObject({ type: z.string() }),
        ]),
      ),
    ])
    .optional(),
  is_error: z.boolean().optional(),
  truncated: z.boolean().optional(),
  length: z.number().optional(),
});

export type ToolResultContent = z.infer<typeof ToolResultContentSchema>;
