// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/SummaryConversationContent.tsx (MIT)
import { Archive } from "lucide-react";
import type { FC } from "react";
import { Fold } from "./RawJson";

export const SummaryConversationContent: FC<{ text: string }> = ({ text }) => {
  return (
    <Fold icon={Archive} summary={<span className="text-meta font-medium text-muted-foreground">Summarized</span>}>
      {() => (
        <pre className="max-h-96 overflow-auto whitespace-pre-wrap break-words rounded-md bg-well p-3 font-sans text-meta">
          {text}
        </pre>
      )}
    </Fold>
  );
};
