/** Decisions log: what the team decided and why (module D). */
import clsx from "clsx";
import { ArrowRight, CalendarDays, MessageSquare, Plus, Scale, Search } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { DECISION_STATUSES, useDecisions, type Decision, type DecisionFilters } from "@/api/tasks";
import { ActorBadge, Button, EmptyState, ErrorBox, PageHeader, PageSpinner, StatusBadge, formatDate } from "@/components";
import { FilterBar } from "@/components/FilterBar";
import { NewDecisionModal } from "./decisionShared";

const SORTS = [
  { value: "-number", label: "Newest" },
  { value: "number", label: "Oldest" },
  { value: "decided", label: "Decision date" },
  { value: "updated", label: "Recently changed" },
];

export default function DecisionsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [params, setParams] = useSearchParams();
  const [creating, setCreating] = useState(false);
  const status = params.get("status") ?? "";
  const sort = (params.get("sort") ?? "-number") as NonNullable<DecisionFilters["sort"]>;
  const q = params.get("q") ?? "";

  const setParam = (k: string, v: string) => {
    const next = new URLSearchParams(params);
    if (v) next.set(k, v);
    else next.delete(k);
    setParams(next, { replace: true });
  };

  const { data, isLoading, error } = useDecisions(slug, { status: status || undefined, q: q || undefined, sort, limit: 200 });
  const { data: all } = useDecisions(slug, { limit: 1 }); // total for the "All" tab and the first-run empty state


  return (
    <div>
      <PageHeader
        title="Decisions"
        description="What the team decided and why. Each decision keeps its context and the options we did not take."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
              Record decision
            </Button>
          )
        }
      />
      <FilterBar
        search={{ value: q, onChange: (v) => setParam("q", v.trim()), placeholder: "Search decisions…", label: "Search decisions" }}
        filters={[{ id: "status", label: "Status", value: status, onChange: (v) => setParam("status", v), anyLabel: "All", options: DECISION_STATUSES.map((st) => ({ value: st, label: st[0].toUpperCase() + st.slice(1) })) }]}
        sort={{ value: sort, onChange: (v) => setParam("sort", v === "-number" ? "" : v), options: SORTS }}
        onClear={() => {
          const next = new URLSearchParams(params);
          next.delete("q");
          next.delete("status");
          setParams(next, { replace: true });
        }}
      />

      {isLoading && <PageSpinner label="Loading decisions…" />}
      {error && <ErrorBox error={error} />}
      {data && data.total === 0 && (all?.total ?? 0) === 0 && !q && !status && (
        <EmptyState
          icon={<Scale />}
          title="No decisions yet"
          action={
            canWrite && (
              <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
                Record the first decision
              </Button>
            )
          }
        >
          Write down important choices (a grid size, a model, a split) with the reason, so new people know why things are the way they are.
        </EmptyState>
      )}
      {data && data.total === 0 && ((all?.total ?? 0) > 0 || q || status) && <EmptyState icon={<Search />} title="No decisions match" />}
      {data && data.items.length > 0 && (
        <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
          {data.items.map((d) => (
            <DecisionRow key={d.id} slug={slug} d={d} />
          ))}
        </ul>
      )}
      <NewDecisionModal open={creating} onClose={() => setCreating(false)} projectSlug={slug} />
    </div>
  );
}

function DecisionRow({ slug, d }: { slug: string; d: Decision }) {
  const dim = d.status === "superseded" || d.status === "rejected";
  const summary = (d.decision || d.context).replace(/[#*_`>[\]]/g, "").trim();
  return (
    <li>
      <Link to={`/p/${slug}/decisions/${d.number}`} className="block px-4 py-3 hover:bg-subtle">
        <div className="flex flex-wrap items-start gap-x-3 gap-y-1">
          <span className="mt-0.5 shrink-0 font-mono text-xs text-muted">D{d.number}</span>
          <div className="min-w-0 flex-1">
            <p className={clsx("font-medium break-words", dim ? "text-muted" : "text-fg")}>{d.title}</p>
            {summary && <p className="mt-0.5 line-clamp-2 text-sm text-muted">{summary}</p>}
            <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
              <ActorBadge actor={d.created_by} size="sm" />
              {d.decided_on && (
                <span className="inline-flex items-center gap-1">
                  <CalendarDays size={12} aria-hidden /> {formatDate(d.decided_on + "T00:00:00")}
                </span>
              )}
              {d.source_meeting && <span>From {d.source_meeting.title}</span>}
              {d.comment_count > 0 && (
                <span className="inline-flex items-center gap-1">
                  <MessageSquare size={12} aria-hidden /> {d.comment_count}
                </span>
              )}
              {d.superseded_by && (
                <span className="inline-flex items-center gap-1 text-fg">
                  <ArrowRight size={12} aria-hidden /> replaced by D{d.superseded_by.number}
                </span>
              )}
              {d.supersedes.length > 0 && <span>replaces {d.supersedes.map((s) => `D${s.number}`).join(", ")}</span>}
            </div>
          </div>
          <StatusBadge status={d.status} className="shrink-0" />
        </div>
      </Link>
    </li>
  );
}
