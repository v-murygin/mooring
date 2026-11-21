// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/SystemEntrySchema.ts (MIT)
import { z } from "zod";
import { BaseEntrySchema } from "./BaseEntrySchema.ts";

// Hook info for stop_hook_summary
const HookInfoSchema = z.looseObject({
  command: z.string().optional(),
});

// Base system entry with content (original format)
const SystemEntryWithContentSchema = BaseEntrySchema.extend({
  type: z.literal("system"),
  content: z.string(),
  toolUseID: z.string().optional(),
  level: z.string().optional(),
  subtype: z.undefined().optional(),
});

// Stop hook summary entry (new format from Claude Code v2.0.76+)
const StopHookSummaryEntrySchema = BaseEntrySchema.extend({
  type: z.literal("system"),
  subtype: z.literal("stop_hook_summary"),
  toolUseID: z.string().optional(),
  level: z.string().optional(),
  hookCount: z.number().optional(),
  hookInfos: z.array(HookInfoSchema).optional(),
  hookErrors: z.array(z.unknown()).optional(),
  preventedContinuation: z.boolean().optional(),
  stopReason: z.string().optional(),
  hasOutput: z.boolean().optional(),
});

// Local command entry (e.g., /mcp, /help commands)
const LocalCommandEntrySchema = BaseEntrySchema.extend({
  type: z.literal("system"),
  subtype: z.literal("local_command"),
  content: z.string().optional(),
  level: z.string().optional(),
  commandRun: z
    .looseObject({ command: z.string().optional(), args: z.string().optional() })
    .optional(),
});

// Turn duration entry (tracks duration of assistant turns, Claude Code v2.1+)
const TurnDurationEntrySchema = BaseEntrySchema.extend({
  type: z.literal("system"),
  subtype: z.literal("turn_duration"),
  durationMs: z.number().optional(),
});

// Compact boundary entry (new format from Claude Code)
const CompactBoundaryEntrySchema = BaseEntrySchema.extend({
  type: z.literal("system"),
  subtype: z.literal("compact_boundary"),
  content: z.string().optional(),
  level: z.string().optional(),
  logicalParentUuid: z.string().optional(),
  compactMetadata: z
    .looseObject({
      trigger: z.string().optional(),
      preTokens: z.number().optional(),
    })
    .optional(),
});

// Away summary entry (Claude Code v2.1.112+ surfaces a recap when the user returns)
const AwaySummaryEntrySchema = BaseEntrySchema.extend({
  type: z.literal("system"),
  subtype: z.literal("away_summary"),
  content: z.string().optional(),
});

// Informational entry (occasional CLI-side notices, e.g. unknown skill args, or the
// warning the first turn after an account switch writes)
const InformationalEntrySchema = BaseEntrySchema.extend({
  type: z.literal("system"),
  subtype: z.literal("informational"),
  content: z.string().optional(),
  level: z.string().optional(),
});

// Bridge status entry (Claude Code v2.1.156+ remote-control sessions).
// Surfaced when /remote-control is active; carries a status message and the
// claude.ai continuation URL.
const BridgeStatusEntrySchema = BaseEntrySchema.extend({
  type: z.literal("system"),
  subtype: z.literal("bridge_status"),
  content: z.string().optional(),
  url: z.string().optional(),
  level: z.string().optional(),
});

// API error entry (tracks API errors and retries). Field shapes vary across
// providers, so everything below `error` is left loose.
const ApiErrorEntrySchema = BaseEntrySchema.extend({
  type: z.literal("system"),
  subtype: z.literal("api_error"),
  level: z.string().optional(),
  error: z.looseObject({}).optional(),
  retryInMs: z.number().optional(),
  retryAttempt: z.number().optional(),
  maxRetries: z.number().optional(),
});

export const SystemEntrySchema = z.union([
  StopHookSummaryEntrySchema,
  LocalCommandEntrySchema,
  TurnDurationEntrySchema,
  CompactBoundaryEntrySchema,
  ApiErrorEntrySchema,
  AwaySummaryEntrySchema,
  InformationalEntrySchema,
  BridgeStatusEntrySchema,
  SystemEntryWithContentSchema, // Must be last (catch-all for undefined subtype)
]);

export type SystemEntry = z.infer<typeof SystemEntrySchema>;
