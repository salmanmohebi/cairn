/**
 * D3 "Has this been tried?": while someone types the title of a new idea, task, issue, result or step,
 * show up to 3 similar past items (rejected ideas, results that did not work, decisions, open
 * data issues, likely duplicates). It hides itself when nothing is close, so it costs nothing
 * when there is nothing to say. Same data as the MCP tool `similar_items`.
 *
 *   <SimilarItems projectSlug={slug} title={title} kind="idea" />
 *
 * Links open in a new tab, so the form keeps what was typed.
 */
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { useEffect, useState } from "react";
import { api } from "@/api/client";

export type SimilarKind = "idea" | "task" | "issue" | "result" | "decision" | "step";

export type SimilarItem = {
  type: string;
  id: string;
  title: string;
  url: string;
  status: string;
  why: string;
  score: number;
  /** a past "no": rejected, did not work, open data issue */
  warn: boolean;
};

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = window.setTimeout(() => setV(value), ms);
    return () => window.clearTimeout(t);
  }, [value, ms]);
  return v;
}

export function useSimilarItems(projectSlug: string, title: string, kind: SimilarKind, exclude?: string) {
  const q = useDebounced(title.trim(), 350);
  return useQuery({
    queryKey: ["similar", projectSlug, kind, q, exclude ?? ""],
    queryFn: ({ signal }) => api.get<SimilarItem[]>(`/projects/${projectSlug}/similar`, { title: q, kind, exclude, limit: 3 }, signal),
    enabled: !!projectSlug && q.length >= 6,
    staleTime: 30_000,
    placeholderData: keepPreviousData,
    retry: false,
  });
}

export function SimilarItems({
  projectSlug,
  title,
  kind,
  exclude,
  hideTypes,
  className,
}: {
  projectSlug: string;
  title: string;
  kind: SimilarKind;
  /** "type:id" of the item itself, when editing */
  exclude?: string;
  /** leave out types another part of the form already shows (the issue form lists issues) */
  hideTypes?: string[];
  className?: string;
}) {
  const { data } = useSimilarItems(projectSlug, title, kind, exclude);
  const items = (title.trim().length >= 6 ? (data ?? []) : []).filter((i) => !hideTypes?.includes(i.type));
  if (items.length === 0) return null;
  return (
    <section aria-label="Has this been tried?" className={clsx("rounded-control border border-line bg-subtle/60 px-3 py-2", className)}>
      <h2 className="text-meta font-medium text-muted">Has this been tried?</h2>
      <ul className="mt-1 space-y-1">
        {items.map((i) => (
          <li key={`${i.type}:${i.id}`} className="flex min-w-0 items-baseline gap-2 text-sm">
            <span className={clsx("inline-flex shrink-0 items-center gap-1 text-meta", i.warn ? "text-warn" : "text-muted")}>
              <span aria-hidden className={clsx("inline-block size-1.5 rounded-full", i.warn ? "bg-warn" : "bg-line-strong")} />
              {i.why}
            </span>
            <a href={i.url} target="_blank" rel="noopener noreferrer" className="min-w-0 truncate text-accent underline-offset-2 hover:underline" title={`${i.title} (opens in a new tab)`}>
              {i.title}
            </a>
          </li>
        ))}
      </ul>
    </section>
  );
}
