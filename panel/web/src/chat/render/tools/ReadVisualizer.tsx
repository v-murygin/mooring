// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/ReadVisualizer.tsx (MIT)
import { type FC, useState } from "react";
import { Button } from "@/components/ui/button";
import { CodeBlock } from "../Markdown";
import { MiddlePath } from "./EditVisualizer";
import { ToolResultStatusBanner } from "./ToolResultStatusBanner";
import type { ToolVisualizerComponent } from "./types";

// Numbered lines (`cat -n`: spaces, the line number, a tab, the line) as the first
// line's number and the code; null for text that is not numbered.
const parseNumbered = (raw: string): { startLine: number; code: string } | null => {
  const parsed: { lineNumber: number; content: string }[] = [];

  for (const line of raw.split("\n")) {
    const match = /^\s*(\d+)\t(.*)$/.exec(line);
    if (match && match[1] !== undefined && match[2] !== undefined) {
      parsed.push({ lineNumber: Number.parseInt(match[1], 10), content: match[2] });
    }
  }

  const first = parsed[0];
  if (!first) return null;
  return { startLine: first.lineNumber, code: parsed.map((p) => p.content).join("\n") };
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

const SHOWN_LINES = 12;

/** The file's first twelve lines, then "Show all". */
const ReadBody: FC<{ path: string; startLine: number; code: string }> = ({ path, startLine, code }) => {
  const [all, setAll] = useState(false);
  const lines = code.split("\n");
  const cut = !all && lines.length > SHOWN_LINES;
  const endLine = startLine + lines.length - 1;
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <CodeBlock
        code={cut ? lines.slice(0, SHOWN_LINES).join("\n") : code}
        language={detectLanguage(path)}
        startingLineNumber={startLine}
        label={
          <span className="flex min-w-0 items-center gap-2">
            <MiddlePath path={path} />
            <span className="num shrink-0">
              lines {startLine}-{endLine}
            </span>
          </span>
        }
      />
      {cut && (
        <Button type="button" variant="ghost" size="sm" className="self-start" onClick={() => setAll(true)}>
          Show all
        </Button>
      )}
    </div>
  );
};

/** A read's file as code from its first line; text that is not numbered lines counts
 *  from line 1. */
export const ReadVisualizer: ToolVisualizerComponent = ({ item }) => {
  const path = item.detail?.path;
  if (typeof path !== "string") return null;
  const output = item.output;

  if (!output || output.is_error || output.text === "") {
    return (
      <div className="flex min-w-0 flex-col gap-1 text-meta">
        <MiddlePath path={path} />
        {!output && item.status === "running" && <div className="text-muted-foreground">Reading file...</div>}
        <ToolResultStatusBanner output={output} />
      </div>
    );
  }

  const parsed = parseNumbered(output.text) ?? { startLine: 1, code: output.text };
  return <ReadBody path={path} startLine={parsed.startLine} code={parsed.code} />;
};
