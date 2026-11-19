/**
 * Trail health on Story › Numbers (PLAN C4): how much of the work can be traced and redone.
 * Data: GET /api/projects/{slug}/trail-health (lane L3). The card is hidden when the server
 * does not have the endpoint, and shows "All good" when nothing needs a fix.
 *
 * Shape (api/steps.py TrailHealthOut): {counts: {steps, runs, steps_without_commit, ...},
 * problems: {key: words}, fixes: [{type, id, title, url, problems, labels}], ok}. It is read
 * loosely, so a small change of the backend shape does not break the page.
 */
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, Route } from "lucide-react";
import { Link } from "react-router";
import { api, ApiError } from "@/api/client";
import { Card } from "@/components/Card";
import { Spinner } from "@/components/Spinner";

type FixItem = { title?: string; url?: string; labels?: string[]; problems?: string[]; type?: string; id?: string };
export type TrailHealth = {
  counts?: Record<string, number>;
  problems?: Record<string, string>;
  fixes?: FixItem[];
  ok?: boolean;
};

/** totals, not problems */
const TOTAL_KEYS = new Set(["steps", "runs"]);

/** Plain words for the known problem keys; unknown keys are shown with "_" as spaces. */
const LABELS: Record<string, string> = {
  steps_without_commit: "code, train or eval steps without a git commit",
  steps_no_commit: "code, train or eval steps without a git commit",
  steps_without_why: "steps without a why",
  steps_no_why: "steps without a why",
  steps_without_outcome: "steps without an outcome",
  steps_no_outcome: "steps without an outcome",
  runs_without_code: "runs without code (commit)",
  runs_no_code: "runs without code (commit)",
  runs_without_environment: "runs without an environment",
  runs_no_environment: "runs without an environment",
  runs_without_env: "runs without an environment",
  stale_running_steps: "steps running for more than a day",
  stale_steps: "steps running for more than a day",
  running_stale: "steps running for more than a day",
};

export function labelFor(key: string): string {
  return LABELS[key] ?? key.replace(/_/g, " ");
}

export function useTrailHealth(slug: string) {
  return useQuery({
    queryKey: ["project", slug, "trail-health"] as const,
    queryFn: async () => {
      try {
        return await api.get<TrailHealth>(`/projects/${slug}/trail-health`);
      } catch (err) {
        if (err instanceof ApiError && (err.status === 404 || err.status === 405)) return null;
        throw err;
      }
    },
    enabled: !!slug,
    staleTime: 60_000,
  });
}

export function TrailHealthCard({ slug }: { slug: string }) {
  const { data, isLoading, error } = useTrailHealth(slug);
  if (error || data === null) return null;
  const counts = Object.entries(data?.counts ?? {}).filter(([k, n]) => !TOTAL_KEYS.has(k) && typeof n === "number" && n > 0);
  const problemCount = counts.reduce((a, [, n]) => a + n, 0);
  const total = data?.ok === true ? 0 : problemCount;
  const nothingYet = (data?.counts?.steps ?? 0) === 0 && (data?.counts?.runs ?? 0) === 0;
  const fixes = (data?.fixes ?? []).filter((f) => f.url && f.title).slice(0, 5);
  return (
    <Card
      title="Trail health"
      actions={
        <span className="inline-flex items-center gap-1 text-xs text-muted">
          <Route size={13} aria-hidden /> Can we redo the work?
        </span>
      }
    >
      {isLoading ? (
        <Spinner size={14} />
      ) : nothingYet ? (
        <p className="text-sm text-muted">No steps or runs yet. Log work with its command, commit and why, so others can redo it.</p>
      ) : total === 0 ? (
        <p className="flex items-center gap-2 text-sm text-fg">
          <CheckCircle2 size={15} className="text-ok" aria-hidden /> All good: steps and runs have what is needed to redo them.
        </p>
      ) : (
        <div className="space-y-3">
          <ul className="space-y-1">
            {counts.map(([k, n]) => (
              <li key={k} className="flex items-baseline gap-2 text-sm">
                <span className="w-7 text-right font-semibold tabular-nums text-warn">{n}</span>
                <span className="text-fg">{labelFor(k)}</span>
              </li>
            ))}
          </ul>
          {fixes.length > 0 && (
            <div>
              <h4 className="mb-1 text-xs font-semibold text-muted">Fix first</h4>
              <ul className="space-y-0.5">
                {fixes.map((f, i) => (
                  <li key={f.id ?? `${f.url}-${i}`}>
                    <Link to={f.url!} className="block rounded-md px-1.5 py-1 hover:bg-subtle">
                      <span className="line-clamp-1 text-sm text-fg">{f.title}</span>
                      {!!(f.labels?.length || f.problems?.length) && (
                        <span className="block text-xs text-muted">{(f.labels?.length ? f.labels : (f.problems ?? []).map((k) => data?.problems?.[k] ?? labelFor(k))).join(" · ")}</span>
                      )}
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}
