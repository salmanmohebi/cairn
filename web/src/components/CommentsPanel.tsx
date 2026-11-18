/**
 * Comments on any entity (module C owns this file; keep the props contract).
 * Props: { projectSlug, targetType, targetId }.
 * TODO(module C): list threads of comments, add, reply, resolve; anchored comments for docs.
 */
export type CommentsPanelProps = { projectSlug: string; targetType: string; targetId: string };

export function CommentsPanel(_props: CommentsPanelProps) {
  return null;
}
