// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/ReadVisualizer.tsx (MIT)
import { z } from "zod";
import { CodeBlock } from "../Markdown";
import { codeMonoClass } from "./constants";
import type { ToolVisualizerComponent } from "./types";

const inputSchema = z.looseObject({
  file_path: z.string(),
});

const parseCatNOutput = (raw: string): { startLine: number; code: string } | null => {
  const lines = raw.split("\n");
  const parsed: { lineNumber: number; content: string }[] = [];

  for (const line of lines) {
    // cat -n format: spaces + line number + tab + content
    const match = /^\s*(\d+)\t(.*)$/.exec(line);
    if (match && match[1] !== undefined && match[2] !== undefined) {
      parsed.push({
        lineNumber: Number.parseInt(match[1], 10),
        content: match[2],
      });
    }
  }

  const first = parsed[0];
  if (!first) return null;

  const startLine = first.lineNumber;
  const code = parsed.map((p) => p.content).join("\n");
  return { startLine, code };
};

const toolResultStringSchema = z.looseObject({
  content: z.string(),
});

const toolResultArraySchema = z.looseObject({
  content: z.array(z.looseObject({ type: z.literal("text"), text: z.string() })),
});

const extractResultText = (output: unknown): string | null => {
  if (output === undefined || output === null) return null;

  const stringResult = toolResultStringSchema.safeParse(output);
  if (stringResult.success) return stringResult.data.content;

  const arrayResult = toolResultArraySchema.safeParse(output);
  if (arrayResult.success) {
    const firstItem = arrayResult.data.content[0];
    if (firstItem) return firstItem.text;
  }

  return null;
};

// A file's extension -> one of the fence names Markdown.tsx registers.
const LANGUAGE_BY_EXTENSION: Record<string, string> = {
  ts: "ts", mts: "ts", cts: "ts", tsx: "tsx", js: "js", mjs: "js", cjs: "js", jsx: "jsx",
  json: "json", jsonl: "json", py: "python", sh: "bash", bash: "bash", zsh: "bash",
  swift: "swift", sql: "sql", diff: "diff", patch: "diff", yml: "yaml", yaml: "yaml",
  md: "markdown", markdown: "markdown",
};

const detectLanguage = (filePath: string): string | undefined => {
  const extension = filePath.split(".").pop()?.toLowerCase() ?? "";
  return LANGUAGE_BY_EXTENSION[extension];
};

export const ReadVisualizer: ToolVisualizerComponent = ({ input, output }) => {
  const parsedInput = inputSchema.safeParse(input);
  if (!parsedInput.success) return null;

  const resultText = extractResultText(output);
  if (resultText === null) {
    return (
      <div className="space-y-1 rounded-md border border-border p-2 text-meta">
        <div className={`${codeMonoClass} break-all`}>{parsedInput.data.file_path}</div>
        {output === undefined && <div className="text-muted-foreground">Reading file...</div>}
      </div>
    );
  }

  const parsed = parseCatNOutput(resultText);
  if (!parsed) return null;

  return (
    <div className="space-y-1">
      <div className={`${codeMonoClass} break-all text-meta`}>{parsedInput.data.file_path}</div>
      <CodeBlock
        code={parsed.code}
        language={detectLanguage(parsedInput.data.file_path)}
        startingLineNumber={parsed.startLine}
      />
    </div>
  );
};
