/**
 * Compare runs (/experiments/compare?runs=a,b,c): one column per run (runs that differ only by
 * seed fold into one column), rows for metrics, status, code, environment, data and config.
 * "Only differences" is on by default. The reference column is the group's baseline; the
 * numbers of the other columns show their change against it, colored by the metric's goal.
 * "…" › Copy as Markdown / LaTeX / CSV.
 */
import clsx from "clsx";
import { ArrowDown, ArrowUp, Copy, MoreHorizontal, Target } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useProjectSlug } from "@/api/core";
import { MAX_COMPARE, useCompare, type ComparePro, type CompareRowPro } from "@/api/runs";
import { ErrorBox, Menu, PageHeader, PageSpinner } from "@/components";
import { LiteEmpty, QuietStatus, Segmented } from "@/layout/LiteParts";
import { formatValue } from "../log/shared";
import { compareText, deltaTone, fmtDelta, fmtNum } from "./format";

const SECTIONS: { key: string; label: string }[] = [
  { key: "metrics", label: "Metrics" },
  { key: "status", label: "Status" },
  { key: "seed", label: "Seeds" },
  { key: "data", label: "Data" },
  { key: "code", label: "Code" },
  { key: "environment", label: "Environment" },
  { key: "config", label: "Config" },
];

/** A key like "data.cloud_mask" that may break after "." and "_" (not in the middle of words). */
function KeyText({ text }: { text: string }) {
  const parts = text.split(/(?<=[._])/);
  return (
    <>
      {parts.map((p, i) => (
        <span key={i}>
          {p}
          {i < parts.length - 1 && <wbr />}
        </span>
      ))}
    </>
  );
}

/** Values in a cell: a list of plain values as "1, 2, 3". */
function cellText(v: unknown): string {
  if (Array.isArray(v) && v.every((x) => x === null || ["string", "number", "boolean"].includes(typeof x))) return v.map((x) => formatValue(x)).join(", ");
  return formatValue(v);
}

const GOAL_WORD = { min: "lower is better", max: "higher is better", zero: "closest to 0 is better" } as const;

function MetricValue({ row, i, reference }: { row: CompareRowPro; i: number; reference: number | null }) {
  const v = row.values[i];
  if (typeof v !== "number") return <span className={v === null || v === undefined ? "text-muted" : "text-fg"}>{formatValue(v)}</span>;
  const spread = row.spread?.[i];
  const d = row.deltas?.[i];
  const best = row.best === i;
  return (
    <span className="inline-flex flex-col">
      <span className={clsx("tabular-nums", best ? "font-semibold text-fg" : "text-fg")}>
        {fmtNum(v)}
        {spread !== null && spread !== undefined && <span className="text-muted"> ± {fmtNum(spread, 2)}</span>}
        {best && <span className="sr-only"> (best)</span>}
      </span>
      {d !== null && d !== undefined && d !== 0 && (
        <span className={clsx("tabular-nums", deltaTone({ better: row.better?.[i] ?? null }))}>
          {fmtDelta(d)}
          <span className="sr-only">{row.better?.[i] ? " better than the reference" : " worse than the reference"}</span>
        </span>
      )}
      {i === reference && <span className="sr-only"> (reference)</span>}
    </span>
  );
}

function SectionRows({ title, rows, n, reference, metrics }: { title: string; rows: CompareRowPro[]; n: number; reference: number | null; metrics?: boolean }) {
  if (rows.length === 0) return null;
  return (
    <>
      <tr>
        <th colSpan={n + 1} scope="colgroup" className="sticky left-0 bg-bg px-3 pt-5 pb-1.5 text-left text-sm font-semibold text-muted">
          {title}
        </th>
      </tr>
      {rows.map((r) => (
        <tr key={`${r.section}:${r.key}`} className="border-t border-line">
          <th scope="row" className="sticky left-0 z-[1] bg-bg px-3 py-2 text-left align-top font-mono text-xs font-normal break-words text-muted">
            <span className="inline-flex items-start gap-1">
              <span>
                <KeyText text={r.key} />
              </span>
              {metrics && r.goal && (
                <span title={GOAL_WORD[r.goal]} className="shrink-0">
                  {r.goal === "max" ? <ArrowUp size={11} aria-hidden /> : <ArrowDown size={11} aria-hidden />}
                  <span className="sr-only">({GOAL_WORD[r.goal]})</span>
                </span>
              )}
            </span>
          </th>
          {Array.from({ length: n }, (_, i) => (
            <td key={i} className={clsx("px-3 py-2 align-top font-mono text-xs break-words", i === reference && "bg-subtle/60")}>
              {metrics ? <MetricValue row={r} i={i} reference={reference} /> : <span className={r.values[i] === null || r.values[i] === undefined ? "text-muted" : "text-fg"}>{cellText(r.values[i])}</span>}
            </td>
          ))}
        </tr>
      ))}
    </>
  );
}

function CompareTable({ slug, data, onlyDiff, onReference }: { slug: string; data: ComparePro; onlyDiff: boolean; onReference: (runId: string) => void }) {
  const n = data.columns.length;
  const ref = data.baseline;
  const rows = [...data.metrics, ...data.details, ...data.config.map((r) => ({ ...r, section: r.section || "config" }))];
  return (
    <div className="relative overflow-x-auto rounded-card border border-line [contain:inline-size] focus-visible:outline-2 focus-visible:outline-accent" tabIndex={0} role="region" aria-label="Runs side by side">
      <table className="w-full table-fixed text-sm" style={{ minWidth: `${9 + n * 10}rem` }}>
        <colgroup>
          <col className="w-36 sm:w-44" />
          {data.columns.map((c) => (
            <col key={c.run_ids.join(",")} />
          ))}
        </colgroup>
        <thead>
          <tr>
            <th className="sticky left-0 z-[1] bg-bg px-3 py-3 text-left align-bottom text-meta font-normal text-muted">
              <span className="sr-only">Row</span>
            </th>
            {data.columns.map((c, i) => (
              <th key={c.run_ids.join(",")} scope="col" className={clsx("px-3 py-3 text-left align-top font-medium", i === ref && "bg-subtle/60")}>
                <Link to={c.seeds > 1 ? `/p/${slug}/runs/${c.run_ids[0]}` : c.url} className="break-words text-accent hover:underline">
                  {c.label}
                </Link>
                <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 font-normal">
                  <QuietStatus status={c.status === "mixed" ? null : c.status} />
                  {c.group && <span className="text-meta text-muted">{c.group}</span>}
                </div>
                <div className="mt-1 font-normal">
                  {i === ref ? (
                    <span className="inline-flex items-center gap-1 text-meta text-fg">
                      <Target size={12} aria-hidden />
                      Reference
                    </span>
                  ) : (
                    <button type="button" onClick={() => onReference(c.run_ids[0])} className="text-meta text-muted underline-offset-2 hover:text-accent hover:underline">
                      Use as reference
                    </button>
                  )}
                </div>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {SECTIONS.map((s) => {
            const mine = rows.filter((r) => r.section === s.key && (s.key === "metrics" || !onlyDiff || r.differs));
            return <SectionRows key={s.key} title={s.label} rows={mine} n={n} reference={ref} metrics={s.key === "metrics"} />;
          })}
        </tbody>
      </table>
    </div>
  );
}

export default function ComparePage() {
  const slug = useProjectSlug();
  const [params, setParams] = useSearchParams();
  const ids = [...new Set((params.get("runs") ?? "").split(",").filter(Boolean))];
  const baseline = params.get("baseline") ?? "";
  const fold = params.get("seeds") !== "each";
  const [view, setView] = useState<"diff" | "all">("diff");
  const [copied, setCopied] = useState("");
  const { data, isLoading, error } = useCompare(slug, ids, baseline, fold);
  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };
  const copy = (format: "markdown" | "latex" | "csv", label: string) => {
    if (!data) return;
    navigator.clipboard?.writeText(compareText(data, format, view === "diff")).then(
      () => setCopied(`Copied as ${label}.`),
      () => setCopied("Could not copy. Your browser blocked the clipboard."),
    );
    window.setTimeout(() => setCopied(""), 2500);
  };
  const refCol = data && data.baseline !== null ? data.columns[data.baseline] : null;
  const refNote = refCol
    ? data!.baseline_source === "group"
      ? `Changes are against ${refCol.label}, the baseline of ${refCol.group || "its group"}.`
      : data!.baseline_source === "picked"
        ? `Changes are against ${refCol.label}.`
        : `Changes are against ${refCol.label} (the first column; this group has no baseline yet).`
    : "";
  const hasSeeds = !!data && (data.columns.some((c) => c.seeds > 1) || !fold);
  return (
    <div className="mx-auto max-w-5xl">
      <PageHeader
        title="Compare runs"
        breadcrumbs={[{ label: "Experiments", to: `/p/${slug}/experiments` }, { label: "Compare runs" }]}
        description={refNote || undefined}
        actions={
          data && (
            <>
              <Segmented
                label="Rows"
                value={view}
                onChange={setView}
                options={[
                  { value: "diff", label: "Only differences" },
                  { value: "all", label: "All rows" },
                ]}
              />
              <Menu
                label="More actions"
                trigger={
                  <span className="flex h-9 w-9 items-center justify-center rounded-md text-muted hover:bg-subtle hover:text-fg">
                    <MoreHorizontal size={16} aria-hidden />
                  </span>
                }
                items={[
                  { label: "Copy as Markdown", icon: <Copy size={14} />, onClick: () => copy("markdown", "Markdown") },
                  { label: "Copy as LaTeX", icon: <Copy size={14} />, onClick: () => copy("latex", "LaTeX") },
                  { label: "Copy as CSV", icon: <Copy size={14} />, onClick: () => copy("csv", "CSV") },
                  ...(hasSeeds ? [{ divider: true } as const, { label: fold ? "Show each seed" : "Fold seeds into one column", onClick: () => set("seeds", fold ? "each" : "") }] : []),
                  ...(baseline ? [{ label: "Use the group's baseline", onClick: () => set("baseline", "") }] : []),
                ]}
              />
            </>
          )
        }
      />
      <p aria-live="polite" className="sr-only">
        {copied}
      </p>
      {copied && <p className="-mt-3 mb-3 text-meta text-muted">{copied}</p>}
      {ids.length < 2 || ids.length > MAX_COMPARE ? (
        <LiteEmpty>
          Pick 2 to {MAX_COMPARE} runs in{" "}
          <Link to={`/p/${slug}/runs`} className="text-accent underline">
            All runs
          </Link>{" "}
          to compare them.
        </LiteEmpty>
      ) : isLoading ? (
        <PageSpinner />
      ) : error ? (
        <ErrorBox error={error} />
      ) : data ? (
        <CompareTable slug={slug} data={data} onlyDiff={view === "diff"} onReference={(id) => set("baseline", id)} />
      ) : null}
    </div>
  );
}
