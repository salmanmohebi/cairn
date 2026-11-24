import { Play, Plus, Search } from "lucide-react";
import { useMemo, useState } from "react";
import { Navigate, useSearchParams } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { RUN_STATUSES, useRunGroups, useRuns, type Run } from "@/api/log";
import { compareUrl, type ProRun } from "@/api/runs";
import { Button, EmptyState, ErrorBox, PageHeader, PageSpinner } from "@/components";
import { FilterBar } from "@/components/FilterBar";
import { NewItemsBanner } from "@/layout/NewItemsBanner";
import { CompareBar, RunTable, sharedMetricKeys, togglePicked } from "../experiments/RunTable";
import { RunFormModal } from "./RunForm";

const PAGE = 50;

/** Pick the metric keys to show as columns: the ones most runs have, up to 3. */
export function topMetricKeys(runs: Run[]): string[] {
  return sharedMetricKeys(runs, 3);
}

export default function RunsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [params, setParams] = useSearchParams();
  const group = params.get("group") ?? "";
  const status = params.get("status") ?? "";
  const sort = params.get("sort") ?? "new";
  const q = params.get("q") ?? "";
  const legacyCompare = (params.get("compare") ?? "").split(",").filter(Boolean);
  // "Compare with…" on a run page opens this list with that run picked (?pick=<id>)
  const [selected, setSelected] = useState<string[]>(() => (params.get("pick") ? [params.get("pick") as string] : []));
  const [creating, setCreating] = useState(false);
  const [limit, setLimit] = useState(PAGE);

  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
    setLimit(PAGE);
  };

  const groups = useRunGroups(slug);
  const { data, isLoading, error, isFetching } = useRuns(slug, { group, status, sort, q, limit });
  const runs = useMemo(() => (data?.items ?? []) as ProRun[], [data]);
  const metricKeys = useMemo(() => topMetricKeys(runs), [runs]);
  const filtered = !!(group || status || q);
  // old links (?compare=a,b) open the compare page
  if (legacyCompare.length >= 2) return <Navigate to={compareUrl(slug, legacyCompare)} replace />;

  const groupOptions = (groups.data ?? []).map((g) => ({ value: g.group || "-", label: g.group || "(no group)", count: g.count }));
  const sortOptions = [
    { value: "new", label: "Newest first" },
    { value: "old", label: "Oldest first" },
    { value: "name", label: "Name" },
    ...metricKeys.map((k) => ({ value: `metric:${k}`, label: `Best ${k}` })),
  ];

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="All runs"
        breadcrumbs={[{ label: "Experiments", to: `/p/${slug}/experiments` }, { label: "All runs" }]}
        description="Training and evaluation runs, with why each one exists. Runs that differ only by seed show as one row. Pick 2 to 8 runs to compare them."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={15} />} onClick={() => setCreating(true)}>
              Add a run
            </Button>
          )
        }
      />

      <FilterBar
        search={{ value: q, onChange: (v) => set("q", v.trim()), placeholder: "Search runs by name, group or intent", label: "Search runs", debounce: 300 }}
        filters={[
          { id: "group", label: "Group", value: group, onChange: (v) => set("group", v), anyLabel: "All groups", options: groupOptions },
          { id: "status", label: "Status", value: status, onChange: (v) => set("status", v), options: RUN_STATUSES.map((st) => ({ value: st, label: st })) },
        ]}
        sort={{ value: sort, onChange: (v) => set("sort", v === "new" ? "" : v), options: sortOptions }}
        onClear={() => setParams({}, { replace: true })}
      />

      <NewItemsBanner slug={slug} list="runs" />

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
                  Add a run
                </Button>
              )
            }
          >
            Add a run with why it exists and its config. Runs started from the command line or by agents show up here too.
          </EmptyState>
        )
      ) : (
        <div className="border-y border-line" aria-busy={isFetching}>
          <RunTable slug={slug} runs={runs} metricKeys={metricKeys} selected={selected} onToggle={(ids) => setSelected((s) => togglePicked(s, ids))} />
          {data && data.total > runs.length && (
            <div className="border-t border-line p-2 text-center">
              <Button size="sm" variant="ghost" loading={isFetching} onClick={() => setLimit((l) => l + PAGE)}>
                Show more ({data.total - runs.length} left)
              </Button>
            </div>
          )}
        </div>
      )}
      <CompareBar slug={slug} selected={selected} onClear={() => setSelected([])} />
      <RunFormModal projectSlug={slug} open={creating} onClose={() => setCreating(false)} groups={(groups.data ?? []).map((g) => g.group)} />
    </div>
  );
}
