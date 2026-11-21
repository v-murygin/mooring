// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/ToolResultStatusBanner.tsx (MIT)
// The text and error flag of a tool result, shared by the result banner and the Task card.
import { z } from "zod";

const outputStringSchema = z.looseObject({
  content: z.string(),
  is_error: z.boolean().optional(),
});

const outputContentItemSchema = z.union([
  z.looseObject({ type: z.literal("text"), text: z.string() }),
  z.looseObject({ type: z.string() }),
]);

const outputArraySchema = z.looseObject({
  content: z.array(outputContentItemSchema),
  is_error: z.boolean().optional(),
});

const textContentSchema = z.looseObject({ type: z.literal("text"), text: z.string() });

const isErrorSchema = z.looseObject({
  is_error: z.literal(true),
});

export const extractOutputInfo = (output: unknown): { text: string | null; isError: boolean } => {
  if (output === undefined || output === null) return { text: null, isError: false };

  const isError = isErrorSchema.safeParse(output).success;

  const stringResult = outputStringSchema.safeParse(output);
  if (stringResult.success) {
    return { text: stringResult.data.content, isError };
  }

  const arrayResult = outputArraySchema.safeParse(output);
  if (arrayResult.success) {
    const texts: string[] = [];
    for (const item of arrayResult.data.content) {
      const textItem = textContentSchema.safeParse(item);
      if (textItem.success) {
        texts.push(textItem.data.text);
      }
    }
    if (texts.length > 0) return { text: texts.join("\n"), isError };
  }

  return { text: null, isError };
};
