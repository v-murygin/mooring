// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/QueueOperationEntrySchema.ts (MIT)
import { z } from "zod";
import { DocumentContentSchema } from "../content/DocumentContentSchema.ts";
import { ImageContentSchema } from "../content/ImageContentSchema.ts";
import { TextContentSchema } from "../content/TextContentSchema.ts";
import { ToolResultContentSchema } from "../content/ToolResultContentSchema.ts";

// The last arm keeps a block type this file does not know.
const QueueOperationContentSchema = z.union([
  z.string(),
  TextContentSchema,
  ToolResultContentSchema,
  ImageContentSchema,
  DocumentContentSchema,
  z.looseObject({ type: z.string() }),
]);

export const QueueOperationEntrySchema = z.union([
  z.looseObject({
    type: z.literal("queue-operation"),
    operation: z.literal("enqueue"),
    content: z.union([z.string(), z.array(QueueOperationContentSchema)]).optional(),
    sessionId: z.string().optional(),
    timestamp: z.string().optional(),
  }),
  z.looseObject({
    type: z.literal("queue-operation"),
    operation: z.literal("dequeue"),
    sessionId: z.string().optional(),
    timestamp: z.string().optional(),
  }),
  z.looseObject({
    type: z.literal("queue-operation"),
    operation: z.literal("remove"),
    sessionId: z.string().optional(),
    timestamp: z.string().optional(),
  }),
  z.looseObject({
    type: z.literal("queue-operation"),
    operation: z.literal("popAll"),
    sessionId: z.string().optional(),
    timestamp: z.string().optional(),
    content: z.string().optional(),
  }),
  // An operation this file does not know.
  z.looseObject({
    type: z.literal("queue-operation"),
    operation: z.string().optional(),
  }),
]);

export type QueueOperationEntry = z.infer<typeof QueueOperationEntrySchema>;
