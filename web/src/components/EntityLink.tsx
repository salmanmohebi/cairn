import clsx from "clsx";
import { Link } from "react-router";
import { ENTITY_LABELS, useEntity, type EntityType } from "@/api/core";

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
  const typeLabel = ENTITY_LABELS[type as EntityType] ?? type;
  const missing = isError || data?.found === false;
  if (!data || missing || !data.url) {
    return (
      <span className={clsx("text-muted", missing && "line-through", className)} title={missing ? "Not found" : undefined}>
        {label ?? `${type}:${id}`}
      </span>
    );
  }
  return (
    <Link to={data.url} className={clsx("font-medium text-accent hover:underline", className)} title={`${typeLabel}: ${data.title}`}>
      {showType && <span className="text-muted font-normal">{typeLabel}: </span>}
      {label ?? data.title}
    </Link>
  );
}
