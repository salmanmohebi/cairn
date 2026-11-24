/**
 * Lane 1 (pro: experiments): compare runs, baselines and deltas, seeds, data versions pinned at
 * use, rerun and trust (patch, output, killed and lost runs) and "running now". The plain run
 * and step hooks stay in api/log.ts; their types carry the new fields (see RunPro below).
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type { ActorRef } from "./core";
import { logKeys, type Run, type RunDetail, type Step } from "./log";
import type { Trust } from "@/components/TrustChip";

export type DataUse = {
  type: "dataset" | "pointer";
  id: string;
  title: string;
  url: string;
  /** the version when it was used ("v3", a short checksum, a file time) */
  version: string | null;
  now: string | null;
  changed: boolean;
  note: string;
  at: string | null;
};

export type MetricDelta = { delta: number; better: boolean | null };
export type MetricStat = { mean: number; std: number | null; n: number };
export type SeedSummary = { count: number; seeds: unknown[]; run_ids: string[]; metrics: Record<string, MetricStat> };

export type SameRun = {
  id: string;
  name: string;
  url: string;
  status: string;
  created_at: string;
  started_at: string | null;
  by: ActorRef;
  metric: string | null;
  value: number | null;
  message: string;
};

/** The lane 1 fields of a run in lists and on its page. */
export type RunPro = {
  end_reason?: string;
  patch_bytes?: number;
  heartbeat_at?: string | null;
  lost?: boolean;
  data_used?: DataUse[];
  data_changed?: boolean;
  seed_group?: string | null;
  seeds?: SeedSummary | null;
  baseline_id?: string | null;
  is_baseline?: boolean;
  deltas?: Record<string, MetricDelta>;
  /** the one trust chip (through the checked results that use the run as evidence) */
  trust?: Trust | null;
};
export type ProRun = Run & RunPro;
export type ProRunDetail = RunDetail & RunPro & { output_tail?: string; same_runs?: SameRun[] };
export type ProStep = Step & { data_used?: DataUse[]; data_changed?: boolean; same_runs?: SameRun[] };

export type CompareRowPro = {
  key: string;
  values: unknown[];
  differs: boolean;
  best: number | null;
  lower_is_better: boolean | null;
  section: string;
  goal: "min" | "max" | "zero" | null;
  spread: (number | null)[] | null;
  deltas: (number | null)[] | null;
  better: (boolean | null)[] | null;
};
export type CompareColumn = { label: string; run_ids: string[]; url: string; group: string; status: string; seeds: number };
export type ComparePro = {
  runs: ProRun[];
  columns: CompareColumn[];
  baseline: number | null;
  baseline_source: "group" | "picked" | "first" | "";
  metrics: CompareRowPro[];
  config: CompareRowPro[];
  details: CompareRowPro[];
};

export type RerunItem = { key: string; label: string; ok: boolean | null; detail: string; fix: string };
export type Rerun = {
  run_id: string;
  script: string;
  command: string;
  cwd: string;
  repo: string;
  commit: string;
  branch: string;
  dirty: boolean | null;
  has_patch: boolean;
  patch_bytes: number;
  patch_url: string;
  setup: string;
  checklist: RerunItem[];
  data: DataUse[];
  output_tail: string;
  end_reason: string;
};

export type NowItem = {
  type: "run" | "step";
  id: string;
  title: string;
  url: string;
  status: string;
  group: string;
  started_at: string | null;
  running_for_s: number | null;
  last_seen: string | null;
  lost: boolean;
  by: ActorRef;
  run_id: string | null;
};
export type RunsNow = { runs: NowItem[]; steps: NowItem[]; lost_after_hours: number };

export const MAX_COMPARE = 8;

export const runKeys = {
  compare: (slug: string, ids: string[], baseline: string, fold: boolean) => ["project", slug, "log", "compare-pro", ids, baseline, fold] as const,
  rerun: (slug: string, id: string) => ["project", slug, "log", "rerun", id] as const,
  now: (slug: string) => ["project", slug, "log", "runs-now"] as const,
};

/** 2-8 runs side by side. `baseline` "" = the group's baseline (or the first column). */
export function useCompare(slug: string, ids: string[], baseline = "", fold = true) {
  return useQuery({
    queryKey: runKeys.compare(slug, ids, baseline, fold),
    queryFn: () =>
      api.get<ComparePro>(`/projects/${slug}/runs/compare`, {
        ids: ids.join(","),
        ...(baseline ? { baseline } : {}),
        fold_seeds: fold ? "true" : "false",
      }),
    enabled: !!slug && ids.length >= 2 && ids.length <= MAX_COMPARE,
  });
}

export function useRerun(slug: string, id: string, enabled = true) {
  return useQuery({
    queryKey: runKeys.rerun(slug, id),
    queryFn: () => api.get<Rerun>(`/projects/${slug}/runs/${id}/rerun`),
    enabled: !!slug && !!id && enabled,
  });
}

/** What runs now (runs and steps), refreshed every minute. */
export function useRunsNow(slug: string) {
  return useQuery({
    queryKey: runKeys.now(slug),
    queryFn: () => api.get<RunsNow>(`/projects/${slug}/runs/now`),
    enabled: !!slug,
    refetchInterval: 60_000,
  });
}

/** "Set as baseline for <group>" (or clear it). Kept in status.md, the key Home reads. */
export function useSetBaseline(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, clear }: { id: string; clear?: boolean }) => api.post<ProRunDetail>(`/projects/${slug}/runs/${id}/baseline`, { clear: !!clear }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: logKeys.all(slug) });
      qc.invalidateQueries({ queryKey: ["project", slug, "status"] });
    },
  });
}

/** The URL of the compare page for these runs. */
export function compareUrl(slug: string, ids: string[]): string {
  return `/p/${slug}/experiments/compare?runs=${ids.map(encodeURIComponent).join(",")}`;
}
