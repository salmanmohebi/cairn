import clsx from "clsx";
import { Columns3, ExternalLink, Play, Plus, Search } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { RUN_STATUSES, useRunGroups, useRuns, type Run } from "@/api/log";
import { ActorBadge, Button, EmptyState, ErrorBox, FixedIssueBadge, IssueBadge, PageHeader, PageSpinner, StatusBadge, Table, TimeAgo, type Column } from "@/components";
import { ComparePanel } from "./Compare";
import { RunFormModal } from "./RunForm";
import { FilterSelect, formatDuration, formatValue } from "./shared";

const PAGE = 50;

/** Pick the metric keys to show as columns: the ones most runs have, up to 3. */
function topMetricKeys(runs: Run[]): string[] {
  const count = new Map<string, number>();
  for (const r of runs) for (const [k, v] of Object.entries(r.metrics ?? {})) if (typeof v === "number") count.set(k, (count.get(k) ?? 0) + 1);
  return [...count.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).slice(0, 3).map(([k]) => k);
}

export default function RunsPage() {
  const slug = useProjectSlug();
  const navigate = useNavigate();
  const canWrite = useCanWrite(slug);
  const [params, setParams] = useSearchParams();
  const group = params.get("group") ?? "";
  const status = params.get("status") ?? "";
  const sort = params.get("sort") ?? "new";
  const q = params.get("q") ?? "";
  const compareIds = (params.get("compare") ?? "").split(",").filter(Boolean);
  const [selected, setSelected] = useState<string[]>([]);
  const [creating, setCreating] = useState(false);
  const [limit, setLimit] = useState(PAGE);
  const qTimer = useRef<number | undefined>(undefined);

  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
    setLimit(PAGE);
  };

  const groups = useRunGroups(slug);
  const { data, isLoading, error, isFetching } = useRuns(slug, { group, status, sort, q, limit });
  const runs = useMemo(() => data?.items ?? [], [data]);
  const metricKeys = useMemo(() => topMetricKeys(runs), [runs]);
  const filtered = !!(group || status || q);

  const toggle = (id: string) =>
    setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : s.length >= 3 ? [...s.slice(1), id] : [...s, id]));

  const columns: Column<Run>[] = [
    {
      key: "pick",
      header: <span className="sr-only">Compare</span>,
      className: "w-8",
      render: (r) => (
        <input
          type="checkbox"
          aria-label={`Select ${r.name} to compare`}
          checked={selected.includes(r.id)}
          onClick={(e) => e.stopPropagation()}
          onChange={() => toggle(r.id)}
          className="mt-0.5"
        />
      ),
    },
    {
      key: "name",
      header: "Run",
      render: (r) => (
        <div className="min-w-0">
          <div className="flex items-center gap-1.5 font-medium text-fg">
            <span className="truncate">{r.name}</span>
            {r.tracker_url && <ExternalLink size={12} className="shrink-0 text-muted" aria-label="has tracker link" />}
          </div>
          {r.intent && <p className="line-clamp-1 max-w-md text-xs text-muted">{r.intent}</p>}
          <div className="mt-1 flex flex-wrap items-center gap-1.5 md:hidden">
            <StatusBadge status={r.status} />
            <IssueBadge hits={r.open_issues} />
            <FixedIssueBadge hits={r.fixed_issues} />
            {r.group && <span className="text-xs text-muted">{r.group}</span>}
          </div>
        </div>
      ),
    },
    {
      key: "group",
      header: "Group",
      hideOnMobile: true,
      render: (r) =>
        r.group ? (
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              set("group", r.group);
            }}
            className="rounded bg-subtle px-1.5 py-0.5 text-xs text-fg hover:bg-accent-soft hover:text-accent"
          >
            {r.group}
          </button>
        ) : (
          <span className="text-muted">—</span>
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
    ...metricKeys.map<Column<Run>>((k) => ({
      key: `m:${k}`,
      header: (
        <button type="button" onClick={() => set("sort", sort === `metric:${k}` ? "new" : `metric:${k}`)} className={clsx("font-mono normal-case hover:text-fg", sort === `metric:${k}` && "text-accent")} title="Sort by this metric">
          {k}
        </button>
      ),
      hideOnMobile: true,
      className: "text-right",
      render: (r) => <span className="font-mono text-xs">{formatValue(r.metrics?.[k])}</span>,
    })),
    {
      key: "who",
      header: "By",
      hideOnMobile: true,
      render: (r) => <ActorBadge actor={r.created_by} size="sm" />,
    },
    {
      key: "when",
      header: "When",
      hideOnMobile: true,
      render: (r) => (
        <div className="text-xs whitespace-nowrap text-muted">
          <TimeAgo date={r.started_at ?? r.created_at} />
          {r.duration_s !== null && <div>{formatDuration(r.duration_s)}</div>}
        </div>
      ),
    },
  ];

  const groupOptions = [
    { value: "", label: "All groups" },
    ...(groups.data ?? []).map((g) => ({ value: g.group || "-", label: `${g.group || "(no group)"} · ${g.count}` })),
  ];
  const sortOptions = [
    { value: "new", label: "Newest first" },
    { value: "old", label: "Oldest first" },
    { value: "name", label: "Name" },
    ...metricKeys.map((k) => ({ value: `metric:${k}`, label: `Best ${k}` })),
  ];

  return (
    <div>
      <PageHeader
        title="Runs"
        description="Training and evaluation runs, with why each one exists. Pick 2 or 3 runs to compare them."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={15} />} onClick={() => setCreating(true)}>
              Register a run
            </Button>
          )
        }
      />

      {compareIds.length >= 2 && <ComparePanel projectSlug={slug} ids={compareIds} onClose={() => set("compare", "")} />}

      <div className="mb-4 flex flex-wrap items-end gap-2">
        <div className="relative min-w-48 flex-1">
          <Search size={14} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted" />
          <input
            defaultValue={q}
            onChange={(e) => {
              const v = e.target.value;
              window.clearTimeout(qTimer.current);
              qTimer.current = window.setTimeout(() => set("q", v.trim()), 300);
            }}
            placeholder="Search runs by name, group or intent"
            aria-label="Search runs"
            className="h-9 w-full rounded-md border border-line bg-surface pr-3 pl-8 text-sm text-fg outline-none placeholder:text-muted focus:border-accent"
          />
        </div>
        <FilterSelect width="sm:w-44" aria-label="Group" value={group} onChange={(e) => set("group", e.target.value)} options={groupOptions} />
        <FilterSelect width="sm:w-36" aria-label="Status" value={status} onChange={(e) => set("status", e.target.value)} options={[{ value: "", label: "Any status" }, ...RUN_STATUSES.map((s) => ({ value: s, label: s }))]} />
        <FilterSelect width="sm:w-40" aria-label="Sort" value={sort} onChange={(e) => set("sort", e.target.value)} options={sortOptions} />
      </div>

      {selected.length > 0 && (
        <div className="sticky top-14 z-10 mb-3 flex flex-wrap items-center gap-2 rounded-lg border border-accent/40 bg-accent-soft px-3 py-2 text-sm">
          <Columns3 size={15} className="text-accent" />
          <span className="text-fg">{selected.length} selected</span>
          <span className="text-muted">{selected.length < 2 ? "Pick one more run to compare." : "Up to 3 runs."}</span>
          <div className="ml-auto flex gap-2">
            <Button size="sm" variant="ghost" onClick={() => setSelected([])}>
              Clear
            </Button>
            <Button
              size="sm"
              variant="primary"
              disabled={selected.length < 2}
              onClick={() => {
                set("compare", selected.join(","));
                window.scrollTo({ top: 0, behavior: "smooth" });
              }}
            >
              Compare
            </Button>
          </div>
        </div>
      )}

      <ErrorBox error={error} />
      {isLoading ? (
        <PageSpinner />
      ) : runs.length === 0 ? (
        filtered ? (
          <EmptyState icon={<Search />} title="No runs match" action={<Button onClick={() => setParams({}, { replace: true })}>Clear filters</Button>}>
            Try another group, status or search.
          </EmptyState>
        ) : (
          <EmptyState
            icon={<Play />}
            title="No runs yet"
            action={
              canWrite && (
                <Button variant="primary" icon={<Plus size={15} />} onClick={() => setCreating(true)}>
                  Register a run
                </Button>
              )
            }
          >
            Register a run with its intent and config, or import runs with <code>cairn import hydra</code>. Agents can call <code>register_run</code>.
          </EmptyState>
        )
      ) : (
        <div className={clsx("rounded-lg border border-line bg-surface", isFetching && "opacity-80")}>
          <Table columns={columns} rows={runs} rowKey={(r) => r.id} onRowClick={(r) => navigate(`/p/${slug}/runs/${r.id}`)} />
          {data && data.total > runs.length && (
            <div className="border-t border-line p-2 text-center">
              <Button size="sm" variant="ghost" loading={isFetching} onClick={() => setLimit((l) => l + PAGE)}>
                Show more ({data.total - runs.length} left)
              </Button>
            </div>
          )}
        </div>
      )}
      <RunFormModal projectSlug={slug} open={creating} onClose={() => setCreating(false)} groups={(groups.data ?? []).map((g) => g.group)} />
    </div>
  );
}
