// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/AssistantEntrySchema.ts (MIT)
import { z } from "zod";
import { AssistantMessageSchema } from "../message/AssistantMessageSchema.ts";
import { BaseEntrySchema } from "./BaseEntrySchema.ts";

export const AssistantEntrySchema = BaseEntrySchema.extend({
  // discriminator
  type: z.literal("assistant"),

  // required
  message: AssistantMessageSchema,

  // optional
  requestId: z.string().optional(),
  isApiErrorMessage: z.boolean().optional(),
});

export type AssistantEntry = z.infer<typeof AssistantEntrySchema>;
