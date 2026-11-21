// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/BaseEntrySchema.ts (MIT)
import { z } from "zod";

export const BaseEntrySchema = z.looseObject({
  isSidechain: z.boolean().optional(),
  userType: z.string().optional(),
  cwd: z.string().optional(),
  sessionId: z.string().optional(),
  version: z.string().optional(),
  uuid: z.string().optional(),
  timestamp: z.string().optional(),
  parentUuid: z.string().nullable().optional(),
  isMeta: z.boolean().optional(),
  // The shape differs per tool; the tool cards parse what they need.
  toolUseResult: z.unknown().optional(),
  gitBranch: z.string().optional(),
  isCompactSummary: z.boolean().optional(),
  agentId: z.string().optional(),
  entrypoint: z.string().optional(),
  slug: z.string().optional(),
});
