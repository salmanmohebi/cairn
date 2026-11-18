/**
 * Fixed props of the v2 slot components (foundation owns this file).
 * EntityPageShell renders every entity slot with { projectSlug, targetType, targetId }.
 */
export type EntitySlotProps = {
  projectSlug: string;
  /** entity type, e.g. "issue", "doc", "finding" */
  targetType: string;
  /** the real entity id (not the number) */
  targetId: string;
};
