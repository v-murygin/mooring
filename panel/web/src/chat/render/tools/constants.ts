// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/constants.ts (MIT)

// The panel's mono face (tailwind.config.js): JetBrains Mono, self-hosted.
export const codeMonoClass = "font-mono";

// CSI sequences (colours, cursor moves) and OSC sequences (titles, links).
// Matching the escape character is the point of this pattern.
const ANSI = new RegExp(
  // oxlint-disable-next-line no-control-regex
  "\\u001b\\[[0-9;?]*[ -/]*[@-~]|\\u001b\\][^\\u0007\\u001b]*(?:\\u0007|\\u001b\\\\)",
  "g",
);

/** Terminal output without its escape sequences. */
export const stripAnsi = (text: string): string => text.replace(ANSI, "");
