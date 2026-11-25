import { Download, MoreHorizontal, Play, Plus, Search } from "lucide-react";
import { useMemo, useState } from "react";
import { Navigate, useSearchParams } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { RUN_STATUSES, useRunGroups, useRuns, type Run } from "@/api/log";
import { errorMessage } from "@/api/client";
import { compareUrl, isRunQuery, runsCsvUrl, type ProRun } from "@/api/runs";
import { Button, EmptyState, ErrorBox, Menu, PageHeader, PageSpinner } from "@/components";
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
  // text with an operator ("lr<0.01 val_rmse<0.2", "data:era5") is a run query (`where`), the
  // same as `cairn runs --where` and the MCP tool find_runs; other text searches names
  const where = isRunQuery(q) ? q : "";
  const listParams = { group, status, sort, limit, ...(where ? { where } : { q }), ...(group || where ? { columns: "varying" } : {}) };
  const { data, isLoading, error: listError, isFetching } = useRuns(slug, listParams);
  // a query the server cannot read: one quiet line with an example, not an error box
  const queryError = where && listError ? errorMessage(listError) : "";
  const error = queryError ? null : listError;
  // seeds are folded into one row ("3 seeds"), so seed settings are no column of their own
  const varying = ((data as { varying_config?: string[] } | undefined)?.varying_config ?? []).filter((k) => !/(^|[._])seeds?$/i.test(k)).slice(0, 6);
  const runs = useMemo(() => (queryError ? [] : ((data?.items ?? []) as ProRun[])), [data, queryError]);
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
          <>
            {canWrite && (
              <Button variant="primary" icon={<Plus size={15} />} onClick={() => setCreating(true)}>
                Add a run
              </Button>
            )}
            <Menu
              label="More actions"
              trigger={
                <span className="flex h-9 w-9 items-center justify-center rounded-md text-muted hover:bg-subtle hover:text-fg">
                  <MoreHorizontal size={16} aria-hidden />
                </span>
              }
              items={[
                {
                  label: filtered ? "Download CSV (these runs)" : "Download CSV",
                  icon: <Download size={15} />,
                  onClick: () => window.open(runsCsvUrl(slug, { group, status, sort, ...(where ? { where } : { q }) }), "_blank", "noopener"),
                },
              ]}
            />
          </>
        }
      />

      <FilterBar
        search={{ value: q, onChange: (v) => set("q", v.trim()), placeholder: "Search runs, or a query: lr<0.01 val_rmse<0.2", label: "Search runs", debounce: 300 }}
        filters={[
          { id: "group", label: "Group", value: group, onChange: (v) => set("group", v), anyLabel: "All groups", options: groupOptions },
          { id: "status", label: "Status", value: status, onChange: (v) => set("status", v), options: RUN_STATUSES.map((st) => ({ value: st, label: st })) },
        ]}
        sort={{ value: sort, onChange: (v) => set("sort", v === "new" ? "" : v), options: sortOptions }}
        onClear={() => setParams({}, { replace: true })}
      />

      <NewItemsBanner slug={slug} list="runs" />
      {queryError && (
        <p role="note" className="mb-2 text-sm text-muted">
          {queryError}
        </p>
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
          <RunTable slug={slug} runs={runs} metricKeys={metricKeys} configKeys={varying} selected={selected} onToggle={(ids) => setSelected((s) => togglePicked(s, ids))} />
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
