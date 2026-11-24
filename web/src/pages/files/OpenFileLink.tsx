import { FileCode2, TriangleAlert } from "lucide-react";
import { Link } from "react-router";
import { useIsGuest } from "@/api/core";
import { fileUrl, useFileOfEntity } from "@/api/files";

/**
 * "Open file" for an entity page (SPEC-V2 S.0.8): shows the item's file path and opens it in the
 * Files page (raw Markdown, edit source with validation, history). Shows a warning when the file
 * has a problem, and the file's "Extra properties" (front matter keys Cairn does not use). Renders nothing while loading, when the item has no file yet, or for a guest
 * (the raw file can name items a guest may not see, so the backend answers 404 to guests).
 *
 *   <OpenFileLink projectSlug={slug} targetType="idea" targetId={idea.id} />
 */
export function OpenFileLink({ projectSlug, targetType, targetId, showPath = true }: { projectSlug: string; targetType: string; targetId: string; showPath?: boolean }) {
  const isGuest = useIsGuest(projectSlug);
  const file = useFileOfEntity(projectSlug, isGuest ? "" : targetType, isGuest ? "" : targetId);
  if (isGuest || !file.data?.path) return null;
  const { path, problem } = file.data;
  const extra = Object.entries(file.data.extra ?? {}).filter(([, v]) => v !== null && v !== undefined && v !== "");
  return (
    <div className="space-y-1 text-xs">
      {showPath && (
        <Link to={fileUrl(projectSlug, path)} className="inline-flex max-w-full items-center gap-1.5 text-muted hover:text-fg" title="Open the Markdown file of this item">
          <FileCode2 size={14} className="shrink-0" aria-hidden />
          <span className="truncate font-mono">{path}</span>
        </Link>
      )}
      {problem && (
        <Link to={fileUrl(projectSlug, path)} className="flex items-start gap-1.5 text-warn hover:underline">
          <TriangleAlert size={14} className="mt-px shrink-0" aria-hidden />
          <span className="break-words">{problem}</span>
        </Link>
      )}
      {extra.length > 0 && (
        <div className="pt-2">
          <h3 className="mb-1 text-xs font-medium text-muted" title="Keys in the file that Cairn does not use. Edit them in the file.">
            Extra properties
          </h3>
          <dl className="space-y-0.5">
            {extra.map(([k, v]) => (
              <div key={k} className="flex items-start justify-between gap-3">
                <dt className="shrink-0 font-mono text-muted">{k}</dt>
                <dd className="min-w-0 break-words text-right text-fg">{showValue(v)}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}
    </div>
  );
}

/** A front matter value as short text: lists joined with commas, maps as JSON. */
function showValue(v: unknown): string {
  if (Array.isArray(v)) return v.map((x) => (typeof x === "object" && x !== null ? JSON.stringify(x) : String(x))).join(", ");
  if (typeof v === "object" && v !== null) return JSON.stringify(v);
  return String(v);
}

export default OpenFileLink;
