// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/PermissionModeEntrySchema.ts (MIT)
import { z } from "zod";

export const PermissionModeEntrySchema = z.looseObject({
  type: z.literal("permission-mode"),
  permissionMode: z.string().optional(),
  sessionId: z.string().optional(),
});

export type PermissionModeEntry = z.infer<typeof PermissionModeEntrySchema>;
