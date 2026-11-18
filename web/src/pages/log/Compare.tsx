import clsx from "clsx";
import { ArrowDown, ArrowUp, Trophy, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { useCompareRuns, type CompareRow } from "@/api/log";
import { Button, Card, ErrorBox, Spinner, StatusBadge } from "@/components";
import { formatValue } from "./shared";

function SectionRow({ label, n, note }: { label: string; n: number; note?: string }) {
  return (
    <tr className="border-b border-line bg-subtle">
      <th colSpan={n + 1} scope="colgroup" className="px-3 py-1.5 text-left text-xs font-semibold uppercase tracking-wide text-muted">
        {label}
        {note && <span className="ml-2 font-normal normal-case tracking-normal">{note}</span>}
      </th>
    </tr>
  );
}

function ValueRows({ rows, n, metrics }: { rows: CompareRow[]; n: number; metrics?: boolean }) {
  return (
    <>
      {rows.map((r) => (
        <tr key={r.key} className={clsx("border-b border-line last:border-0", r.differs && !metrics && "bg-warn-soft/40")}>
          <th scope="row" className="min-w-32 px-3 py-1.5 text-left align-top font-mono text-xs font-normal text-muted">
            <span className="inline-flex items-center gap-1 break-all">
              {r.key}
              {metrics && r.lower_is_better !== null && (
                <span title={r.lower_is_better ? "Lower is better" : "Higher is better"} className="shrink-0">
                  {r.lower_is_better ? <ArrowDown size={11} /> : <ArrowUp size={11} />}
                </span>
              )}
            </span>
          </th>
          {Array.from({ length: n }, (_, i) => {
            const v = r.values[i];
            const best = metrics && r.best === i;
            return (
              <td key={i} className={clsx("px-3 py-1.5 align-top font-mono text-xs break-all", v === null || v === undefined ? "text-muted" : "text-fg", best && "font-semibold text-ok")}>
                <span className="inline-flex items-center gap-1">
                  {best && <Trophy size={11} aria-label="best" />}
                  {formatValue(v)}
                </span>
              </td>
            );
          })}
        </tr>
      ))}
    </>
  );
}

/** Side-by-side comparison of 2-3 runs: metrics (best marked) and config differences. */
export function ComparePanel({ projectSlug, ids, onClose }: { projectSlug: string; ids: string[]; onClose: () => void }) {
  const { data, isLoading, error } = useCompareRuns(projectSlug, ids);
  const [onlyDiff, setOnlyDiff] = useState(true);
  const n = ids.length;
  const config = (data?.config ?? []).filter((r) => !onlyDiff || r.differs);
  const hidden = (data?.config.length ?? 0) - config.length;
  return (
    <Card
      className="mb-6"
      flush
      title={`Compare ${n} runs`}
      actions={
        <>
          <label className="inline-flex items-center gap-1.5 text-xs text-muted">
            <input type="checkbox" checked={onlyDiff} onChange={(e) => setOnlyDiff(e.target.checked)} />
            Only differences
          </label>
          <Button size="sm" variant="ghost" icon={<X size={13} />} onClick={onClose} aria-label="Close comparison" />
        </>
      }
    >
      {isLoading ? (
        <div className="p-4">
          <Spinner label="Comparing…" />
        </div>
      ) : error ? (
        <div className="p-4">
          <ErrorBox error={error} />
        </div>
      ) : data ? (
        <div className="overflow-x-auto">
          <table className="w-full table-fixed text-sm" style={{ minWidth: `${8 + n * 9}rem` }}>
            <colgroup>
              <col style={{ width: "28%" }} />
              {data.runs.map((r) => (
                <col key={r.id} />
              ))}
            </colgroup>
            <thead>
              <tr className="border-b border-line">
                <th className="px-3 py-2" />
                {data.runs.map((r) => (
                  <th key={r.id} className="px-3 py-2 text-left align-top font-medium">
                    <Link to={`/p/${projectSlug}/runs/${r.id}`} className="break-all text-accent hover:underline">
                      {r.name}
                    </Link>
                    <div className="mt-1 flex flex-wrap items-center gap-1 font-normal">
                      <StatusBadge status={r.status} />
                      {r.group && <span className="text-xs text-muted">{r.group}</span>}
                    </div>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              <SectionRow label="Metrics" n={n} />
              {data.metrics.length ? (
                <ValueRows rows={data.metrics} n={n} metrics />
              ) : (
                <tr>
                  <td colSpan={n + 1} className="px-3 py-2 text-sm text-muted">
                    No metrics yet.
                  </td>
                </tr>
              )}
              <SectionRow label="Config" n={n} note={onlyDiff && hidden > 0 ? `${hidden} keys are the same and hidden` : undefined} />
              {config.length ? (
                <ValueRows rows={config} n={n} />
              ) : (
                <tr>
                  <td colSpan={n + 1} className="px-3 py-2 text-sm text-muted">
                    {data.config.length ? "The configs are the same." : "No config recorded."}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      ) : null}
    </Card>
  );
}

