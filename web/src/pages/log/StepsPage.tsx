/**
 * All steps of a project as a list, with filters (module B). The quick way to see what was tried,
 * and above all what failed or was abandoned, so nobody repeats it.
 * v2 (module M): editors can select steps and put them in a story chapter.
 */
import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { Footprints, FolderInput, Plus, Search, Terminal, X } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { api } from "@/api/client";
import { STAGES, useCanWrite, useProjectSlug, type Stage } from "@/api/core";
import { STEP_STATUSES, useSteps, type Step } from "@/api/log";
import { ActorBadge, Button, EmptyState, ErrorBox, FixedIssueBadge, IssueBadge, PageHeader, PageSpinner, StageBadge, StatusBadge, Table, TimeAgo, formatDate, type Column } from "@/components";
import { openLogStep } from "@/layout/logStep";
import { ChapterPickerModal } from "@/pages/story/ChapterForms";
import { FilterBar } from "@/components/FilterBar";
import { NewItemsBanner } from "@/layout/NewItemsBanner";
import { formatDuration } from "./shared";

const PAGE = 50;

/** Status chips. "failed,abandoned" is the "what did not work" view. */
const STATUS_CHIPS: { value: string; label: string }[] = [
  { value: "", label: "All" },
  { value: "failed,abandoned", label: "Did not work" },
  ...STEP_STATUSES.map((s) => ({
    value: s,
    label: s[0].toUpperCase() + s.slice(1),
  })),
];

/** "17 Nov 2026" for a YYYY-MM-DD day (no time zone shift). */
export function formatDay(day: string): string {
  const [y, m, d] = day.split("-").map(Number);
  if (!y || !m || !d) return day;
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

/** When the work was done: the day it was done (done_on) when set, else the time it started. */
function When({ step }: { step: Step }) {
  if (step.done_on) {
    return (
      <span title={`Logged ${formatDate(step.created_at, "d MMM yyyy HH:mm")}`} className="whitespace-nowrap">
        {formatDay(step.done_on)}
      </span>
    );
  }
  return <TimeAgo date={step.started_at ?? step.created_at} />;
}

function Outcome({ step }: { step: Step }) {
  if (!step.outcome) return null;
  return (
    <p className="line-clamp-1 max-w-xl text-xs text-fg">
      <span className="text-muted">Outcome: </span>
      {step.outcome}
    </p>
  );
}

/** One step as a card (phones and small windows, below md). */
function StepCard({ step, selectable, selected, onToggle, onOpen }: { step: Step; selectable: boolean; selected: boolean; onToggle: () => void; onOpen: () => void }) {
  return (
    <li className="flex gap-2 px-3 py-3">
      {selectable && <input type="checkbox" className="mt-1 h-3.5 w-3.5 shrink-0 accent-[var(--c-accent)]" checked={selected} onChange={onToggle} aria-label={`Select step ${step.title}`} />}
      <button type="button" onClick={onOpen} className="min-w-0 flex-1 space-y-1 text-left">
        <span className="block font-medium break-words text-fg">{step.title}</span>
        {step.why && <span className="line-clamp-2 block text-xs text-muted">{step.why}</span>}
        <Outcome step={step} />
        {step.command && (
          <span className="flex items-center gap-1.5 overflow-hidden rounded bg-subtle px-2 py-0.5 font-mono text-xs text-fg">
            <Terminal size={11} className="shrink-0 text-muted" aria-hidden />
            <span className="truncate">{step.command}</span>
          </span>
        )}
        <span className="flex flex-wrap items-center gap-1.5">
          <StageBadge stage={step.stage} />
          <StatusBadge status={step.status} />
          {step.exit_code !== null && step.exit_code !== 0 && <span className="text-xs text-danger">exit {step.exit_code}</span>}
          <IssueBadge hits={step.open_issues} />
          <FixedIssueBadge hits={step.fixed_issues} />
          <span className="text-xs text-muted">
            <When step={step} />
            {step.duration_s !== null && ` · ${formatDuration(step.duration_s)}`}
          </span>
        </span>
        <span className="flex items-center gap-1.5 text-xs text-muted">
          <ActorBadge actor={step.created_by} size="sm" />
          {step.source !== "web" && <span>via {step.source}</span>}
        </span>
      </button>
    </li>
  );
}

type TrailHealth = {
  counts: Record<string, number>;
  fixes: {
    type: string;
    id: string;
    title: string;
    url: string;
    labels: string[];
  }[];
  ok: boolean;
};

const TRAIL_LINES: [string, string][] = [
  ["stale_running_steps", "running for more than 24 h"],
  ["steps_without_why", "without a why"],
  ["steps_without_outcome", "without an outcome"],
  ["steps_without_commit", "code, train or eval steps without a commit"],
  ["runs_without_code", "runs without code"],
  ["runs_without_environment", "runs without an environment"],
];

/** A quiet, collapsed line: what the reproducible trail still misses (PLAN C4). */
function TrailHealthLine({ slug }: { slug: string }) {
  const { data } = useQuery({
    queryKey: ["project", slug, "log", "trail-health"],
    queryFn: () => api.get<TrailHealth>(`/projects/${slug}/trail-health`),
    staleTime: 60_000,
  });
  if (!data || data.ok) return null;
  const parts = TRAIL_LINES.filter(([k]) => (data.counts[k] ?? 0) > 0).map(([k, label]) => `${data.counts[k]} ${label}`);
  return (
    <details className="mb-3 rounded-lg border border-line bg-surface px-3 py-2 text-sm">
      <summary className="cursor-pointer text-muted marker:text-muted">
        <span className="font-medium text-fg">Trail to fill in:</span> {parts.join(" · ")}
      </summary>
      <ul className="mt-2 divide-y divide-line">
        {data.fixes.slice(0, 15).map((f) => (
          <li key={`${f.type}:${f.id}`} className="flex flex-wrap items-baseline gap-x-2 py-1.5">
            <Link to={f.url} className="min-w-0 truncate font-medium text-accent hover:underline">
              {f.title}
            </Link>
            <span className="text-xs text-muted">{f.labels.join(" · ")}</span>
          </li>
        ))}
      </ul>
    </details>
  );
}

export default function StepsPage() {
  const slug = useProjectSlug();
  const navigate = useNavigate();
  const canWrite = useCanWrite(slug);
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const stage = params.get("stage") ?? "";
  const who = params.get("who") ?? "";
  const source = params.get("source") ?? "";
  const q = params.get("q") ?? "";
  const [limit, setLimit] = useState(PAGE);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [picking, setPicking] = useState(false);

  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
    setLimit(PAGE);
    setSelected(new Set());
  };

  const { data, isLoading, error, isFetching } = useSteps(slug, {
    status,
    stage,
    actor_kind: who,
    source,
    q,
    limit,
  });
  const steps = data?.items ?? [];
  const filtered = !!(status || stage || who || source || q);
  const logStep = () => openLogStep({ stage: (stage || undefined) as Stage | undefined });
  const toggle = (id: string) =>
    setSelected((cur) => {
      const next = new Set(cur);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const allOn = steps.length > 0 && steps.every((s) => selected.has(s.id));
  const selectColumn: Column<Step> = {
    key: "select",
    className: "w-8 pr-0",
    header: (
      <input
        type="checkbox"
        className="h-3.5 w-3.5 accent-[var(--c-accent)]"
        checked={allOn}
        onChange={() => setSelected(allOn ? new Set() : new Set(steps.map((s) => s.id)))}
        aria-label="Select all shown steps"
      />
    ),
    render: (s) => (
      <input
        type="checkbox"
        className="mt-0.5 h-3.5 w-3.5 accent-[var(--c-accent)]"
        checked={selected.has(s.id)}
        onClick={(e) => e.stopPropagation()}
        onChange={() => toggle(s.id)}
        aria-label={`Select step ${s.title}`}
      />
    ),
  };

  const columns: Column<Step>[] = [
    ...(canWrite ? [selectColumn] : []),
    {
      key: "title",
      header: "Step",
      render: (s) => (
        <div className="min-w-0">
          <div className="font-medium break-words text-fg">{s.title}</div>
          {s.why && <p className="line-clamp-1 max-w-xl text-xs text-muted">{s.why}</p>}
          <Outcome step={s} />
          {s.command && (
            <div className="mt-1 flex max-w-xl items-center gap-1.5 overflow-hidden rounded bg-subtle px-2 py-0.5 font-mono text-xs text-fg">
              <Terminal size={11} className="shrink-0 text-muted" aria-hidden />
              <span className="truncate">{s.command}</span>
            </div>
          )}
        </div>
      ),
    },
    {
      key: "stage",
      header: "Stage",
      hideOnMobile: true,
      render: (s) => <StageBadge stage={s.stage} />,
    },
    {
      key: "status",
      header: "Status",
      hideOnMobile: true,
      render: (s) => (
        <span className="inline-flex flex-wrap items-center gap-1">
          <StatusBadge status={s.status} />
          {s.exit_code !== null && s.exit_code !== 0 && <span className="text-xs text-danger">exit {s.exit_code}</span>}
          <IssueBadge hits={s.open_issues} />
          <FixedIssueBadge hits={s.fixed_issues} />
        </span>
      ),
    },
    {
      key: "who",
      header: "By",
      hideOnMobile: true,
      render: (s) => (
        <span className="inline-flex flex-col gap-0.5">
          <ActorBadge actor={s.created_by} size="sm" />
          {s.source !== "web" && <span className="text-xs text-muted">via {s.source}</span>}
        </span>
      ),
    },
    {
      key: "when",
      header: "When",
      hideOnMobile: true,
      render: (s) => (
        <div className="text-xs whitespace-nowrap text-muted">
          <When step={s} />
          {s.duration_s !== null && <div>{formatDuration(s.duration_s)}</div>}
        </div>
      ),
    },
  ];

  return (
    <div>
      <PageHeader
        title="Steps"
        description="What was done, why and how, by people and agents. Check here before you start something: maybe it was tried already."
        actions={
          <>
            {canWrite && (
              <Button variant="primary" icon={<Plus size={15} />} onClick={logStep}>
                Log a step
              </Button>
            )}
          </>
        }
      />

      {canWrite && <TrailHealthLine slug={slug} />}

      <FilterBar
        search={{
          value: q,
          onChange: (v) => set("q", v.trim()),
          placeholder: "Search what, why, how, outcome and command",
          label: "Search steps",
          debounce: 300,
        }}
        filters={[
          {
            id: "status",
            label: "Status",
            value: status,
            onChange: (v) => set("status", v),
            anyLabel: "All",
            options: STATUS_CHIPS.filter((c) => c.value),
          },
          {
            id: "stage",
            label: "Stage",
            value: stage,
            onChange: (v) => set("stage", v),
            anyLabel: "All stages",
            options: STAGES.map((st) => ({ value: st, label: st })),
          },
          {
            id: "source",
            label: "Logged from",
            value: source,
            onChange: (v) => set("source", v),
            anyLabel: "Any source",
            options: [
              { value: "web", label: "web" },
              { value: "cli", label: "cli" },
              { value: "mcp", label: "agent (mcp)" },
              { value: "import", label: "import" },
            ],
          },
          {
            id: "who",
            label: "People or agents",
            value: who,
            onChange: (v) => set("who", v),
            anyLabel: "All",
            options: [
              { value: "user", label: "People" },
              { value: "agent", label: "Agents" },
            ],
          },
        ]}
        onClear={() => setParams({}, { replace: true })}
      />

      <NewItemsBanner slug={slug} list="steps" />

      <ErrorBox error={error} />
      {isLoading ? (
        <PageSpinner />
      ) : steps.length === 0 ? (
        filtered ? (
          <EmptyState icon={<Search />} title="No steps match" action={<Button onClick={() => setParams({}, { replace: true })}>Clear filters</Button>}>
            {status === "failed,abandoned"
              ? "No failed or abandoned steps were logged. When something does not work, log it too: it saves the next person time."
              : "Try another status, stage or search."}
          </EmptyState>
        ) : (
          <EmptyState
            icon={<Footprints />}
            title="No steps yet"
            action={
              canWrite && (
                <Button variant="primary" icon={<Plus size={15} />} onClick={logStep}>
                  Log a step
                </Button>
              )
            }
          >
            A step says what was done, why and how. Log one here, run a command with <code>cairn run</code>, or let an agent call <code>log_step</code>.
          </EmptyState>
        )
      ) : (
        <div className={clsx("rounded-lg border border-line bg-surface", isFetching && "opacity-80")}>
          {canWrite && selected.size > 0 && (
            <div className="sticky top-0 z-10 flex flex-wrap items-center gap-2 rounded-t-lg border-b border-line bg-accent-soft px-3 py-2 text-sm">
              <span className="font-medium text-fg">
                {selected.size} {selected.size === 1 ? "step" : "steps"} selected
              </span>
              <Button size="sm" variant="primary" icon={<FolderInput size={13} />} onClick={() => setPicking(true)}>
                Add to chapter
              </Button>
              <Button size="sm" variant="ghost" icon={<X size={13} />} onClick={() => setSelected(new Set())}>
                Clear
              </Button>
            </div>
          )}
          <div className="hidden md:block">
            <Table columns={columns} rows={steps} rowKey={(s) => s.id} onRowClick={(s) => navigate(`/p/${slug}/steps/${s.id}`)} />
          </div>
          <ul className="divide-y divide-line md:hidden">
            {steps.map((s) => (
              <StepCard key={s.id} step={s} selectable={canWrite} selected={selected.has(s.id)} onToggle={() => toggle(s.id)} onOpen={() => navigate(`/p/${slug}/steps/${s.id}`)} />
            ))}
          </ul>
          {data && data.total > steps.length && (
            <div className="border-t border-line p-2 text-center">
              <Button size="sm" variant="ghost" loading={isFetching} onClick={() => setLimit((l) => l + PAGE)}>
                Show more ({data.total - steps.length} left)
              </Button>
            </div>
          )}
        </div>
      )}
      <ChapterPickerModal
        projectSlug={slug}
        open={picking}
        onClose={() => setPicking(false)}
        refs={[...selected].map((id) => `step:${id}`)}
        defaultStage={stage || steps.find((s) => selected.has(s.id))?.stage}
        onDone={() => setSelected(new Set())}
      />
    </div>
  );
}
