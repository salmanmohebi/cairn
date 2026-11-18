import clsx from "clsx";
import { FileText, Images, LayoutGrid, Link2, List, Plus, Search, Sparkles, X } from "lucide-react";
import { useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { ENTITY_LABELS, useCanWrite, useProjectSlug, type EntityType } from "@/api/core";
import { RESULT_STATUSES, useResults, type Result } from "@/api/log";
import { ActorBadge, Button, EmptyState, ErrorBox, FixedIssueBadge, IssueBadge, PageHeader, PageSpinner, StageBadge, StatusBadge, Table, TimeAgo, type Column } from "@/components";
import { ResultFormModal } from "./ResultForm";
import { FilterSelect } from "./shared";

const PAGE = 24;

function Thumb({ result, className }: { result: Result; className?: string }) {
  const img = result.figures.find((f) => f.content_type.startsWith("image/"));
  const pdf = !img && result.figures.find((f) => f.content_type === "application/pdf");
  return (
    <div className={clsx("relative flex items-center justify-center overflow-hidden bg-subtle", className)}>
      {img ? (
        <img src={img.url} alt={img.caption || img.filename} loading="lazy" className="h-full w-full object-contain" />
      ) : pdf ? (
        <div className="flex flex-col items-center gap-1 text-muted">
          <FileText size={28} />
          <span className="max-w-[10rem] truncate text-xs">{pdf.filename}</span>
        </div>
      ) : (
        <p className="line-clamp-4 px-5 text-center text-sm leading-relaxed text-muted italic">“{result.title}”</p>
      )}
      {result.figures.length > 1 && (
        <span className="absolute right-2 bottom-2 inline-flex items-center gap-1 rounded-full bg-surface/90 px-1.5 py-0.5 text-xs text-fg shadow-xs">
          <Images size={11} /> {result.figures.length}
        </span>
      )}
    </div>
  );
}

function ResultCard({ slug, result }: { slug: string; result: Result }) {
  return (
    <Link
      to={`/p/${slug}/results/${result.id}`}
      className={clsx(
        "group flex flex-col overflow-hidden rounded-lg border border-line bg-surface shadow-xs transition hover:border-accent/50 hover:shadow-md",
        result.status === "retracted" && "opacity-70",
      )}
    >
      <Thumb result={result} className="aspect-[4/3] border-b border-line" />
      <div className="flex flex-1 flex-col gap-2 p-3">
        <h3 className={clsx("line-clamp-3 text-sm font-semibold text-fg group-hover:text-accent", result.status === "retracted" && "line-through")}>{result.title}</h3>
        <div className="flex flex-wrap items-center gap-1.5">
          <StatusBadge status={result.status} />
          {result.stage && <StageBadge stage={result.stage} />}
          <IssueBadge hits={result.open_issues} />
          <FixedIssueBadge hits={result.fixed_issues} />
          {result.evidence.length > 0 && (
            <span className="inline-flex items-center gap-1 text-xs text-muted" title={result.evidence.map((e) => `${ENTITY_LABELS[e.type] ?? e.type}: ${e.title}`).join("\n")}>
              <Link2 size={11} /> {result.evidence.length} evidence
            </span>
          )}
        </div>
        <div className="mt-auto flex items-center justify-between gap-2 pt-1 text-xs text-muted">
          <ActorBadge actor={result.created_by} size="sm" />
          <TimeAgo date={result.created_at} className="shrink-0" />
        </div>
      </div>
    </Link>
  );
}

export default function ResultsPage() {
  const slug = useProjectSlug();
  const navigate = useNavigate();
  const canWrite = useCanWrite(slug);
  const [params, setParams] = useSearchParams();
  const view = params.get("view") === "list" ? "list" : "gallery";
  const status = params.get("status") ?? "";
  const figures = params.get("figures") ?? "";
  const evidence = params.get("evidence") ?? "";
  const sort = params.get("sort") ?? "new";
  const q = params.get("q") ?? "";
  const [limit, setLimit] = useState(PAGE);
  const [sharing, setSharing] = useState(false);
  const qTimer = useRef<number | undefined>(undefined);

  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
    setLimit(PAGE);
  };

  const { data, isLoading, error, isFetching } = useResults(slug, {
    status,
    has_figures: figures === "yes" ? true : figures === "no" ? false : undefined,
    evidence,
    sort,
    q,
    limit,
  });
  const items = data?.items ?? [];
  const filtered = !!(status || figures || evidence || q);
  const [evType, evId] = evidence.split(":");

  const columns: Column<Result>[] = [
    {
      key: "title",
      header: "Result",
      render: (r) => (
        <div className="flex min-w-0 items-start gap-3">
          <Thumb result={r} className="hidden h-12 w-16 shrink-0 rounded sm:flex" />
          <div className="min-w-0">
            <div className={clsx("font-medium text-fg", r.status === "retracted" && "line-through")}>{r.title}</div>
            <div className="mt-1 flex flex-wrap items-center gap-1.5 md:hidden">
              <StatusBadge status={r.status} />
              <IssueBadge hits={r.open_issues} />
              <FixedIssueBadge hits={r.fixed_issues} />
            </div>
          </div>
        </div>
      ),
    },
    {
      key: "status",
      header: "Status",
      hideOnMobile: true,
      render: (r) => (
        <span className="inline-flex flex-wrap items-center gap-1">
          <StatusBadge status={r.status} />
          <IssueBadge hits={r.open_issues} />
          <FixedIssueBadge hits={r.fixed_issues} />
        </span>
      ),
    },
    { key: "evidence", header: "Evidence", hideOnMobile: true, render: (r) => <span className="text-xs text-muted">{r.evidence.length || "—"}</span> },
    { key: "by", header: "By", hideOnMobile: true, render: (r) => <ActorBadge actor={r.created_by} size="sm" /> },
    { key: "when", header: "When", hideOnMobile: true, render: (r) => <TimeAgo date={r.created_at} className="text-xs whitespace-nowrap text-muted" /> },
  ];

  return (
    <div>
      <PageHeader
        title="Results"
        description="What the team found, with figures and the runs, data and ideas behind each claim."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={15} />} onClick={() => setSharing(true)}>
              Share a result
            </Button>
          )
        }
      />

      <div className="mb-3 flex flex-wrap items-end gap-2">
        <div className="relative min-w-48 flex-1">
          <Search size={14} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted" />
          <input
            defaultValue={q}
            onChange={(e) => {
              const v = e.target.value;
              window.clearTimeout(qTimer.current);
              qTimer.current = window.setTimeout(() => set("q", v.trim()), 300);
            }}
            placeholder="Search results"
            aria-label="Search results"
            className="h-9 w-full rounded-md border border-line bg-surface pr-3 pl-8 text-sm text-fg outline-none placeholder:text-muted focus:border-accent"
          />
        </div>
        <FilterSelect width="sm:w-36" aria-label="Status" value={status} onChange={(e) => set("status", e.target.value)} options={[{ value: "", label: "Any status" }, ...RESULT_STATUSES.map((s) => ({ value: s, label: s }))]} />
        <FilterSelect
          width="sm:w-36"
          aria-label="Figures"
          value={figures}
          onChange={(e) => set("figures", e.target.value)}
          options={[
            { value: "", label: "All" },
            { value: "yes", label: "With figures" },
            { value: "no", label: "Without figures" },
          ]}
        />
        <FilterSelect
          width="sm:w-36"
          aria-label="Sort"
          value={sort}
          onChange={(e) => set("sort", e.target.value)}
          options={[
            { value: "new", label: "Newest first" },
            { value: "old", label: "Oldest first" },
            { value: "title", label: "Claim A–Z" },
          ]}
        />
        <div className="flex rounded-md border border-line bg-surface p-0.5" role="group" aria-label="View">
          <button type="button" onClick={() => set("view", "")} aria-pressed={view === "gallery"} title="Gallery" className={clsx("rounded p-1.5", view === "gallery" ? "bg-subtle text-fg" : "text-muted hover:text-fg")}>
            <LayoutGrid size={15} />
          </button>
          <button type="button" onClick={() => set("view", "list")} aria-pressed={view === "list"} title="List" className={clsx("rounded p-1.5", view === "list" ? "bg-subtle text-fg" : "text-muted hover:text-fg")}>
            <List size={15} />
          </button>
        </div>
      </div>

      {evidence && (
        <div className="mb-3 inline-flex items-center gap-2 rounded-full bg-accent-soft px-3 py-1 text-sm text-accent">
          Results with evidence: {ENTITY_LABELS[evType as EntityType] ?? evType} {evId}
          <button type="button" onClick={() => set("evidence", "")} aria-label="Clear evidence filter">
            <X size={13} />
          </button>
        </div>
      )}

      <ErrorBox error={error} />
      {isLoading ? (
        <PageSpinner />
      ) : items.length === 0 ? (
        filtered ? (
          <EmptyState icon={<Search />} title="No results match" action={<Button onClick={() => setParams({}, { replace: true })}>Clear filters</Button>}>
            Try another status or search.
          </EmptyState>
        ) : (
          <EmptyState
            icon={<Sparkles />}
            title="No results yet"
            action={
              canWrite && (
                <Button variant="primary" icon={<Plus size={15} />} onClick={() => setSharing(true)}>
                  Share the first result
                </Button>
              )
            }
          >
            A result is a claim with a figure and the evidence behind it. Share one when a run or an analysis shows something.
          </EmptyState>
        )
      ) : view === "gallery" ? (
        <div className={clsx("grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4", isFetching && "opacity-80")}>
          {items.map((r) => (
            <ResultCard key={r.id} slug={slug} result={r} />
          ))}
        </div>
      ) : (
        <div className="rounded-lg border border-line bg-surface">
          <Table columns={columns} rows={items} rowKey={(r) => r.id} onRowClick={(r) => navigate(`/p/${slug}/results/${r.id}`)} />
        </div>
      )}
      {data && data.total > items.length && (
        <div className="mt-4 text-center">
          <Button size="sm" variant="ghost" loading={isFetching} onClick={() => setLimit((l) => l + PAGE)}>
            Show more ({data.total - items.length} left)
          </Button>
        </div>
      )}
      <ResultFormModal projectSlug={slug} open={sharing} onClose={() => setSharing(false)} />
    </div>
  );
}
