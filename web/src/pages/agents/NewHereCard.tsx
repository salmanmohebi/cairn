/**
 * 0.2.0 "New here?" card on the project Home: the newcomer primer (GET /briefing?detail=primer,
 * the same data as MCP briefing(primer=true)). Shown to a member who has done nothing in the
 * project yet (joining does not count) until they close it; then never again in this browser.
 */
import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { api } from "@/api/client";
import { useMe, useProject } from "@/api/core";
import { LiteSection } from "@/layout/LiteParts";

type PrimerItem = { path: string; url: string; ref?: string; title?: string; line?: string; severity?: string; group?: string; metric?: string | null };
export type Primer = {
  project: { slug: string; name: string };
  new_here: boolean;
  start_here: { text: string; path: string } | null;
  decisions: PrimerItem[];
  datasets: PrimerItem[];
  best_runs: PrimerItem[];
  open_issues: PrimerItem[];
  open_issues_total: number;
  last_7_days: { changes: number; actors: number; recent: { summary: string; by: string; at: string }[] };
  lines: string[];
  text: string;
};

const KEY = (slug: string) => `cairn:new-here-closed:${slug}`;

function closedBefore(slug: string): boolean {
  try {
    return localStorage.getItem(KEY(slug)) === "1";
  } catch {
    return false;
  }
}

export function usePrimer(slug: string, enabled = true) {
  return useQuery({
    queryKey: ["project", slug, "primer"],
    queryFn: () => api.get<Primer>(`/projects/${slug}/briefing`, { detail: "primer" }),
    enabled: !!slug && enabled,
    staleTime: 300_000,
  });
}

/** Mount on Home: `<NewHereCard slug={slug} />`. Renders nothing for old hands and visitors. */
export function NewHereCard({ slug }: { slug: string }) {
  const me = useMe();
  const { data: project } = useProject(slug);
  const [closed, setClosed] = useState(() => closedBefore(slug));
  const member = !!me.data?.user && !me.data?.agent && !!project?.my_role;
  const primer = usePrimer(slug, member && !closed);
  const p = primer.data;
  if (closed || !member || !p || !p.new_here) return null;

  const close = () => {
    try {
      localStorage.setItem(KEY(slug), "1");
    } catch {
      /* private window: closes for this visit only */
    }
    setClosed(true);
  };
  const recent = p.last_7_days;

  return (
    <LiteSection
      id="new-here"
      title="New here?"
      action={
        <button type="button" onClick={close} className="inline-flex items-center gap-1 text-sm text-muted hover:text-accent" aria-label="Close “New here?”">
          <X size={14} aria-hidden /> Close
        </button>
      }
    >
      <div className="rounded-card border border-line bg-surface p-4">
        <p className="text-meta text-muted">The project in a few lines. Your agent gets the same text in its first briefing.</p>
        {p.start_here && <p className="mt-2 text-sm text-fg">{p.start_here.text}</p>}
        <div className="mt-3 grid gap-x-6 gap-y-4 sm:grid-cols-2">
          <PrimerList title="Key decisions" items={p.decisions} />
          <PrimerList title="Data in use" items={p.datasets} />
          {p.best_runs.length > 0 && (
            <div className="min-w-0">
              <h3 className="text-meta font-semibold uppercase tracking-wide text-muted">Best run per group</h3>
              <ul className="mt-1 space-y-1">
                {p.best_runs.map((r) => (
                  <li key={r.path} className="min-w-0 truncate text-sm">
                    <span className="text-muted">{r.group}: </span>
                    <Link to={r.path} className="text-fg hover:text-accent hover:underline">
                      {r.title}
                    </Link>
                    {r.metric && <span className="text-meta text-muted"> · {r.metric}</span>}
                  </li>
                ))}
              </ul>
            </div>
          )}
          <PrimerList
            title={`Open issues${p.open_issues_total ? ` (${p.open_issues_total})` : ""}`}
            items={p.open_issues}
            empty="No open issues."
            more={p.open_issues_total > p.open_issues.length ? { to: `/p/${slug}/issues`, label: "All open issues" } : undefined}
          />
        </div>
        <p className="mt-4 border-t border-line pt-3 text-sm text-muted">
          {recent.changes === 0 ? (
            "No changes in the last 7 days."
          ) : (
            <>
              Last 7 days: {recent.changes} {recent.changes === 1 ? "change" : "changes"} by {recent.actors} {recent.actors === 1 ? "person or agent" : "people and agents"}.{" "}
              <Link to={`/p/${slug}/timeline`} className="text-accent hover:underline">
                See the log
              </Link>
            </>
          )}
        </p>
      </div>
    </LiteSection>
  );
}

function PrimerList({ title, items, empty, more }: { title: string; items: PrimerItem[]; empty?: string; more?: { to: string; label: string } }) {
  if (items.length === 0 && !empty) return null;
  return (
    <div className="min-w-0">
      <h3 className="text-meta font-semibold uppercase tracking-wide text-muted">{title}</h3>
      {items.length === 0 ? (
        <p className="mt-1 text-sm text-muted">{empty}</p>
      ) : (
        <ul className="mt-1 space-y-1">
          {items.map((it) => (
            <li key={it.path} className="min-w-0 text-sm">
              <Link to={it.path} className="block truncate text-fg hover:text-accent hover:underline" title={it.line || it.title}>
                {it.severity && <span className="text-muted">[{it.severity}] </span>}
                {it.title}
              </Link>
            </li>
          ))}
          {more && (
            <li className="text-meta">
              <Link to={more.to} className="text-accent hover:underline">
                {more.label}
              </Link>
            </li>
          )}
        </ul>
      )}
    </div>
  );
}

export default NewHereCard;
