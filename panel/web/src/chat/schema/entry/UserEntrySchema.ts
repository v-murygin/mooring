// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/UserEntrySchema.ts (MIT)
import { z } from "zod";
import { UserMessageSchema } from "../message/UserMessageSchema.ts";
import { BaseEntrySchema } from "./BaseEntrySchema.ts";

export const UserEntrySchema = BaseEntrySchema.extend({
  // discriminator
  type: z.literal("user"),

  // required
  message: UserMessageSchema,
});

export type UserEntry = z.infer<typeof UserEntrySchema>;
