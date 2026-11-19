import { FileCode2, TriangleAlert } from "lucide-react";
import { Link } from "react-router";
import { useIsGuest } from "@/api/core";
import { fileUrl, useFileOfEntity } from "@/api/files";

/**
 * "Open file" for an entity page (SPEC-V2 S.0.8): shows the item's file path and opens it in the
 * Files page (raw Markdown, edit source with validation, history). Shows a warning when the file
 * has a problem. Renders nothing while loading, when the item has no file yet, or for a guest
 * (the raw file can name items a guest may not see, so the backend answers 404 to guests).
 *
 *   <OpenFileLink projectSlug={slug} targetType="idea" targetId={idea.id} />
 */
export function OpenFileLink({ projectSlug, targetType, targetId }: { projectSlug: string; targetType: string; targetId: string }) {
  const isGuest = useIsGuest(projectSlug);
  const file = useFileOfEntity(projectSlug, isGuest ? "" : targetType, isGuest ? "" : targetId);
  if (isGuest || !file.data?.path) return null;
  const { path, problem } = file.data;
  return (
    <div className="space-y-1 text-xs">
      <Link to={fileUrl(projectSlug, path)} className="inline-flex max-w-full items-center gap-1.5 text-muted hover:text-fg" title="Open the Markdown file of this item">
        <FileCode2 size={14} className="shrink-0" aria-hidden />
        <span className="truncate font-mono">{path}</span>
      </Link>
      {problem && (
        <Link to={fileUrl(projectSlug, path)} className="flex items-start gap-1.5 text-warn hover:underline">
          <TriangleAlert size={14} className="mt-px shrink-0" aria-hidden />
          <span className="break-words">{problem}</span>
        </Link>
      )}
    </div>
  );
}

export default OpenFileLink;
