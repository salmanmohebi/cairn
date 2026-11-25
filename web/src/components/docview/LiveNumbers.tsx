/**
 * D5 live numbers in Markdown (rendered by components/Markdown.tsx):
 *
 *   ![[result:3]]  ![[run:unet-v3]]   LiveCard: title, status, the trust chip, a few metrics
 *   [[run:unet-v3#val_rmse]]           LiveValue: the value inline, linked to the run
 *   ```cairn-runs                      LiveRunsTable: runs of a group (or a list) with deltas
 *   group: unet
 *   metric: val_rmse
 *   ```
 *
 * The numbers are read when the page shows them (GET /live/..., /live-runs). A number that an
 * open data issue affects is orange and names the issue. In Obsidian the same text stays plain
 * links and a code block. All live parts carry `docview-live`, so comment anchors skip them.
 */
import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { AlertTriangle } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router";
import { api, ApiError } from "@/api/client";
import { TrustChip, type Trust } from "@/components/TrustChip";

export type LiveTrust = Trust | null;
export type LiveIssue = { number: number; title: string; url: string };
export type LiveItem = {
  type: "run" | "finding";
  id: string;
  title: string;
  url: string;
  status: string;
  trust: LiveTrust;
  metrics: Record<string, number>;
  metrics_from: { id: string; title: string; url: string } | null;
  group: string;
  outcome: string | null;
  issues: LiveIssue[];
  affected: boolean;
};
export type LiveRunRow = {
  id: string;
  title: string;
  url: string;
  status: string;
  values: Record<string, number | null>;
  delta: number | null;
  better: boolean | null;
  is_baseline: boolean;
  issues: LiveIssue[];
  affected: boolean;
  trust: LiveTrust;
};
export type LiveRuns = {
  group: string;
  metric: string;
  goal: "min" | "max" | "zero";
  columns: string[];
  baseline: { id: string; title: string; url: string; value: number | null } | null;
  rows: LiveRunRow[];
  total: number;
};

const LIVE_TYPES: Record<string, "run" | "finding"> = { run: "run", runs: "run", finding: "finding", result: "finding", results: "finding" };

/** "run" | "finding" for a wikilink type that live numbers support, else null. */
export function liveType(type: string): "run" | "finding" | null {
  return LIVE_TYPES[type.toLowerCase()] ?? null;
}

export function useLiveItem(slug: string, type: string, key: string) {
  return useQuery({
    queryKey: ["live", slug, type, key],
    queryFn: ({ signal }) => api.get<LiveItem>(`/projects/${slug}/live/${type}/${encodeURIComponent(key)}`, undefined, signal),
    enabled: !!slug && !!key,
    staleTime: 30_000,
    retry: false,
  });
}

/** The `key: value` lines of a cairn-runs block (the same keys the server reads). */
export function parseRunsBlock(src: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const line of src.split("\n")) {
    const i = line.indexOf(":");
    if (i <= 0) continue;
    const k = line.slice(0, i).trim().toLowerCase();
    if (["group", "runs", "metric", "columns", "baseline", "status", "limit", "sort", "goal"].includes(k)) out[k] = line.slice(i + 1).trim();
  }
  return out;
}

export function useLiveRuns(slug: string, params: Record<string, string>) {
  return useQuery({
    queryKey: ["live-runs", slug, params],
    queryFn: ({ signal }) => api.get<LiveRuns>(`/projects/${slug}/live-runs`, params, signal),
    enabled: !!slug && !!(params.group || params.runs),
    staleTime: 30_000,
    retry: false,
  });
}

export function fmtNum(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  const a = Math.abs(v);
  if (a !== 0 && (a < 0.001 || a >= 1e6)) return v.toExponential(2);
  if (a >= 100) return String(Math.round(v * 10) / 10);
  return String(Number(v.toPrecision(4)));
}

function fmtDelta(d: number | null): string {
  if (d === null) return "";
  const s = fmtNum(d);
  return d > 0 ? `+${s}` : s.replace("-", "−");
}

// ---------------------------------------------------------------- trust chip

/** The one trust chip (Lane 2, components/TrustChip). */
export function LiveTrustChip({ trust, short }: { trust: LiveTrust; short?: boolean }) {
  return <TrustChip trust={trust} short={short} />;
}

// ---------------------------------------------------------------- inline value

/** [[run:x#metric]]: the value inline, linked to the run (orange when an issue affects it). */
export function LiveValue({ projectSlug, type, id, metric, label }: { projectSlug: string; type: string; id: string; metric: string; label?: ReactNode }) {
  const { data, isLoading, error } = useLiveItem(projectSlug, type, id);
  if (isLoading) return <span className="docview-live text-muted">…</span>;
  const v = data?.metrics[metric];
  if (error || !data || v === undefined) {
    const missing = error instanceof ApiError && error.status === 404;
    return (
      <span className="docview-live text-muted line-through" title={missing ? "Run or result not found" : `No metric "${metric}"`}>
        {label ?? `${type}:${id}#${metric}`}
      </span>
    );
  }
  const issue = data.issues[0];
  return (
    <Link
      to={data.url}
      className={clsx("docview-live font-medium tabular-nums no-underline hover:underline", data.affected ? "text-warn" : "text-fg")}
      title={`${metric} of ${data.title}${data.metrics_from ? ` (run ${data.metrics_from.title})` : ""}${issue ? `. Open issue #${issue.number}: ${issue.title}` : ""}`}
    >
      {fmtNum(v)}
      {data.affected && <AlertTriangle size={11} className="ml-0.5 inline align-baseline" aria-label="An open data issue affects this number" />}
    </Link>
  );
}

// ---------------------------------------------------------------- card

/** ![[run:x]] / ![[result:3]]: a compact card. Spans only: it can sit inside a paragraph. */
export function LiveCard({ projectSlug, type, id }: { projectSlug: string; type: string; id: string }) {
  const { data, isLoading, error } = useLiveItem(projectSlug, type, id);
  const shell = "docview-live not-prose my-3 block rounded-card border px-4 py-3 text-sm";
  if (isLoading) return <span className={clsx(shell, "border-line text-muted")}>Loading {type === "finding" ? "result" : "run"}…</span>;
  if (error || !data) {
    return (
      <span className={clsx(shell, "border-line text-muted")} role="note">
        {type === "finding" ? "Result" : "Run"} <code>{id}</code> was not found.
      </span>
    );
  }
  const metrics = Object.entries(data.metrics).slice(0, 4);
  return (
    <span className={clsx(shell, data.affected ? "border-warn/60 bg-warn-soft/40" : "border-line bg-surface")} role="group" aria-label={`${data.type === "finding" ? "Result" : "Run"}: ${data.title}`}>
      <span className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <span className="text-meta font-medium tracking-wide text-muted uppercase">{data.type === "finding" ? "Result" : "Run"}</span>
        <Link to={data.url} className="min-w-0 font-semibold text-fg hover:underline">
          {data.title}
        </Link>
        <span className="ml-auto">
          <LiveTrustChip trust={data.trust} />
        </span>
      </span>
      {metrics.length > 0 && (
        <span className="mt-2 flex flex-wrap gap-x-5 gap-y-1">
          {metrics.map(([k, v]) => (
            <span key={k} className="inline-flex items-baseline gap-1.5">
              <span className="text-meta text-muted">{k}</span>
              <span className={clsx("font-semibold tabular-nums", data.affected ? "text-warn" : "text-fg")}>{fmtNum(v)}</span>
            </span>
          ))}
        </span>
      )}
      {data.metrics_from && (
        <span className="mt-1 block text-meta text-muted">
          From run{" "}
          <Link to={data.metrics_from.url} className="underline">
            {data.metrics_from.title}
          </Link>
        </span>
      )}
      {data.affected && (
        <span className="mt-2 flex items-start gap-1.5 text-meta text-warn">
          <AlertTriangle size={13} className="mt-0.5 shrink-0" aria-hidden />
          <span>
            Open data issue:{" "}
            {data.issues.slice(0, 2).map((i, n) => (
              <span key={i.number}>
                {n > 0 && ", "}
                <Link to={i.url} className="underline">
                  #{i.number} {i.title}
                </Link>
              </span>
            ))}
          </span>
        </span>
      )}
    </span>
  );
}

// ---------------------------------------------------------------- run file

export type LiveFileItem = LiveItem & {
  file: { id: string; name: string; url: string; content_type: string; size: number; sha256: string; image: boolean };
  commit: string;
  data: string;
};

/** ![[run:x#file:fig.png]]: a file the run saved (an image is shown), with "run · commit · data". */
export function LiveFile({ projectSlug, id, name }: { projectSlug: string; id: string; name: string }) {
  const { data, isLoading, error } = useQuery({
    queryKey: ["live-file", projectSlug, id, name],
    queryFn: ({ signal }) => api.get<LiveFileItem>(`/projects/${projectSlug}/live/run/${encodeURIComponent(id)}`, { file: name }, signal),
    enabled: !!projectSlug && !!id && !!name,
    staleTime: 30_000,
    retry: false,
  });
  const shell = "docview-live not-prose my-3 block text-sm";
  if (isLoading) return <span className={clsx(shell, "text-muted")}>Loading {name}…</span>;
  if (error || !data?.file) {
    return (
      <span className={clsx(shell, "rounded-card border border-line px-4 py-3 text-muted")} role="note">
        File <code>{name}</code> of run <code>{id}</code> was not found.
      </span>
    );
  }
  const f = data.file;
  const caption = [data.title, data.commit && `commit ${data.commit.slice(0, 7)}`, data.data].filter(Boolean).join(" · ");
  return (
    <span className={shell} role="figure" aria-label={`${f.name} from run ${data.title}`}>
      {f.image ? (
        <img src={f.url} alt={f.name} loading="lazy" className="max-w-full rounded-md border border-line" />
      ) : (
        <a href={f.url} className="underline">
          {f.name}
        </a>
      )}
      <span className="mt-1 block text-meta text-muted">
        <Link to={data.url} className="underline">
          {caption}
        </Link>
        {data.affected && <span className="ml-1 text-warn">· open data issue</span>}
      </span>
    </span>
  );
}

// ---------------------------------------------------------------- runs table

/** ```cairn-runs: one table of runs with the metric and the delta to the baseline. */
export function LiveRunsTable({ projectSlug, source }: { projectSlug: string; source: string }) {
  const params = parseRunsBlock(source);
  const { data, isLoading, error } = useLiveRuns(projectSlug, params);
  const shell = "docview-live not-prose my-4";
  if (!params.group && !params.runs) {
    return (
      <p className={clsx(shell, "rounded-card border border-line px-4 py-3 text-sm text-muted")}>
        A runs table needs <code>group: name</code> or <code>runs: run:a, run:b</code>.
      </p>
    );
  }
  if (isLoading) return <p className={clsx(shell, "text-sm text-muted")}>Loading runs…</p>;
  if (error || !data) return <p className={clsx(shell, "text-sm text-muted")}>Could not load the runs.</p>;
  const arrow = data.goal === "max" ? "higher is better" : data.goal === "zero" ? "closest to 0 is better" : "lower is better";
  return (
    <figure className={shell}>
      <div className="relative overflow-x-auto rounded-card border border-line" tabIndex={0} role="region" aria-label={`Runs${data.group ? ` of ${data.group}` : ""}`}>
        <table className="w-full text-sm">
          <thead className="bg-subtle text-left text-meta text-muted">
            <tr>
              <th scope="col" className="px-3 py-2 font-medium">
                Run
              </th>
              {data.columns.map((c) => (
                <th key={c} scope="col" className="px-3 py-2 text-right font-medium">
                  {c}
                </th>
              ))}
              {data.baseline && (
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  Δ vs baseline
                </th>
              )}
              <th scope="col" className="px-3 py-2 font-medium">
                <span className="sr-only">Trust</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {data.rows.length === 0 && (
              <tr>
                <td colSpan={data.columns.length + 3} className="px-3 py-3 text-muted">
                  No runs yet.
                </td>
              </tr>
            )}
            {data.rows.map((r) => (
              <tr key={r.id} className="border-t border-line">
                <td className="max-w-[16rem] truncate px-3 py-2">
                  <Link to={r.url} className={clsx("font-medium hover:underline", r.affected ? "text-warn" : "text-fg")} title={r.issues[0] ? `Open issue #${r.issues[0].number}: ${r.issues[0].title}` : r.title}>
                    {r.affected && <AlertTriangle size={12} className="mr-1 inline align-baseline" aria-label="An open data issue affects this run" />}
                    {r.title}
                  </Link>
                  {r.is_baseline && <span className="ml-1.5 text-meta text-muted">baseline</span>}
                </td>
                {data.columns.map((c) => (
                  <td key={c} className={clsx("px-3 py-2 text-right tabular-nums", r.affected ? "text-warn" : "text-fg")}>
                    {fmtNum(r.values[c])}
                  </td>
                ))}
                {data.baseline && (
                  <td className={clsx("px-3 py-2 text-right tabular-nums", r.better === true ? "text-ok" : r.better === false ? "text-danger" : "text-muted")}>{fmtDelta(r.delta)}</td>
                )}
                <td className="px-3 py-2 text-right">
                  <LiveTrustChip trust={r.trust} short />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <figcaption className="mt-1 text-meta text-muted">
        {data.metric ? `${data.metric}, ${arrow}` : "No metric yet"}
        {data.baseline ? ` · baseline ${data.baseline.title}` : ""}
        {data.total > data.rows.length ? ` · best ${data.rows.length} of ${data.total}` : ""} · live
      </figcaption>
    </figure>
  );
}

/** "Freeze numbers" is offered when a text has live parts. */
export const HAS_LIVE = /!\[\[\s*(?:run|runs|result|results|finding):|\[\[\s*(?:run|runs|result|results|finding):[^\]#|]+#|^\s*(?:```|~~~)\s*cairn-runs/im;
