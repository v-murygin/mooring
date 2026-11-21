// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/AgentSettingEntrySchema.ts (MIT)
import { z } from "zod";

export const AgentSettingEntrySchema = z.looseObject({
  type: z.literal("agent-setting"),
  agentSetting: z.string().optional(),
  sessionId: z.string().optional(),
});

export type AgentSettingEntry = z.infer<typeof AgentSettingEntrySchema>;
