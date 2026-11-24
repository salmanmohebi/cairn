/**
 * Experiments: what the team found and the work behind it, on one page. Results first, then the
 * latest runs as a compact table, then the recent steps (from people, agents and `cairn run`).
 * "All results", "All runs" and "All steps" are the full lists.
 */
import { Footprints, MoreHorizontal, Play, Plus } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useRunGroups, useResults, useRuns, useSteps, type Run } from "@/api/log";
import { Button, ErrorBox, Menu, PageHeader, PageSpinner, Table, TimeAgo, type Column } from "@/components";
import { LiteEmpty, LiteList, LiteSection, QuietStatus, notShared } from "@/layout/LiteParts";
import { openLogStep } from "@/layout/logStep";
import { ResultFormModal } from "../log/ResultForm";
import { RunFormModal } from "../log/RunForm";
import { topMetricKeys } from "../log/RunsPage";
import { formatValue } from "../log/shared";
import { ResultRow, StepRow } from "./rows";

const RESULTS = 8;
const RUNS = 10;
const STEPS = 8;

export default function ExperimentsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  // ?new=result (the "Share a first result" step of Get started) opens the form at once
  const [params] = useSearchParams();
  const wantsResult = params.get("new") === "result";
  const [sharing, setSharing] = useState(false);
  useEffect(() => {
    if (canWrite && wantsResult) setSharing(true);
  }, [canWrite, wantsResult]);
  const [registering, setRegistering] = useState(false);
  const groups = useRunGroups(slug);
  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="Experiments"
        description="Results are what we learned. Runs are training or evaluation jobs. Steps are single actions (a command, a download) by people or agents."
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
                  { label: "Add a run", icon: <Play size={15} />, onClick: () => setRegistering(true) },
                  { label: "Log a step", icon: <Footprints size={15} />, onClick: () => openLogStep() },
                ]}
              />
            </>
          )
        }
      />
      <ResultsSection slug={slug} />
      <RunsSection slug={slug} />
      <StepsSection slug={slug} />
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

function RunsSection({ slug }: { slug: string }) {
  const navigate = useNavigate();
  const { data, isLoading, error } = useRuns(slug, { sort: "new", limit: RUNS });
  const runs = useMemo(() => data?.items ?? [], [data]);
  // metric names the shown runs share go first; each run still shows its own numbers
  const shared = useMemo(() => topMetricKeys(runs), [runs]);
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
    {
      key: "metrics",
      header: "Key metrics",
      hideOnMobile: true,
      render: (r) => {
        const top = runMetrics(r, shared);
        return top.length === 0 ? (
          <span className="text-muted">–</span>
        ) : (
          <span className="font-mono text-xs whitespace-nowrap">
            {top.map(([k, v]) => `${k} ${formatValue(v)}`).join(" · ")}
          </span>
        );
      },
    },
    { key: "when", header: "When", className: "text-right", render: (r) => <TimeAgo date={r.started_at ?? r.created_at} className="text-xs whitespace-nowrap text-muted" /> },
  ];
  return (
    <LiteSection
      id="runs"
      title="Runs"
      count={data?.total}
      link={{ to: `/p/${slug}/runs`, label: "All runs" }}
    >
      {isLoading ? (
        <PageSpinner />
      ) : error ? (
        <ErrorBox error={error} />
      ) : runs.length === 0 ? (
        <LiteEmpty>No runs yet. Use “cairn run -- your command” on your machine, register a run here, or let your agent call register_run.</LiteEmpty>
      ) : (
        <div className="border-y border-line">
          <Table columns={columns} rows={runs} rowKey={(r) => r.id} onRowClick={(r) => navigate(`/p/${slug}/runs/${r.id}`)} />
        </div>
      )}
    </LiteSection>
  );
}

/** A run's first two numeric metrics, names that other shown runs use first. */
function runMetrics(r: Run, shared: string[]): [string, unknown][] {
  const nums = Object.entries(r.metrics ?? {}).filter(([, v]) => typeof v === "number");
  const rank = (k: string) => (shared.includes(k) ? shared.indexOf(k) : shared.length);
  return nums.sort((a, b) => rank(a[0]) - rank(b[0]) || a[0].localeCompare(b[0])).slice(0, 2);
}

/** The latest steps: what was done, why and how (people, agents and `cairn run` log them). */
function StepsSection({ slug }: { slug: string }) {
  const { data, isLoading, error } = useSteps(slug, { limit: STEPS });
  const items = data?.items ?? [];
  if (notShared(error)) return null;
  return (
    <LiteSection id="recent-steps" title="Recent steps" count={data?.total} link={{ to: `/p/${slug}/steps`, label: "All steps" }}>
      {isLoading ? (
        <PageSpinner />
      ) : error ? (
        <ErrorBox error={error} />
      ) : items.length === 0 ? (
        <LiteEmpty>No steps yet. A step says what was done, why and how. Agents and “cairn run” log them for you.</LiteEmpty>
      ) : (
        <LiteList>
          {items.map((s) => (
            <StepRow key={s.id} slug={slug} step={s} />
          ))}
        </LiteList>
      )}
    </LiteSection>
  );
}
