import { Markdown } from "./Markdown";

/**
 * DocumentView (module N): Google-Docs-like reading of a Markdown text with comments in the
 * right margin (SPEC-V2 N). Used for docs, meeting notes, Start here, idea/decision/issue/result
 * bodies (read mode), discussion first posts, project-folder files and the shared view.
 *
 * Props contract (fixed; other modules rely on it):
 * - projectSlug: the project
 * - markdown: the text to show
 * - target: what the comments are on: an entity ({ type, id } with the real id) or a file of
 *   the project folder ({ path }). No target = no comments.
 * - editable: the viewer may edit (Edit button, task-list toggles, accept suggestions)
 * - onEdit: save a new full Markdown text (the caller does the write, with its own concurrency)
 * - comments: show margin comments (default true when a target is given)
 * - shareToken: render inside a share link (/s/<token>): use the share API, links to items that
 *   are not shared show as "private item"
 *
 * Foundation stub: renders the Markdown only.
 */
export type DocumentTarget = { type: string; id: string } | { path: string };

export type DocumentViewProps = {
  projectSlug: string;
  markdown: string;
  target?: DocumentTarget;
  editable?: boolean;
  onEdit?: (markdown: string) => void | Promise<unknown>;
  comments?: boolean;
  shareToken?: string;
  className?: string;
};

export function DocumentView({ projectSlug, markdown, className }: DocumentViewProps) {
  return <Markdown projectSlug={projectSlug} className={className}>{markdown}</Markdown>;
}
