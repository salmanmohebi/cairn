/**
 * All issues (Data › All issues): data bugs, code bugs and errata as one calm list. "Open" (open
 * and confirmed) by default; "All" shows fixed and closed ones too. Each row shows its kind.
 */
import { Plus } from "lucide-react";
import { useSearchParams } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { ISSUE_KIND_LABELS, useIssues, type Issue, type Severity } from "@/api/data";
import { Badge, Button, ErrorBox, PageHeader, PageSpinner, TimeAgo, type BadgeTone } from "@/components";
import { LiteEmpty, LiteList, LiteRow, LiteSearch, QuietStatus, Segmented } from "@/layout/LiteParts";
import { openReportIssue } from "@/layout/reportIssue";

export const SEVERITY_TONE: Record<Severity, BadgeTone> = { low: "neutral", medium: "info", high: "warn", critical: "danger" };

export function SeverityBadge({ severity }: { severity: Severity }) {
  return <Badge tone={SEVERITY_TONE[severity] ?? "neutral"}>{severity}</Badge>;
}

type Show = "active" | "fixed" | "all";

/** One issue as a list row: number and title, kind, severity, what it affects; status on the right. */
export function IssueRow({ slug, issue: i }: { slug: string; issue: Issue }) {
  return (
    <LiteRow
      to={`/p/${slug}/issues/${i.number}`}
      dim={i.status === "fixed" || i.status === "closed" || i.status === "wontfix"}
      title={
        <>
          <span className="mr-1 font-normal text-muted">#{i.number}</span>
          {i.title}
        </>
      }
      meta={
        <>
          <span>{ISSUE_KIND_LABELS[i.kind]}</span>
          <span aria-hidden>·</span>
          <span className={i.severity === "high" || i.severity === "critical" ? "text-danger" : undefined}>{i.severity}</span>
          {i.affects.length > 0 && (
            <>
              <span aria-hidden>·</span>
              <span className="min-w-0 truncate">
                affects {i.affects.length} item{i.affects.length === 1 ? "" : "s"}
              </span>
            </>
          )}
          <span aria-hidden>·</span>
          <TimeAgo date={i.created_at} />
        </>
      }
      right={<QuietStatus status={i.status} />}
    />
  );
}

export default function IssuesPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [params, setParams] = useSearchParams();
  const set = (k: string, v: string) => {
    const next = new URLSearchParams(params);
    if (v) next.set(k, v);
    else next.delete(k);
    setParams(next, { replace: true });
  };
  const show = (["fixed", "all"].includes(params.get("status") ?? "") ? params.get("status") : "active") as Show;
  const q = params.get("q") ?? "";
  const { data, isLoading, error } = useIssues(slug, { status: show === "all" ? undefined : show === "fixed" ? "fixed,closed,wontfix" : "active", q: q || undefined, sort: "new" });
  const items = data?.items ?? [];

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="All issues"
        breadcrumbs={[{ label: "Data", to: `/p/${slug}/datasets` }, { label: "All issues" }]}
        description="Data bugs, code bugs and errata. Say what each one affects, and Cairn shows what it breaks downstream."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={15} />} onClick={() => openReportIssue()}>
              Report an issue
            </Button>
          )
        }
      />
      <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-center">
        <Segmented<Show>
          label="Show"
          value={show}
          onChange={(v) => set("status", v === "active" ? "" : v)}
          options={[
            { value: "active", label: "Open" },
            { value: "fixed", label: "Fixed or closed" },
            { value: "all", label: "All" },
          ]}
        />
        <LiteSearch value={q} onChange={(v) => set("q", v)} placeholder="Search issues" className="sm:ml-auto sm:w-64" />
      </div>
      {error ? (
        <ErrorBox error={error} />
      ) : isLoading ? (
        <PageSpinner />
      ) : items.length === 0 ? (
        <LiteEmpty>{q || show !== "active" ? "No issues match." : "No open issues. When someone finds a problem in the data or code, report it once so everyone sees what it affects."}</LiteEmpty>
      ) : (
        <>
          <LiteList>
            {items.map((i) => (
              <IssueRow key={i.id} slug={slug} issue={i} />
            ))}
          </LiteList>
          <p className="mt-3 text-xs text-muted">
            {data!.total} issue{data!.total === 1 ? "" : "s"}
            {data!.total > items.length && `, showing ${items.length}`}
          </p>
        </>
      )}
    </div>
  );
}
