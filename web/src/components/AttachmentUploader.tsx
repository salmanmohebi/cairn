/**
 * Attachments of an entity: list (thumbnails, captions) and upload (module J owns this file).
 * Props: { projectSlug, targetType, targetId }. API: /api/projects/{slug}/attachments (multipart).
 * TODO(module J): implement (use useAttachments from "@/api/core" and api.upload).
 */
export type AttachmentUploaderProps = { projectSlug: string; targetType: string; targetId: string; className?: string };

export function AttachmentUploader(_props: AttachmentUploaderProps) {
  return null;
}
