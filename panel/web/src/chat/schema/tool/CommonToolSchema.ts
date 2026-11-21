// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/tool/CommonToolSchema.ts (MIT)
import { z } from "zod";
import { StructuredPatchSchema } from "./StructuredPatchSchema.ts";

export const CommonToolResultSchema = z.union([
  z.looseObject({
    stdout: z.string(),
    stderr: z.string().optional(),
    interrupted: z.boolean().optional(),
    isImage: z.boolean().optional(),
  }),

  // create
  z.looseObject({
    type: z.literal("create"),
    filePath: z.string(),
    content: z.string().optional(),
    structuredPatch: z.array(StructuredPatchSchema).optional(),
  }),

  // update
  z.looseObject({
    filePath: z.string(),
    oldString: z.string().optional(),
    newString: z.string().optional(),
    originalFile: z.string().optional(),
    userModified: z.boolean().optional(),
    replaceAll: z.boolean().optional(),
    structuredPatch: z.array(StructuredPatchSchema),
  }),

  // search
  z.looseObject({
    filenames: z.array(z.string()),
    durationMs: z.number().optional(),
    numFiles: z.number().optional(),
    truncated: z.boolean().optional(),
  }),

  // text
  z.looseObject({
    type: z.literal("text"),
    file: z.looseObject({
      filePath: z.string(),
      content: z.string(),
      numLines: z.number().optional(),
      startLine: z.number().optional(),
      totalLines: z.number().optional(),
    }),
  }),

  // content
  z.looseObject({
    mode: z.literal("content"),
    numFiles: z.number().optional(),
    filenames: z.array(z.string()).optional(),
    content: z.string(),
    numLines: z.number().optional(),
  }),
]);
