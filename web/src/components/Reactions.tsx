/**
 * Reactions bar for any entity (module J owns this file; keep the props contract).
 * Props: { projectSlug, targetType, targetId }. API: GET/POST /api/projects/{slug}/reactions.
 * TODO(module J): show counts per kind (like, idea, question, agree, disagree, celebrate), toggle.
 */
export type ReactionsProps = { projectSlug: string; targetType: string; targetId: string; className?: string };

export function Reactions(_props: ReactionsProps) {
  return null;
}
