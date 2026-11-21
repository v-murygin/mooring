// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/ModeEntrySchema.ts (MIT)
import { z } from "zod";

// "mode" entries record the active session mode (e.g. "normal").
// Emitted by Claude Code v2.1.152+ alongside remote-control/bridge sessions.
// Distinct from "permission-mode" entries, which carry a `permissionMode` field.
export const ModeEntrySchema = z.looseObject({
  type: z.literal("mode"),
  mode: z.string().optional(),
  sessionId: z.string().optional(),
});

export type ModeEntry = z.infer<typeof ModeEntrySchema>;
