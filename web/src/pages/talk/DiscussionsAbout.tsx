/**
 * "Discussions about this" for the side column of every entity page (module J owns this file).
 * Props: { projectSlug, targetType, targetId }. Rendered by EntityPageShell.
 * TODO(module J): list threads with this target, and a "Start a discussion" button.
 */
export type DiscussionsAboutProps = { projectSlug: string; targetType: string; targetId: string };

export function DiscussionsAbout(_props: DiscussionsAboutProps) {
  return null;
}
