import clsx from "clsx";
import { Bug, Plus } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { STAGES, useCanWrite, useProjectSlug } from "@/api/core";
import { ISSUE_KIND_LABELS, ISSUE_KINDS, ISSUE_STATUS_LABELS, ISSUE_STATUSES, SEVERITIES, useIssues, type Issue, type Severity } from "@/api/data";
import { ActorBadge, Badge, Button, EmptyState, ErrorBox, PageHeader, PageSpinner, StageBadge, StatusBadge, TimeAgo, type BadgeTone, typeLabel } from "@/components";
import { FilterBar } from "@/components/FilterBar";
import { IssueFormModal } from "./IssueForm";

export const SEVERITY_TONE: Record<Severity, BadgeTone> = { low: "neutral", medium: "info", high: "warn", critical: "danger" };
const SEVERITY_BAR: Record<Severity, string> = { low: "bg-line", medium: "bg-info", high: "bg-warn", critical: "bg-danger" };

export function SeverityBadge({ severity }: { severity: Severity }) {
  return <Badge tone={SEVERITY_TONE[severity] ?? "neutral"}>{severity}</Badge>;
}

/** Compact list of issues (used on the Issues page and on dataset pages). */
export function IssueList({ slug, issues }: { slug: string; issues: Issue[] }) {
  return (
    <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
      {issues.map((i) => {
        const closed = !["open", "confirmed"].includes(i.status);
        return (
          <li key={i.id} className="relative">
            <span className={clsx("absolute inset-y-0 left-0 w-1", SEVERITY_BAR[i.severity])} aria-hidden />
            <Link to={`/p/${slug}/issues/${i.number}`} className="block py-3 pr-4 pl-5 hover:bg-subtle">
              <div className="flex flex-wrap items-start gap-x-2 gap-y-1">
                <span className="font-mono text-sm text-muted">#{i.number}</span>
                <span className={clsx("min-w-0 flex-1 font-medium", closed ? "text-muted line-through decoration-muted/40" : "text-fg")}>{i.title}</span>
                <span className="flex shrink-0 flex-wrap gap-1">
                  <StatusBadge status={i.status} />
                  <SeverityBadge severity={i.severity} />
                </span>
              </div>
              <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
                <span>{ISSUE_KIND_LABELS[i.kind]}</span>
                {i.stage && <StageBadge stage={i.stage} />}
                {i.affects.length > 0 && (
                  <span className="min-w-0 truncate">
                    affects{" "}
                    {i.affects
                      .slice(0, 2)
                      .map((a) => `${typeLabel(a.target.type)} ${a.target.title}`)
                      .join(", ")}
                    {i.affects.length > 2 && ` +${i.affects.length - 2}`}
                  </span>
                )}
                {i.workaround && <Badge tone="ok">has workaround</Badge>}
                <span className="ml-auto inline-flex items-center gap-1.5">
                  {i.assignee ? <span>→ {i.assignee.name}</span> : null}
                  <ActorBadge actor={i.created_by} size="sm" showAvatar={false} />
                  <TimeAgo date={i.created_at} />
                </span>
              </div>
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

export default function IssuesPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [params, setParams] = useSearchParams();
  const [reporting, setReporting] = useState(false);
  const get = (k: string, d = "") => params.get(k) ?? d;
  const set = (k: string, v: string) => {
    const next = new URLSearchParams(params);
    if (v) next.set(k, v);
    else next.delete(k);
    setParams(next, { replace: true });
  };
  const status = get("status", "active");
  const filters = { status: status === "all" ? undefined : status, severity: get("severity"), kind: get("kind"), stage: get("stage"), q: get("q"), sort: get("sort", "new") };
  const { data, isLoading, error } = useIssues(slug, filters);
  const items = data?.items ?? [];
  const filtered = !!(filters.severity || filters.kind || filters.stage || filters.q || status !== "active");

  return (
    <div>
      <PageHeader
        title="Issues"
        // on phones the list starts right under the title (B3)
        description={<span className="hidden sm:inline">Data bugs, code bugs and errata. Say what each one affects, and Cairn shows what it breaks downstream.</span>}
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={15} />} onClick={() => setReporting(true)}>
              Report an issue
            </Button>
          )
        }
      />
      <FilterBar
        search={{ value: filters.q, onChange: (v) => set("q", v), placeholder: "Search or #number…", label: "Search issues" }}
        filters={[
          {
            id: "status",
            label: "Status",
            value: status,
            emptyValue: "active",
            anyLabel: "Open + confirmed",
            onChange: (v) => set("status", v === "active" ? "" : v),
            options: [{ value: "all", label: "All statuses" }, ...ISSUE_STATUSES.map((st) => ({ value: st, label: ISSUE_STATUS_LABELS[st] }))],
          },
          { id: "severity", label: "Severity", value: filters.severity, onChange: (v) => set("severity", v), options: SEVERITIES.map((sv) => ({ value: sv, label: sv })) },
          { id: "kind", label: "Kind", value: filters.kind, onChange: (v) => set("kind", v), options: ISSUE_KINDS.map((k) => ({ value: k, label: ISSUE_KIND_LABELS[k] })) },
          { id: "stage", label: "Stage", value: filters.stage, onChange: (v) => set("stage", v), options: STAGES.map((st) => ({ value: st, label: st })) },
        ]}
        sort={{
          value: filters.sort,
          onChange: (v) => set("sort", v === "new" ? "" : v),
          options: [
            { value: "new", label: "Newest first" },
            { value: "severity", label: "Most severe first" },
            { value: "updated", label: "Recently updated" },
            { value: "old", label: "Oldest first" },
          ],
        }}
        onClear={() => setParams(new URLSearchParams(), { replace: true })}
      />
      {error ? (
        <ErrorBox error={error} />
      ) : isLoading ? (
        <PageSpinner />
      ) : items.length === 0 ? (
        <EmptyState
          icon={<Bug />}
          title={filtered ? "No issues match" : "No open issues"}
          action={
            !filtered && canWrite ? (
              <Button variant="primary" icon={<Plus size={15} />} onClick={() => setReporting(true)}>
                Report an issue
              </Button>
            ) : undefined
          }
        >
          {filtered ? "Try other filters, or show all statuses." : "When someone finds a problem in the data or code, report it here so the whole team knows what it affects."}
        </EmptyState>
      ) : (
        <>
          <IssueList slug={slug} issues={items} />
          <p className="mt-3 text-xs text-muted">
            {data!.total} issue{data!.total === 1 ? "" : "s"}
            {data!.total > items.length && `, showing ${items.length}`}
          </p>
        </>
      )}
      <IssueFormModal open={reporting} onClose={() => setReporting(false)} projectSlug={slug} />
    </div>
  );
}
