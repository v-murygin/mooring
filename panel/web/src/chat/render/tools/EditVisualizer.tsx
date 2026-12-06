// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/EditVisualizer.tsx (MIT)
import { FilePen } from "lucide-react";
import { toneText, toneTint } from "@/lib/tone";
import { cn } from "@/lib/utils";
import type { ToolOutput } from "../../items";
import { Clamp } from "../RawJson";
import { codeMonoClass } from "./constants";
import { ToolResultStatusBanner } from "./ToolResultStatusBanner";
import type { ToolVisualizerComponent } from "./types";

type Patch = { oldStart: number; newStart: number; lines: string[] };

type DiffLine = {
  type: "added" | "deleted" | "unchanged";
  oldLineNumber?: number;
  newLineNumber?: number;
  content: string;
};

type DiffHunk = { oldStart: number; newStart: number; lines: DiffLine[] };

const convertPatchToHunks = (patches: Patch[]): DiffHunk[] => {
  return patches.map((patch) => {
    let oldLine = patch.oldStart;
    let newLine = patch.newStart;

    const lines: DiffLine[] = patch.lines.map((line) => {
      const prefix = line[0];
      const content = line.slice(1);

      if (prefix === "-") {
        const result: DiffLine = { type: "deleted", oldLineNumber: oldLine, content };
        oldLine++;
        return result;
      }
      if (prefix === "+") {
        const result: DiffLine = { type: "added", newLineNumber: newLine, content };
        newLine++;
        return result;
      }
      const result: DiffLine = { type: "unchanged", oldLineNumber: oldLine, newLineNumber: newLine, content };
      oldLine++;
      newLine++;
      return result;
    });

    return { oldStart: patch.oldStart, newStart: patch.newStart, lines };
  });
};

// A change as one hunk: its old lines removed, its new ones added. An empty side
// (a new file's old text) has no lines.
const patchFromChange = (oldStr: string, newStr: string): Patch => {
  const split = (text: string) => (text === "" ? [] : text.split("\n"));
  return {
    oldStart: 1,
    newStart: 1,
    lines: [...split(oldStr).map((line) => `-${line}`), ...split(newStr).map((line) => `+${line}`)],
  };
};

const HUNK = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/;

// Unified diff text as hunks. The lines before the first hunk header (the file
// headers) and the "\ No newline at end of file" notes are no lines of the file.
const patchesFromDiff = (diff: string): Patch[] => {
  const patches: Patch[] = [];
  for (const line of diff.split("\n")) {
    const hunk = HUNK.exec(line);
    if (hunk) {
      patches.push({ oldStart: Number(hunk[1]), newStart: Number(hunk[2]), lines: [] });
      continue;
    }
    const current = patches.at(-1);
    if (current && /^[-+ ]/.test(line)) current.lines.push(line);
  }
  return patches;
};

const SIGN: Record<DiffLine["type"], string> = { added: "+", deleted: "-", unchanged: " " };
const WORD: Record<DiffLine["type"], string> = { added: "added", deleted: "removed", unchanged: "" };
const TINT: Record<DiffLine["type"], string> = {
  added: toneTint.good,
  deleted: toneTint.bad,
  unchanged: "",
};
const SIGN_TONE: Record<DiffLine["type"], string> = {
  added: toneText.good,
  deleted: toneText.bad,
  unchanged: "",
};

/** A path cut in the middle: the folders give way first, so the file's own
 *  name stays whole. The full path is the title. */
export const MiddlePath = ({ path }: { path: string }) => {
  const slash = path.lastIndexOf("/");
  return (
    <span title={path} translate="no" className={cn(codeMonoClass, "flex min-w-0 text-meta")}>
      {slash > 0 && <span className="min-w-0 truncate text-muted-foreground">{path.slice(0, slash + 1)}</span>}
      <span className="shrink-0">{path.slice(slash + 1)}</span>
    </span>
  );
};

// The diff is drawn without a fill of its own: a line tint sits on the page
// or the card, never on a well.
const renderDiff = (filename: string, patches: Patch[], output: ToolOutput | undefined) => {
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
    <div className="flex min-w-0 flex-col gap-2">
      <div className="overflow-hidden rounded-md border border-border">
        <div className="flex min-h-9 items-center gap-2 border-b border-border px-3">
          <FilePen aria-hidden="true" strokeWidth={1.75} className="size-3.5 shrink-0 text-muted-foreground" />
          <MiddlePath path={filename} />
          <span className="num ml-auto flex shrink-0 gap-2 text-meta font-medium">
            <span className={toneText.good}>+{linesAdded}</span>
            <span className={toneText.bad}>-{linesDeleted}</span>
          </span>
        </div>
        <Clamp max="max-h-[420px]">
          <div className={cn(codeMonoClass, "overflow-x-auto py-1 text-meta")}>
            {hunks.map((hunk, hunkIndex) => (
              <div key={hunkIndex} className="min-w-max">
                {hunk.lines.map((line, index) => (
                  <div key={index} className={cn("flex whitespace-pre", TINT[line.type])}>
                    <span className="num w-9 shrink-0 select-none pr-1 text-right text-muted-foreground">
                      {line.oldLineNumber}
                    </span>
                    <span className="num w-9 shrink-0 select-none pr-1 text-right text-muted-foreground">
                      {line.newLineNumber}
                    </span>
                    <span aria-hidden="true" className={cn("w-5 shrink-0 select-none text-center", SIGN_TONE[line.type])}>
                      {SIGN[line.type]}
                    </span>
                    {WORD[line.type] ? <span className="sr-only">{WORD[line.type]}: </span> : null}
                    <span className="pr-3">{line.content}</span>
                  </div>
                ))}
              </div>
            ))}
          </div>
        </Clamp>
      </div>
      <ToolResultStatusBanner output={output} showSuccess />
    </div>
  );
};

/** An edit's `detail`: unified diff text when the agent gives one, else its changes, each
 *  drawn as its old lines removed and its new ones added. */
export const EditVisualizer: ToolVisualizerComponent = ({ item }) => {
  const detail = item.detail;
  const path = detail?.path;
  if (typeof path !== "string") return null;

  if (typeof detail?.diff === "string") return renderDiff(path, patchesFromDiff(detail.diff), item.output);
  if (Array.isArray(detail?.changes) && detail.changes.length > 0) {
    return renderDiff(path, detail.changes.map((change) => patchFromChange(change.old, change.new)), item.output);
  }

  return (
    <div className="flex min-w-0 flex-col gap-2">
      <MiddlePath path={path} />
      {!item.output && item.status === "running" && (
        <div className="text-meta text-muted-foreground">Applying edit...</div>
      )}
      <ToolResultStatusBanner output={item.output} showSuccess />
    </div>
  );
};
