// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/AttachmentEntrySchema.ts (MIT)
import { z } from "zod";
import { BaseEntrySchema } from "./BaseEntrySchema.ts";

const AttachmentBaseEntrySchema = BaseEntrySchema.extend({
  type: z.literal("attachment"),
  entrypoint: z.string().optional(),
  slug: z.string().optional(),
});

const DeferredToolsDeltaSchema = AttachmentBaseEntrySchema.extend({
  attachment: z.looseObject({
    type: z.literal("deferred_tools_delta"),
    addedNames: z.array(z.string()).optional(),
    addedLines: z.array(z.string()).optional(),
    removedNames: z.array(z.string()).optional(),
  }),
});

const McpInstructionsDeltaSchema = AttachmentBaseEntrySchema.extend({
  attachment: z.looseObject({
    type: z.literal("mcp_instructions_delta"),
    addedNames: z.array(z.string()).optional(),
    addedBlocks: z.array(z.string()).optional(),
    removedNames: z.array(z.string()).optional(),
  }),
});

const CompanionIntroSchema = AttachmentBaseEntrySchema.extend({
  attachment: z.looseObject({
    type: z.literal("companion_intro"),
    name: z.string().optional(),
    species: z.string().optional(),
  }),
});

const CompactFileReferenceSchema = AttachmentBaseEntrySchema.extend({
  attachment: z.looseObject({
    type: z.literal("compact_file_reference"),
    filename: z.string().optional(),
    displayPath: z.string().optional(),
  }),
});

const FileAttachmentContentSchema = z.looseObject({
  type: z.string(),
  file: z
    .looseObject({
      filePath: z.string().optional(),
      content: z.string().optional(),
      numLines: z.number().optional(),
      startLine: z.number().optional(),
      totalLines: z.number().optional(),
    })
    .optional(),
});

const FileAttachmentSchema = AttachmentBaseEntrySchema.extend({
  attachment: z.looseObject({
    type: z.literal("file"),
    filename: z.string().optional(),
    content: FileAttachmentContentSchema.optional(),
    displayPath: z.string().optional(),
  }),
});

/**
 * Fallback for unknown attachment types to avoid crashes on new Claude Code versions.
 */
const UnknownAttachmentSchema = AttachmentBaseEntrySchema.extend({
  attachment: z.looseObject({ type: z.string() }),
});

export const AttachmentEntrySchema = z.union([
  DeferredToolsDeltaSchema,
  McpInstructionsDeltaSchema,
  CompanionIntroSchema,
  CompactFileReferenceSchema,
  FileAttachmentSchema,
  UnknownAttachmentSchema,
]);

export type AttachmentEntry = z.infer<typeof AttachmentEntrySchema>;
