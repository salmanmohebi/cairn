/**
 * Follow / unfollow an entity, or the whole project when no target is given (module J owns this file).
 * Props: { projectSlug, targetType?, targetId? }. API: GET/POST /api/projects/{slug}/follows.
 * TODO(module J): implement.
 */
export type FollowButtonProps = { projectSlug: string; targetType?: string; targetId?: string; className?: string };

export function FollowButton(_props: FollowButtonProps) {
  return null;
}
