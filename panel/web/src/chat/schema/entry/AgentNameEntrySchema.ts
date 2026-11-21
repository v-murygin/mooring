// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/AgentNameEntrySchema.ts (MIT)
import { z } from "zod";

export const AgentNameEntrySchema = z.looseObject({
  type: z.literal("agent-name"),
  agentName: z.string().optional(),
  sessionId: z.string().optional(),
});

export type AgentNameEntry = z.infer<typeof AgentNameEntrySchema>;
