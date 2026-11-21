// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/LastPromptEntrySchema.ts (MIT)
import { z } from "zod";

// "last-prompt" entries track the most recent prompt for a session.
// Older Claude Code versions emitted the prompt text via `lastPrompt`, while
// newer versions (v2.1.145+, remote-control/bridge sessions) instead point at
// the leaf message via `leafUuid`. Keep both optional for backward compatibility.
export const LastPromptEntrySchema = z.looseObject({
  type: z.literal("last-prompt"),
  lastPrompt: z.string().optional(),
  leafUuid: z.string().optional(),
  sessionId: z.string().optional(),
});

export type LastPromptEntry = z.infer<typeof LastPromptEntrySchema>;
