// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/BridgeSessionEntrySchema.ts (MIT)
import { z } from "zod";

// "bridge-session" entries link a local session to a remote-control bridge
// session (Claude Code v2.1.156+), enabling continuation on phone or web.
export const BridgeSessionEntrySchema = z.looseObject({
  type: z.literal("bridge-session"),
  sessionId: z.string().optional(),
  bridgeSessionId: z.string().optional(),
  lastSequenceNum: z.number().optional(),
});

export type BridgeSessionEntry = z.infer<typeof BridgeSessionEntrySchema>;
