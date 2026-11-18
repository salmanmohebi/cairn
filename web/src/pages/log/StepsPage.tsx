/**
 * All steps of a project as a list, with filters (module B). The quick way to see what was tried,
 * and above all what failed or was abandoned, so nobody repeats it.
 * v2 (module M): editors can select steps and put them in a story chapter.
 */
import clsx from "clsx";
import { Bot, Footprints, FolderInput, Plus, Search, Terminal, Users, X } from "lucide-react";
import { useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { STAGES, useCanWrite, useProjectSlug, type Stage } from "@/api/core";
import { STEP_STATUSES, useSteps, type Step } from "@/api/log";
import { ActorBadge, Button, EmptyState, ErrorBox, FixedIssueBadge, IssueBadge, PageHeader, PageSpinner, StageBadge, StatusBadge, Table, TimeAgo, type Column } from "@/components";
import { openLogStep } from "@/layout/logStep";
import { ChapterPickerModal } from "@/pages/story/ChapterForms";
import { FilterSelect, formatDuration } from "./shared";

const PAGE = 50;

/** Status chips. "failed,abandoned" is the "what did not work" view. */
const STATUS_CHIPS: { value: string; label: string }[] = [
  { value: "", label: "All" },
  { value: "failed,abandoned", label: "Did not work" },
  ...STEP_STATUSES.map((s) => ({ value: s, label: s[0].toUpperCase() + s.slice(1) })),
];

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
  const qTimer = useRef<number | undefined>(undefined);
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

  const { data, isLoading, error, isFetching } = useSteps(slug, { status, stage, actor_kind: who, source, q, limit });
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
          {s.command && (
            <div className="mt-1 flex max-w-xl items-center gap-1.5 overflow-hidden rounded bg-subtle px-2 py-0.5 font-mono text-xs text-fg">
              <Terminal size={11} className="shrink-0 text-muted" aria-hidden />
              <span className="truncate">{s.command}</span>
            </div>
          )}
          <div className="mt-1 flex flex-wrap items-center gap-1.5 md:hidden">
            <StageBadge stage={s.stage} />
            <StatusBadge status={s.status} />
            <IssueBadge hits={s.open_issues} />
            <FixedIssueBadge hits={s.fixed_issues} />
            <span className="text-xs text-muted">
              <TimeAgo date={s.started_at ?? s.created_at} />
            </span>
          </div>
        </div>
      ),
    },
    { key: "stage", header: "Stage", hideOnMobile: true, render: (s) => <StageBadge stage={s.stage} /> },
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
          <TimeAgo date={s.started_at ?? s.created_at} />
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

      <div className="-mx-1 mb-3 flex gap-1.5 overflow-x-auto px-1 pb-1 sm:flex-wrap sm:overflow-visible sm:pb-0" role="group" aria-label="Status">
        {STATUS_CHIPS.map((c) => (
          <button
            key={c.value || "all"}
            type="button"
            aria-pressed={status === c.value}
            onClick={() => set("status", c.value)}
            className={clsx(
              "inline-flex h-7 shrink-0 items-center rounded-full border px-2.5 text-xs font-medium whitespace-nowrap transition-colors",
              status === c.value ? "border-accent/40 bg-accent-soft text-fg" : "border-line bg-surface text-muted hover:bg-subtle hover:text-fg",
              c.value === "failed,abandoned" && status !== c.value && "text-danger",
            )}
          >
            {c.label}
          </button>
        ))}
      </div>

      <div className="mb-4 flex flex-wrap items-end gap-2">
        <div className="relative min-w-48 flex-1">
          <Search size={14} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted" />
          <input
            type="search"
            defaultValue={q}
            onChange={(e) => {
              const v = e.target.value;
              window.clearTimeout(qTimer.current);
              qTimer.current = window.setTimeout(() => set("q", v.trim()), 300);
            }}
            placeholder="Search what, why, how and command"
            aria-label="Search steps"
            className="h-9 w-full rounded-md border border-line bg-surface pr-3 pl-8 text-sm text-fg outline-none placeholder:text-muted focus:border-accent"
          />
        </div>
        <FilterSelect width="sm:w-32" aria-label="Stage" value={stage} onChange={(e) => set("stage", e.target.value)} options={[{ value: "", label: "All stages" }, ...STAGES.map((s) => ({ value: s, label: s }))]} />
        <FilterSelect
          width="sm:w-32"
          aria-label="Logged from"
          value={source}
          onChange={(e) => set("source", e.target.value)}
          options={[
            { value: "", label: "Any source" },
            { value: "web", label: "web" },
            { value: "cli", label: "cli" },
            { value: "mcp", label: "agent (mcp)" },
            { value: "import", label: "import" },
          ]}
        />
        <div className="flex h-9 items-center rounded-md border border-line bg-surface p-0.5" role="group" aria-label="People or agents">
          {[
            { v: "", label: "All", icon: null },
            { v: "user", label: "People", icon: <Users size={13} /> },
            { v: "agent", label: "Agents", icon: <Bot size={13} /> },
          ].map((o) => (
            <button
              key={o.v}
              type="button"
              aria-pressed={who === o.v}
              onClick={() => set("who", o.v)}
              className={clsx("inline-flex h-full items-center gap-1 rounded px-2 text-xs", who === o.v ? "bg-subtle font-medium text-fg" : "text-muted hover:text-fg")}
            >
              {o.icon}
              {o.label}
            </button>
          ))}
        </div>
      </div>

      <ErrorBox error={error} />
      {isLoading ? (
        <PageSpinner />
      ) : steps.length === 0 ? (
        filtered ? (
          <EmptyState icon={<Search />} title="No steps match" action={<Button onClick={() => setParams({}, { replace: true })}>Clear filters</Button>}>
            {status === "failed,abandoned" ? "No failed or abandoned steps were logged. When something does not work, log it too: it saves the next person time." : "Try another status, stage or search."}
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
          <Table columns={columns} rows={steps} rowKey={(s) => s.id} onRowClick={(s) => navigate(`/p/${slug}/steps/${s.id}`)} />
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
