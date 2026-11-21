// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/EditVisualizer.tsx (MIT)
import { z } from "zod";
import { toneTint } from "@/lib/tone";
import { cn } from "@/lib/utils";
import { codeMonoClass } from "./constants";
import { ToolResultStatusBanner } from "./ToolResultStatusBanner";
import type { ToolVisualizerComponent } from "./types";

const inputSchema = z.looseObject({
  file_path: z.string(),
  old_string: z.string().optional(),
  new_string: z.string().optional(),
});

const structuredPatchSchema = z.array(
  z.looseObject({
    oldStart: z.number(),
    oldLines: z.number(),
    newStart: z.number(),
    newLines: z.number(),
    lines: z.array(z.string()),
  }),
);

const toolUseResultSchema = z.looseObject({
  filePath: z.string(),
  structuredPatch: structuredPatchSchema,
});

type DiffLine = {
  type: "added" | "deleted" | "unchanged";
  oldLineNumber?: number;
  newLineNumber?: number;
  content: string;
};

type DiffHunk = { oldStart: number; newStart: number; lines: DiffLine[] };

const convertPatchToHunks = (patches: z.infer<typeof structuredPatchSchema>): DiffHunk[] => {
  return patches.map((patch) => {
    let oldLine = patch.oldStart;
    let newLine = patch.newStart;

    const lines: DiffLine[] = patch.lines.map((line) => {
      const prefix = line[0];
      const content = line.slice(1);

      if (prefix === "-") {
        const result: DiffLine = {
          type: "deleted",
          oldLineNumber: oldLine,
          content,
        };
        oldLine++;
        return result;
      }
      if (prefix === "+") {
        const result: DiffLine = {
          type: "added",
          newLineNumber: newLine,
          content,
        };
        newLine++;
        return result;
      }
      const result: DiffLine = {
        type: "unchanged",
        oldLineNumber: oldLine,
        newLineNumber: newLine,
        content,
      };
      oldLine++;
      newLine++;
      return result;
    });

    return {
      oldStart: patch.oldStart,
      newStart: patch.newStart,
      lines,
    };
  });
};

// Build a structured patch from old_string/new_string (for permission request previews)
const buildPatchFromStrings = (
  oldStr: string,
  newStr: string,
): z.infer<typeof structuredPatchSchema> => {
  const oldLines = oldStr.split("\n");
  const newLines = newStr.split("\n");
  return [
    {
      oldStart: 1,
      oldLines: oldLines.length,
      newStart: 1,
      newLines: newLines.length,
      lines: [...oldLines.map((line) => `-${line}`), ...newLines.map((line) => `+${line}`)],
    },
  ];
};

const SIGN: Record<DiffLine["type"], string> = { added: "+", deleted: "-", unchanged: " " };
const WORD: Record<DiffLine["type"], string> = { added: "added", deleted: "removed", unchanged: "" };
const TINT: Record<DiffLine["type"], string> = {
  added: toneTint.good,
  deleted: toneTint.bad,
  unchanged: "",
};

// The diff is drawn without a fill of its own: a line tint sits on the card,
// never on a well.
const renderDiff = (
  filename: string,
  patches: z.infer<typeof structuredPatchSchema>,
  output: unknown,
) => {
  const hunks = convertPatchToHunks(patches);
  let linesAdded = 0;
  let linesDeleted = 0;
  for (const hunk of hunks) {
    for (const line of hunk.lines) {
      if (line.type === "added") linesAdded++;
      if (line.type === "deleted") linesDeleted++;
    }
  }

  return (
    <div className="space-y-2">
      <div className="overflow-hidden rounded-md border border-border">
        <div className={cn(codeMonoClass, "flex flex-wrap gap-x-3 border-b border-border px-2 py-1 text-meta")}>
          <span className="min-w-0 break-all">{filename}</span>
          <span className="tabular-nums text-muted-foreground">
            +{linesAdded} -{linesDeleted}
          </span>
        </div>
        <div className={cn(codeMonoClass, "max-h-96 overflow-auto text-meta")}>
          {hunks.map((hunk) => (
            <div key={`${hunk.oldStart}:${hunk.newStart}`} className="min-w-max">
              {hunk.lines.map((line, index) => (
                <div key={index} className={cn("flex whitespace-pre", TINT[line.type])}>
                  <span className="w-10 shrink-0 select-none px-1 text-right tabular-nums text-muted-foreground">
                    {line.newLineNumber ?? line.oldLineNumber}
                  </span>
                  <span aria-hidden="true" className="w-4 shrink-0 select-none text-center">
                    {SIGN[line.type]}
                  </span>
                  {WORD[line.type] ? <span className="sr-only">{WORD[line.type]}: </span> : null}
                  <span className="pr-2">{line.content}</span>
                </div>
              ))}
            </div>
          ))}
        </div>
      </div>
      <ToolResultStatusBanner output={output} showSuccess />
    </div>
  );
};

export const EditVisualizer: ToolVisualizerComponent = ({ input, output, toolUseResult }) => {
  const parsedInput = inputSchema.safeParse(input);
  if (!parsedInput.success) return null;

  // Prefer toolUseResult (has full structured patch with context lines)
  const parsedResult = toolUseResultSchema.safeParse(toolUseResult);
  if (parsedResult.success) {
    return renderDiff(parsedResult.data.filePath, parsedResult.data.structuredPatch, output);
  }

  // Fallback: build diff from old_string/new_string in input (permission request preview)
  const { old_string: oldStr, new_string: newStr } = parsedInput.data;
  if (oldStr !== undefined && newStr !== undefined) {
    return renderDiff(parsedInput.data.file_path, buildPatchFromStrings(oldStr, newStr), output);
  }

  // No diff data available - show loading state
  return (
    <div className="space-y-2 rounded-md border border-border p-2">
      <div className={cn(codeMonoClass, "break-all text-meta")}>{parsedInput.data.file_path}</div>
      {toolUseResult === undefined && (
        <div className="text-meta text-muted-foreground">Applying edit...</div>
      )}
      <ToolResultStatusBanner output={output} showSuccess />
    </div>
  );
};
