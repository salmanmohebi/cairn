/**
 * Slot (module O): "Fetch from W&B" panel on the run page (runs with a W&B tracker_url).
 * Pulls the run's summary metrics and config from W&B into the run (read-only on the W&B side).
 */
import { DownloadCloud, ExternalLink } from "lucide-react";
import { Link } from "react-router";
import { useCanWrite } from "@/api/core";
import { useFetchWandbRun, useWandbRun } from "@/api/extras";
import { Button } from "../Button";
import { ErrorBox } from "../ErrorBox";
import { TimeAgo } from "../TimeAgo";

export function WandbRunPanel({ projectSlug, runId }: { projectSlug: string; runId: string }) {
  const canWrite = useCanWrite(projectSlug);
  const { data } = useWandbRun(projectSlug, runId);
  const fetchRun = useFetchWandbRun(projectSlug, runId);
  if (!data?.linked) return null;
  const result = fetchRun.data;
  return (
    <section aria-labelledby="wandb-panel" className="space-y-2">
      <h3 id="wandb-panel" className="flex items-center justify-between text-xs font-semibold tracking-wide text-muted uppercase">
        Weights &amp; Biases
        <a href={data.url} target="_blank" rel="noreferrer noopener" className="inline-flex items-center gap-1 text-xs font-normal tracking-normal text-accent normal-case hover:underline">
          open <ExternalLink size={11} aria-hidden />
        </a>
      </h3>
      <p className="truncate font-mono text-xs text-muted" title={`${data.entity}/${data.project}/${data.run_id}`}>
        {data.entity}/{data.project}/{data.run_id}
      </p>
      <p className="text-xs text-muted">
        {data.last_fetched_at ? (
          <>
            Fetched <TimeAgo date={data.last_fetched_at} />
            {data.last_fetched_by && ` by ${data.last_fetched_by}`}.
          </>
        ) : (
          "Not fetched yet."
        )}
      </p>
      {canWrite &&
        (data.has_key ? (
          <Button size="sm" icon={<DownloadCloud size={13} />} loading={fetchRun.isPending} onClick={() => fetchRun.mutate()} className="w-full">
            Fetch from W&amp;B
          </Button>
        ) : (
          <p className="text-xs text-muted">
            To fetch metrics and config, add your W&amp;B API key in{" "}
            <Link to="/settings" className="text-accent hover:underline">
              Account settings
            </Link>
            .
          </p>
        ))}
      {result && (
        <p role="status" className="text-xs text-ok">
          {result.metrics_changed.length || result.config_changed.length
            ? `Updated ${result.metrics_changed.length} metrics and ${result.config_changed.length} config values.`
            : "Already up to date."}
        </p>
      )}
      <ErrorBox error={fetchRun.error} />
    </section>
  );
}
