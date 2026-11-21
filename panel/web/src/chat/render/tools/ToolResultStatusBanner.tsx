// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/toolVisualizers/ToolResultStatusBanner.tsx (MIT)
import { CircleCheck, CircleX } from "lucide-react";
import type { FC } from "react";
import { toneText } from "@/lib/tone";
import { cn } from "@/lib/utils";
import { Fold } from "../RawJson";
import { extractOutputInfo } from "./outputInfo";

const ERROR_COLLAPSE_THRESHOLD = 200;

type ToolResultStatusBannerProps = {
  output: unknown;
  showSuccess?: boolean;
};

const ErrorWord: FC = () => (
  <span className={cn("flex items-center gap-1 text-meta font-medium", toneText.bad)}>
    <CircleX aria-hidden="true" strokeWidth={1.75} className="size-3.5 shrink-0" />
    Error
  </span>
);

export const ToolResultStatusBanner: FC<ToolResultStatusBannerProps> = ({
  output,
  showSuccess = false,
}) => {
  if (output === undefined || output === null) return null;

  const { text, isError } = extractOutputInfo(output);

  if (!isError && !showSuccess) return null;

  if (isError && text !== null) {
    const isLong = text.length > ERROR_COLLAPSE_THRESHOLD;

    if (isLong) {
      return (
        <Fold summary={<ErrorWord />}>
          {() => (
            <pre className="max-h-48 overflow-y-auto whitespace-pre-wrap break-words font-mono text-meta">
              {text}
            </pre>
          )}
        </Fold>
      );
    }

    return (
      <div className="flex flex-col gap-1">
        <ErrorWord />
        <pre className="whitespace-pre-wrap break-words font-mono text-meta">{text}</pre>
      </div>
    );
  }

  if (isError) {
    return <ErrorWord />;
  }

  if (showSuccess) {
    return (
      <div className="flex items-start gap-1">
        <CircleCheck aria-hidden="true" strokeWidth={1.75} className={cn("mt-0.5 size-3.5 shrink-0", toneText.good)} />
        {text !== null ? (
          <pre className="max-h-24 overflow-y-auto whitespace-pre-wrap break-words font-mono text-meta text-muted-foreground">
            {text}
          </pre>
        ) : (
          <span className="text-meta text-muted-foreground">Success</span>
        )}
      </div>
    );
  }

  return null;
};
