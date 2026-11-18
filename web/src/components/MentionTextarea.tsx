/**
 * Textarea with @mention autocomplete of project members (module J owns this file).
 * Props: all <textarea> props (plus label/hint/error of Textarea) and projectSlug.
 * TODO(module J): autocomplete from GET /api/projects/{slug}/members.
 */
import { forwardRef } from "react";
import { Textarea, type TextareaProps } from "./Textarea";

export type MentionTextareaProps = TextareaProps & { projectSlug: string };

export const MentionTextarea = forwardRef<HTMLTextAreaElement, MentionTextareaProps>(function MentionTextarea({ projectSlug: _projectSlug, ...rest }, ref) {
  return <Textarea ref={ref} {...rest} />;
});
