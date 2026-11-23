/**
 * Experiments (the Cairn Lite row, layout/nav.ts LITE_NAV; also open in Full mode by URL): what
 * the team found and the runs behind it, on one page. Results first (checked and draft are
 * marked), then the latest runs as a compact table. The full lists stay at /results, /runs and
 * /steps (steps are also linked from each run).
 */
import clsx from "clsx";
import { FileText, Footprints, MoreHorizontal, Play, Plus } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useRunGroups, useResults, useRuns, type Result, type Run } from "@/api/log";
import { ActorBadge, Button, ErrorBox, IssueBadge, Menu, PageHeader, PageSpinner, StatusBadge, Table, TimeAgo, type Column } from "@/components";
import { LiteEmpty, LiteList, LiteSection, QuietStatus, notShared } from "@/layout/LiteParts";
import { openLogStep } from "@/layout/logStep";
import { ResultFormModal } from "../log/ResultForm";
import { RunFormModal } from "../log/RunForm";
import { topMetricKeys } from "../log/RunsPage";
import { formatValue } from "../log/shared";

const RESULTS = 8;
const RUNS = 10;

export default function ExperimentsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [sharing, setSharing] = useState(false);
  const [registering, setRegistering] = useState(false);
  const groups = useRunGroups(slug);
  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="Experiments"
        description="What the team found, and the runs behind it."
        actions={
          canWrite && (
            <>
              <Button variant="primary" icon={<Plus size={15} />} onClick={() => setSharing(true)}>
                Share a result
              </Button>
              <Menu
                label="More actions"
                trigger={
                  <span className="flex h-9 w-9 items-center justify-center rounded-md text-muted hover:bg-subtle hover:text-fg">
                    <MoreHorizontal size={16} aria-hidden />
                  </span>
                }
                items={[
                  { label: "Register a run", icon: <Play size={15} />, onClick: () => setRegistering(true) },
                  { label: "Log a step", icon: <Footprints size={15} />, onClick: () => openLogStep() },
                ]}
              />
            </>
          )
        }
      />
      <ResultsSection slug={slug} />
      <RunsSection slug={slug} />
      <ResultFormModal projectSlug={slug} open={sharing} onClose={() => setSharing(false)} />
      <RunFormModal projectSlug={slug} open={registering} onClose={() => setRegistering(false)} groups={(groups.data ?? []).map((g) => g.group)} />
    </div>
  );
}

function ResultsSection({ slug }: { slug: string }) {
  const { data, isLoading, error } = useResults(slug, { sort: "new", limit: RESULTS });
  const items = data?.items ?? [];
  if (notShared(error)) return null;
  return (
    <LiteSection id="results" title="Results" count={data?.total} link={{ to: `/p/${slug}/results`, label: "All results" }}>
      {isLoading ? (
        <PageSpinner />
      ) : error ? (
        <ErrorBox error={error} />
      ) : items.length === 0 ? (
        <LiteEmpty>No results yet. A result is a claim with a figure and the runs behind it.</LiteEmpty>
      ) : (
        <LiteList>
          {items.map((r) => (
            <ResultRow key={r.id} slug={slug} r={r} />
          ))}
        </LiteList>
      )}
    </LiteSection>
  );
}

function ResultRow({ slug, r }: { slug: string; r: Result }) {
  const img = r.figures.find((f) => f.content_type.startsWith("image/"));
  const retracted = r.status === "retracted";
  return (
    <li className="group relative flex items-start gap-3 py-3 hover:bg-subtle/50 sm:px-2">
      <div className="flex h-12 w-16 shrink-0 items-center justify-center overflow-hidden rounded-control bg-subtle">
        {img ? <img src={img.url} alt="" loading="lazy" className="h-full w-full object-cover" /> : <FileText size={16} className="text-muted" aria-hidden />}
      </div>
      <div className="min-w-0 flex-1">
        <Link
          to={`/p/${slug}/results/${r.id}`}
          className={clsx("line-clamp-2 font-medium after:absolute after:inset-0 after:content-[''] group-hover:text-accent", retracted ? "text-muted line-through" : "text-fg")}
        >
          {r.title}
        </Link>
        <p className="mt-1 flex flex-wrap items-center gap-x-2 text-meta text-muted">
          <ActorBadge actor={r.created_by} size="sm" showAvatar={false} />
          <span aria-hidden>·</span>
          <TimeAgo date={r.created_at} />
        </p>
      </div>
      <div className="relative z-10 flex shrink-0 flex-col items-end gap-1 pt-0.5">
        <StatusBadge status={r.status} />
        <IssueBadge hits={r.open_issues} />
      </div>
    </li>
  );
}

function RunsSection({ slug }: { slug: string }) {
  const navigate = useNavigate();
  const { data, isLoading, error } = useRuns(slug, { sort: "new", limit: RUNS });
  const runs = useMemo(() => data?.items ?? [], [data]);
  const metrics = useMemo(() => topMetricKeys(runs).slice(0, 2), [runs]);
  if (notShared(error)) return null;
  const columns: Column<Run>[] = [
    {
      key: "name",
      header: "Run",
      render: (r) => (
        <div className="min-w-0">
          <Link to={`/p/${slug}/runs/${r.id}`} className="font-medium text-fg hover:text-accent" onClick={(e) => e.stopPropagation()}>
            {r.name}
          </Link>
          {r.group && <span className="ml-2 text-meta text-muted">{r.group}</span>}
          <div className="mt-1 md:hidden">
            <QuietStatus status={r.status} />
          </div>
        </div>
      ),
    },
    { key: "status", header: "Status", hideOnMobile: true, render: (r) => <QuietStatus status={r.status} /> },
    ...metrics.map<Column<Run>>((k) => ({
      key: `m:${k}`,
      header: <span className="font-mono normal-case">{k}</span>,
      hideOnMobile: true,
      className: "text-right",
      render: (r) => <span className="font-mono text-xs">{formatValue(r.metrics?.[k])}</span>,
    })),
    { key: "when", header: "When", className: "text-right", render: (r) => <TimeAgo date={r.started_at ?? r.created_at} className="text-xs whitespace-nowrap text-muted" /> },
  ];
  return (
    <LiteSection
      id="runs"
      title="Runs"
      count={data?.total}
      action={
        <Link to={`/p/${slug}/steps`} className="text-sm text-muted hover:text-accent">
          Steps
        </Link>
      }
      link={{ to: `/p/${slug}/runs`, label: "All runs" }}
    >
      {isLoading ? (
        <PageSpinner />
      ) : error ? (
        <ErrorBox error={error} />
      ) : runs.length === 0 ? (
        <LiteEmpty>No runs yet. Register a run, or let your agent call register_run.</LiteEmpty>
      ) : (
        <div className="border-y border-line">
          <Table columns={columns} rows={runs} rowKey={(r) => r.id} onRowClick={(r) => navigate(`/p/${slug}/runs/${r.id}`)} />
        </div>
      )}
    </LiteSection>
  );
}
