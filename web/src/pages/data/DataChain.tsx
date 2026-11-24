/** The chain data -> runs -> results on a dataset page: the runs that used the data (with the
 * version they used, and "changed since"), and the results built on those runs. Plain rows. */
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { api } from "@/api/client";
import { QuietStatus } from "@/layout/LiteParts";
import { LiveTrustChip, type LiveTrust } from "@/components/docview/LiveNumbers";

type ChainRun = { id: string; title: string; url: string; status: string; group: string; version: string | null; changed: boolean; note: string };
type ChainResult = { id: string; title: string; url: string; status: string; outcome: string; run_id: string | null; trust: LiveTrust };
type Chain = { runs: ChainRun[]; run_count: number; results: ChainResult[]; changed_count: number };

export function useDatasetChain(slug: string, datasetId: string) {
  return useQuery({
    queryKey: ["project", slug, "datasets", "chain", datasetId],
    queryFn: () => api.get<Chain>(`/projects/${slug}/datasets/${datasetId}/chain`),
    enabled: !!slug && !!datasetId,
  });
}

const SHOW = 5;

export function DataChain({ slug, datasetId }: { slug: string; datasetId: string }) {
  const { data } = useDatasetChain(slug, datasetId);
  const [all, setAll] = useState(false);
  if (!data) return null;
  if (data.runs.length === 0)
    return (
      <section>
        <h2 className="mb-1 text-sm font-semibold text-muted">Used by</h2>
        <p className="text-sm text-muted">No run lists this data as an input yet. Runs made with <code>cairn run --in dataset:…</code> show here.</p>
      </section>
    );
  const runs = all ? data.runs : data.runs.slice(0, SHOW);
  const byRun = new Map<string, ChainResult[]>();
  const direct: ChainResult[] = [];
  for (const f of data.results) {
    if (f.run_id) byRun.set(f.run_id, [...(byRun.get(f.run_id) ?? []), f]);
    else direct.push(f);
  }
  return (
    <section aria-labelledby="chain-title">
      <h2 id="chain-title" className="mb-1 text-sm font-semibold text-muted">
        Used by {data.run_count} {data.run_count === 1 ? "run" : "runs"}
        {data.results.length > 0 && ` · ${data.results.length} ${data.results.length === 1 ? "result" : "results"}`}
      </h2>
      {data.changed_count > 0 && (
        <p className="mb-2 flex items-center gap-1.5 text-sm text-warn">
          <AlertTriangle size={14} aria-hidden /> The data changed since {data.changed_count === 1 ? "1 run" : `${data.changed_count} runs`} used it.
        </p>
      )}
      <ul className="divide-y divide-line">
        {runs.map((r) => (
          <li key={r.id} className="py-2">
            <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5 text-sm">
              <Link to={r.url} className="min-w-0 truncate font-medium text-fg hover:underline">
                {r.title}
              </Link>
              <QuietStatus status={r.status} />
              {r.version && <span className="text-meta text-muted">used {r.version}</span>}
              {r.changed && (
                <span className="text-meta text-warn" title={r.note}>
                  data changed since
                </span>
              )}
            </div>
            {(byRun.get(r.id) ?? []).map((f) => (
              <ResultLine key={f.id} f={f} />
            ))}
          </li>
        ))}
      </ul>
      {data.runs.length > SHOW && (
        <button type="button" className="mt-1 text-sm text-accent hover:underline" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${data.runs.length}`}
        </button>
      )}
      {direct.length > 0 && (
        <div className="mt-2">
          {direct.map((f) => (
            <ResultLine key={f.id} f={f} />
          ))}
        </div>
      )}
    </section>
  );
}

function ResultLine({ f }: { f: ChainResult }) {
  return (
    <div className="mt-1 flex min-w-0 flex-wrap items-baseline gap-x-2 pl-4 text-sm">
      <span aria-hidden className="text-muted">
        →
      </span>
      <span className="text-meta text-muted">Result</span>
      <Link to={f.url} className="min-w-0 truncate text-fg hover:underline">
        {f.title}
      </Link>
      {f.outcome === "negative" && <span className="text-meta text-muted">did not work</span>}
      <LiveTrustChip trust={f.trust} />
    </div>
  );
}
