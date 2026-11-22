// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/index.ts (MIT)
import { z } from "zod";
import { AgentNameEntrySchema } from "./entry/AgentNameEntrySchema.ts";
import { AgentSettingEntrySchema } from "./entry/AgentSettingEntrySchema.ts";
import { AiTitleEntrySchema } from "./entry/AiTitleEntrySchema.ts";
import { type AssistantEntry, AssistantEntrySchema } from "./entry/AssistantEntrySchema.ts";
import { type AttachmentEntry, AttachmentEntrySchema } from "./entry/AttachmentEntrySchema.ts";
import { BridgeSessionEntrySchema } from "./entry/BridgeSessionEntrySchema.ts";
import { CustomTitleEntrySchema } from "./entry/CustomTitleEntrySchema.ts";
import { FileHistorySnapshotEntrySchema } from "./entry/FileHIstorySnapshotEntrySchema.ts";
import { LastPromptEntrySchema } from "./entry/LastPromptEntrySchema.ts";
import { ModeEntrySchema } from "./entry/ModeEntrySchema.ts";
import { PermissionModeEntrySchema } from "./entry/PermissionModeEntrySchema.ts";
import { PrLinkEntrySchema } from "./entry/PrLinkEntrySchema.ts";
import { ProgressEntrySchema } from "./entry/ProgressEntrySchema.ts";
import { QueueOperationEntrySchema } from "./entry/QueueOperationEntrySchema.ts";
import { type SummaryEntry, SummaryEntrySchema } from "./entry/SummaryEntrySchema.ts";
import { type SystemEntry, SystemEntrySchema } from "./entry/SystemEntrySchema.ts";
import { type UserEntry, UserEntrySchema } from "./entry/UserEntrySchema.ts";

// Entry types a current Claude Code writes beside the ones above; the panel
// shows them only as raw JSON in debug mode, so only the type is checked.
export const MetadataEntrySchema = z.looseObject({
  type: z.enum([
    "api-request",
    "api-request-blob",
    "api-request-shape",
    "file-history-delta",
    "session-owner",
    "atis-latch",
    "tools-used",
    "cost-state",
    // Written beside every response once the todo tools are on (CLAUDE_CODE_ENABLE_TODO_TOOLS,
    // which the 0.4.0 agent sets): which responses a record lists. Not conversation.
    "data-flow-records",
  ]),
});

// Every entry type the panel knows, in the order the union tries them.
export const KnownConversationSchema = z.union([
  UserEntrySchema,
  AssistantEntrySchema,
  SummaryEntrySchema,
  SystemEntrySchema,
  FileHistorySnapshotEntrySchema,
  QueueOperationEntrySchema,
  ProgressEntrySchema,
  CustomTitleEntrySchema,
  AiTitleEntrySchema,
  AgentNameEntrySchema,
  AgentSettingEntrySchema,
  PermissionModeEntrySchema,
  ModeEntrySchema,
  PrLinkEntrySchema,
  LastPromptEntrySchema,
  BridgeSessionEntrySchema,
  AttachmentEntrySchema,
  MetadataEntrySchema,
]);

// The last arm keeps an entry type this file does not know (it renders as raw JSON).
export const ConversationSchema = z.union([
  KnownConversationSchema,
  z.looseObject({ type: z.string() }),
]);

export type KnownConversation = z.infer<typeof KnownConversationSchema>;
export type Conversation = z.infer<typeof ConversationSchema>;
export type { AssistantEntry, AttachmentEntry, SummaryEntry, SystemEntry, UserEntry };
