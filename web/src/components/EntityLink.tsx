import clsx from "clsx";
import { Link } from "react-router";
import { ENTITY_LABELS, useEntity } from "@/api/core";

/**
 * The name people see for an entity type (B4: one vocabulary). Use it wherever a type is shown:
 * search, inbox, following, the command palette, chips. finding -> "Result", thread ->
 * "Question", post -> "Reply", note -> "Sticky note", pointer -> "Data file",
 * location -> "Data location". Unknown types come back with "_" as spaces.
 */
const TYPE_LABELS: Record<string, string> = {
  ...ENTITY_LABELS,
  finding: "Result",
  thread: "Question",
  post: "Reply",
  note: "Sticky note",
  pointer: "Data file",
  location: "Data location",
  issue: "Data issue",
  presentation: "Presentation",
};
export function typeLabel(type: string): string {
  return TYPE_LABELS[type] ?? type.replace(/_/g, " ");
}

export type EntityLinkProps = {
  projectSlug: string;
  type: string;
  /** id, or a per-project number ("12"), a slug, or a doc title */
  id: string;
  /** text to show instead of the resolved title */
  label?: string;
  /** prefix the title with the type, e.g. "Dataset: ERA5" */
  showType?: boolean;
  className?: string;
};

/** Resolves a ref with /entities/{type}/{id} and links to its page. Shows "type:id" while loading or if missing. */
export function EntityLink({ projectSlug, type, id, label, showType, className }: EntityLinkProps) {
  const { data, isError } = useEntity(projectSlug, type, id);
  const label_ = typeLabel(type);
  const missing = isError || data?.found === false;
  if (!data || missing || !data.url) {
    return (
      <span className={clsx("text-muted", missing && "line-through", className)} title={missing ? "Not found" : undefined}>
        {label ?? `${type}:${id}`}
      </span>
    );
  }
  return (
    <Link to={data.url} className={clsx("font-medium text-accent hover:underline", className)} title={`${label_}: ${data.title}`}>
      {showType && <span className="text-muted font-normal">{label_}: </span>}
      {label ?? data.title}
    </Link>
  );
}
