// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/FileHIstorySnapshotEntrySchema.ts (MIT)
import { z } from "zod";

export const FileHistorySnapshotEntrySchema = z.looseObject({
  // discriminator
  type: z.literal("file-history-snapshot"),

  messageId: z.string().optional(),
  snapshot: z.looseObject({}).optional(),
  isSnapshotUpdate: z.boolean().optional(),
});

export type FileHistorySnapshotEntry = z.infer<typeof FileHistorySnapshotEntrySchema>;
