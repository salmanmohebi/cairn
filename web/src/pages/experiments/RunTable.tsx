/**
 * The runs table of Experiments and "All runs": runs that differ only by seed fold into one row
 * ("0.78 ± 0.02 (3 seeds)"), numbers show their change against the group's baseline, colored
 * by the metric's goal, and rows can be picked to compare (2-8 runs).
 */
import clsx from "clsx";
import { AlertTriangle, Columns3 } from "lucide-react";
import type { ReactNode } from "react";
import { useMemo, useState } from "react";
import { Link, useNavigate } from "react-router";
import { MAX_COMPARE, compareUrl, type ProRun } from "@/api/runs";
import { ActorBadge, Button, Table, TimeAgo, type Column } from "@/components";
import { TrustChip } from "@/components/TrustChip";
import { QuietStatus } from "@/layout/LiteParts";
import { deltaTone, fmtDelta, fmtFor, fmtNum, foldSeeds, meanPm, seedLabel, type RunRowItem } from "./format";

/** The metric names most shown runs have (numbers only), up to `n`. */
export function sharedMetricKeys(runs: ProRun[], n = 3): string[] {
  const count = new Map<string, number>();
  for (const r of runs) for (const [k, v] of Object.entries(r.metrics ?? {})) if (typeof v === "number") count.set(k, (count.get(k) ?? 0) + 1);
  return [...count.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).slice(0, n).map(([k]) => k);
}

/** Status, or "Lost?" for a running run without a sign of life (30 minutes after its last
 * heartbeat, or 48 hours for a run without heartbeats). */
export function RunState({ run }: { run: ProRun }) {
  if (run.lost) {
    return (
      <span className="inline-flex items-center gap-1 text-meta whitespace-nowrap text-warn" title={run.heartbeat_at ? "Still running? No heartbeat for 30 minutes. It may have crashed or been killed." : "Still running? No sign of life for 48 hours. It may have crashed or been killed."}>
        <AlertTriangle size={12} aria-hidden />
        Lost?
      </span>
    );
  }
  return <QuietStatus status={run.status} />;
}

/** The trust chip of a run, only when a check covers it (quiet otherwise: "Not checked" on every
 * row is noise). */
function RunTrust({ run }: { run: ProRun }) {
  const t = run.trust;
  if (!t || (t.state !== "checked" && t.state !== "needs_check")) return null;
  return <TrustChip trust={t} short className="ml-2" />;
}

/** One metric cell: the value (mean ± spread for seeds) and the change against the baseline. */
function MetricCell({ item, k }: { item: RunRowItem; k: string }) {
  const r = item.head;
  const many = item.ids.length > 1;
  const stat = many ? r.seeds?.metrics?.[k] : undefined;
  const v = r.metrics?.[k];
  if (!stat && typeof v !== "number") return <span className="text-muted">–</span>;
  const d = many ? undefined : r.deltas?.[k];
  return (
    <span className="inline-flex flex-col items-end font-mono text-xs whitespace-nowrap tabular-nums">
      <span className="text-fg">{stat ? meanPm(stat, false) : fmtNum(v as number)}</span>
      {d && d.delta !== 0 && (
        <span className={deltaTone(d)} title={`Against the baseline of ${r.group}: ${d.better ? "better" : "worse"}`}>
          {fmtDelta(d.delta)}
        </span>
      )}
      {r.is_baseline && !many && <span className="text-muted">baseline</span>}
    </span>
  );
}

/** A config value in a cell: numbers as numbers, the rest as short text. */
function configText(v: unknown): string {
  if (v === undefined || v === null) return "–";
  if (typeof v === "number") return fmtNum(v);
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

/** The value of a dotted config key ("model.lr") in a nested config. */
function configValue(config: Record<string, unknown> | undefined, key: string): unknown {
  if (!config) return undefined;
  if (key in config) return config[key];
  let node: unknown = config;
  for (const part of key.split(".")) {
    if (node && typeof node === "object" && part in (node as Record<string, unknown>)) node = (node as Record<string, unknown>)[part];
    else return undefined;
  }
  return node;
}

function compareValues(a: unknown, b: unknown): number {
  if (a === undefined || a === null) return b === undefined || b === null ? 0 : 1;
  if (b === undefined || b === null) return -1;
  if (typeof a === "number" && typeof b === "number") return a - b;
  return String(a).localeCompare(String(b), undefined, { numeric: true });
}

export function RunTable({
  slug,
  runs,
  selected,
  onToggle,
  metricKeys,
  showGroup = true,
  configKeys = [],
}: {
  slug: string;
  runs: ProRun[];
  selected?: string[];
  onToggle?: (ids: string[]) => void;
  metricKeys?: string[];
  showGroup?: boolean;
  /** settings that vary between the runs (GET /runs?columns=varying): up to 6 columns */
  configKeys?: string[];
}) {
  const navigate = useNavigate();
  // a click on a setting or metric header sorts the shown rows (again: the other way)
  const [sortBy, setSortBy] = useState<{ key: string; dir: 1 | -1 } | null>(null);
  const sorted = useMemo(() => {
    if (!sortBy) return runs;
    const [kind, key] = [sortBy.key.slice(0, 2), sortBy.key.slice(2)];
    const value = (r: ProRun) => (kind === "c:" ? configValue(r.config, key) : r.metrics?.[key]);
    return [...runs].sort((a, b) => sortBy.dir * compareValues(value(a), value(b)));
  }, [runs, sortBy]);
  const sortHeader = (key: string, label: ReactNode) => (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation();
        setSortBy((s) => (s?.key === key ? { key, dir: s.dir === 1 ? -1 : 1 } : { key, dir: 1 }));
      }}
      className="inline-flex items-center gap-0.5 font-mono normal-case hover:text-fg"
      title="Sort by this column"
    >
      {label}
      {sortBy?.key === key && <span aria-hidden>{sortBy.dir === 1 ? "↑" : "↓"}</span>}
    </button>
  );
  const rows = foldSeeds(sorted);
  const keys = metricKeys ?? sharedMetricKeys(runs, 2);
  const folded = (item: RunRowItem) => item.ids.length > 1;
  const open = (item: RunRowItem) => navigate(folded(item) ? compareUrl(slug, item.ids) : `/p/${slug}/runs/${item.head.id}`);
  const isPicked = (item: RunRowItem) => !!selected && item.ids.every((id) => selected.includes(id));
  const columns: Column<RunRowItem>[] = [
    ...(onToggle
      ? [
          {
            key: "pick",
            header: <span className="sr-only">Pick to compare</span>,
            className: "w-8",
            render: (item: RunRowItem) => (
              <input
                type="checkbox"
                aria-label={`Pick ${folded(item) ? `${seedLabel(item.runs.map((r) => r.name))} (${item.ids.length} seeds)` : item.head.name} to compare`}
                checked={isPicked(item)}
                onClick={(e) => e.stopPropagation()}
                onChange={() => onToggle(item.ids)}
                className="mt-0.5 h-4 w-4 accent-accent"
              />
            ),
          } satisfies Column<RunRowItem>,
        ]
      : []),
    {
      key: "name",
      header: "Run",
      render: (item) => {
        const r = item.head;
        const isFolded = folded(item);
        return (
          <div className="min-w-0">
            <Link
              to={isFolded ? compareUrl(slug, item.ids) : `/p/${slug}/runs/${r.id}`}
              className="font-medium break-words text-fg hover:text-accent"
              onClick={(e) => e.stopPropagation()}
            >
              {isFolded ? seedLabel(item.runs.map((x) => x.name)) : r.name}
            </Link>
            {isFolded && <span className="ml-2 text-meta whitespace-nowrap text-muted">{item.ids.length} seeds</span>}
            {showGroup && r.group && <span className="ml-2 text-meta text-muted">{r.group}</span>}
            {!isFolded && <RunTrust run={r} />}
            {r.data_changed && (
              <span className="ml-2 inline-flex items-center gap-1 text-meta whitespace-nowrap text-warn" title="A dataset or data file this run used has changed since.">
                <AlertTriangle size={12} aria-hidden />
                Data changed
              </span>
            )}
            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 md:hidden">
              <RunState run={r} />
              {keys.slice(0, 1).map((k) => {
                const stat = isFolded ? r.seeds?.metrics?.[k] : undefined;
                const v = r.metrics?.[k];
                if (!stat && typeof v !== "number") return null;
                const d = isFolded ? undefined : r.deltas?.[k];
                return (
                  <span key={k} className="font-mono text-meta text-muted">
                    {k} {stat ? meanPm(stat, false) : fmtNum(v as number)}
                    {d && d.delta !== 0 && <span className={clsx("ml-1", deltaTone(d))}>{fmtDelta(d.delta)}</span>}
                  </span>
                );
              })}
            </div>
          </div>
        );
      },
    },
    { key: "status", header: "Status", hideOnMobile: true, render: (item) => <RunState run={item.head} /> },
    ...configKeys.slice(0, 6).map<Column<RunRowItem>>((k) => ({
      key: `c:${k}`,
      header: sortHeader(`c:${k}`, k),
      hideOnMobile: true,
      render: (item) => <span className="font-mono text-xs whitespace-nowrap text-fg">{configText(configValue(item.head.config, k))}</span>,
    })),
    ...keys.map<Column<RunRowItem>>((k) => ({
      key: `m:${k}`,
      header: sortHeader(`m:${k}`, k),
      hideOnMobile: true,
      className: "text-right",
      render: (item) => <MetricCell item={item} k={k} />,
    })),
    {
      key: "who",
      header: "By",
      hideOnMobile: true,
      render: (item) => <ActorBadge actor={item.head.created_by} size="sm" showAvatar={false} className="text-meta" />,
    },
    {
      key: "when",
      header: "When",
      className: "text-right",
      render: (item) => {
        const r = item.head;
        if (r.status === "running" && r.started_at) {
          return <span className="text-meta whitespace-nowrap text-muted">for {fmtFor((Date.now() - new Date(r.started_at).getTime()) / 1000)}</span>;
        }
        return <TimeAgo date={r.started_at ?? r.created_at} className="text-meta whitespace-nowrap text-muted" />;
      },
    },
  ];
  return (
    <Table
      columns={columns}
      rows={rows}
      rowKey={(i) => i.key}
      onRowClick={open}
      className={clsx(selected?.length && "[&_tr:has(input:checked)]:bg-accent-soft/40")}
    />
  );
}

/** The bar that shows while runs are picked: how many, and Compare. */
export function CompareBar({ slug, selected, onClear }: { slug: string; selected: string[]; onClear: () => void }) {
  const navigate = useNavigate();
  if (selected.length === 0) return null;
  const tooMany = selected.length > MAX_COMPARE;
  return (
    <div role="region" aria-label="Runs to compare" className="sticky bottom-3 z-10 mt-3 flex flex-wrap items-center gap-2 rounded-card border border-line bg-surface px-3 py-2 text-sm shadow-sm">
      <Columns3 size={15} className="text-muted" aria-hidden />
      <span className="text-fg">{selected.length} picked</span>
      <span className="text-meta text-muted">{selected.length < 2 ? "Pick one more run to compare." : tooMany ? `At most ${MAX_COMPARE} runs.` : `2 to ${MAX_COMPARE} runs.`}</span>
      <div className="ml-auto flex gap-2">
        <Button size="sm" variant="ghost" onClick={onClear}>
          Clear
        </Button>
        <Button size="sm" disabled={selected.length < 2 || tooMany} title={selected.length < 2 ? "Pick at least 2 runs" : undefined} onClick={() => navigate(compareUrl(slug, selected))}>
          Compare
        </Button>
      </div>
    </div>
  );
}

/** Toggle a set of run ids in a picked list (a folded seed row adds or removes all its runs). */
export function togglePicked(picked: string[], ids: string[]): string[] {
  const all = ids.every((id) => picked.includes(id));
  return all ? picked.filter((id) => !ids.includes(id)) : [...picked, ...ids.filter((id) => !picked.includes(id))];
}
