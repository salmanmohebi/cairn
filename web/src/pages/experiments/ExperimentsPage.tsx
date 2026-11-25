/**
 * Experiments: what the team found and the work behind it, on one page. What runs now (people
 * and agents) first when something runs, then results, the latest runs as a compact table (pick
 * 2-8 to compare; seeds fold into one row; changes against the group's baseline), then the
 * recent steps (from people, agents and `cairn run`).
 * "All results", "All runs" and "All steps" are the full lists.
 */
import { AlertTriangle, Download, Footprints, MoreHorizontal, Play, Plus } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useRunGroups, useResults, useRuns, useSteps } from "@/api/log";
import { runsCsvUrl, useRunsNow, type NowItem, type ProRun } from "@/api/runs";
import { ActorBadge, Button, ErrorBox, Menu, PageHeader, PageSpinner } from "@/components";
import { LiteEmpty, LiteList, LiteSection, notShared } from "@/layout/LiteParts";
import { openLogStep } from "@/layout/logStep";
import { ResultFormModal } from "../log/ResultForm";
import { RunFormModal } from "../log/RunForm";
import { fmtFor } from "./format";
import { CompareBar, RunTable, sharedMetricKeys, togglePicked } from "./RunTable";
import { ResultRow, StepRow } from "./rows";
import { useForAgainst } from "../home/looseEndsApi";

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
                New result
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
                  { label: "Download runs as CSV", icon: <Download size={15} />, onClick: () => window.open(runsCsvUrl(slug, {}), "_blank", "noopener") },
                ]}
              />
            </>
          )
        }
      />
      <RunningNow slug={slug} />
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
  // what was tried and did not help is part of the record (M5): one quiet link
  const negative = useResults(slug, { outcome: "negative", limit: 1 });
  const nNegative = negative.data?.total ?? 0;
  const items = data?.items ?? [];
  const fa = useForAgainst(slug, items.map((r) => `finding:${r.id}`));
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
            <ResultRow key={r.id} slug={slug} r={r} fa={fa[`finding:${r.id}`]} />
          ))}
        </LiteList>
      )}
      {nNegative > 0 && (
        <p className="mt-1.5 text-meta text-muted">
          <Link to={`/p/${slug}/results?status=negative`} className="hover:text-accent">
            Did not work ({nNegative})
          </Link>
        </p>
      )}
    </LiteSection>
  );
}

/** DOING: runs and steps that run now, who runs them (a person or an agent) and for how long.
 * Hidden when nothing runs. */
function RunningNow({ slug }: { slug: string }) {
  const { data, error } = useRunsNow(slug);
  const items: NowItem[] = [...(data?.runs ?? []), ...(data?.steps ?? []).filter((s) => !s.run_id)];
  if (error || items.length === 0) return null;
  return (
    <LiteSection id="running" title="Running now" count={items.length}>
      <LiteList>
        {items.map((i) => (
          <li key={`${i.type}:${i.id}`} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 py-2.5 sm:px-2">
            <Link to={i.url} className="min-w-0 font-medium break-words text-fg hover:text-accent">
              {i.title}
            </Link>
            <span className="text-meta text-muted">{i.type === "run" ? "run" : "step"}</span>
            <span className="text-meta text-muted">
              {i.lost ? (
                <span className="inline-flex items-center gap-1 text-warn" title="No sign of life (30 minutes after the last heartbeat, or 48 hours without heartbeats). It may have crashed or been killed.">
                  <AlertTriangle size={12} aria-hidden />
                  Lost?
                </span>
              ) : (
                <>running for {fmtFor(i.running_for_s)}</>
              )}
            </span>
            <ActorBadge actor={i.by} size="sm" showAvatar={false} className="ml-auto text-meta" />
          </li>
        ))}
      </LiteList>
    </LiteSection>
  );
}

function RunsSection({ slug }: { slug: string }) {
  const { data, isLoading, error } = useRuns(slug, { sort: "new", limit: RUNS });
  const runs = useMemo(() => (data?.items ?? []) as ProRun[], [data]);
  const keys = useMemo(() => sharedMetricKeys(runs, 2), [runs]);
  const [picked, setPicked] = useState<string[]>([]);
  if (notShared(error)) return null;
  return (
    <LiteSection id="runs" title="Runs" count={data?.total} link={{ to: `/p/${slug}/runs`, label: "All runs" }}>
      {isLoading ? (
        <PageSpinner />
      ) : error ? (
        <ErrorBox error={error} />
      ) : runs.length === 0 ? (
        <LiteEmpty>No runs yet. Use “cairn run -- your command” on your machine, register a run here, or let your agent call register_run.</LiteEmpty>
      ) : (
        <>
          <div className="border-y border-line">
            <RunTable slug={slug} runs={runs} metricKeys={keys} showGroup selected={picked} onToggle={(ids) => setPicked((s) => togglePicked(s, ids))} />
          </div>
          <CompareBar slug={slug} selected={picked} onClear={() => setPicked([])} />
        </>
      )}
    </LiteSection>
  );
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
