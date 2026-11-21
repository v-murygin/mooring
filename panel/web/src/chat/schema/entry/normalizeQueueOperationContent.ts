// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/lib/conversation-schema/entry/normalizeQueueOperationContent.ts (MIT)
import type { QueueOperationEntry } from "./QueueOperationEntrySchema.ts";

type EnqueueContent = Extract<QueueOperationEntry, { operation: "enqueue" }>["content"];

/**
 * Normalizes queue operation content to a string for display.
 * Handles both legacy string format and new array format.
 *
 * @param content - Queue operation content (string or array)
 * @returns Normalized string representation
 */
export const normalizeQueueOperationContent = (content: EnqueueContent): string => {
  if (content === undefined) {
    return "";
  }

  // Legacy format: string
  if (typeof content === "string") {
    return content;
  }

  // New format: array of content items
  return content
    .map((item) => {
      // Plain string in array
      if (typeof item === "string") {
        return item;
      }

      // Discriminate by type field
      if (item.type === "text" && "text" in item && typeof item.text === "string") {
        return item.text;
      }

      if (item.type === "image") {
        return "[Image]";
      }

      if (item.type === "document") {
        return "[Document]";
      }

      if (item.type === "tool_result") {
        return "[Tool Result]";
      }

      // A block type the schema does not know
      return `[${item.type}]`;
    })
    .join("\n");
};
