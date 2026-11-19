/**
 * Module B (log): typed API calls and React Query hooks for steps, runs, findings (shown as
 * Results), the timeline, lifecycle swimlanes and the live activity stream.
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, apiUrl, type QueryParams } from "./client";
import type { ActorRef, CairnEvent, EntityBase, EntityInfo, EntityType, IssueHit, Page, Stage, UserRef } from "./core";

// ---------------------------------------------------------------- constants

export const STEP_STATUSES = ["planned", "running", "done", "failed", "abandoned"] as const;
export type StepStatus = (typeof STEP_STATUSES)[number];
export const RUN_STATUSES = ["planned", "running", "done", "failed", "discarded"] as const;
export type RunStatus = (typeof RUN_STATUSES)[number];
export const RESULT_STATUSES = ["draft", "checked", "published", "retracted"] as const;
export type ResultStatus = (typeof RESULT_STATUSES)[number];
export const STEP_SOURCES = ["web", "cli", "mcp", "import"] as const;

export const RESULT_STATUS_HELP: Record<ResultStatus, string> = {
  draft: "Work in progress",
  checked: "Someone checked it",
  published: "Shared with everyone",
  retracted: "No longer true",
};

// ---------------------------------------------------------------- types

/** A ref in a request body: {type, id} where id can be an id, number, slug or title. */
export type RefInput = { type: EntityType; id: string };

export type Step = EntityBase & {
  stage: Stage;
  title: string;
  why: string;
  how: string;
  command: string;
  cwd: string;
  git_repo: string;
  git_commit: string;
  env: Record<string, unknown>;
  status: StepStatus;
  started_at: string | null;
  ended_at: string | null;
  exit_code: number | null;
  run_id: string | null;
  source: string;
  /** final round: what came out of the step (Markdown) */
  outcome?: string;
  /** final round: the day the work was done (YYYY-MM-DD), when not the day it was logged */
  done_on?: string | null;
  client_key?: string | null;
  duration_s: number | null;
  run: EntityInfo | null;
  inputs: EntityInfo[];
  outputs: EntityInfo[];
  /** Open or confirmed issues that may affect this step (directly or through its inputs). */
  open_issues?: IssueHit[];
  /** Fixed issues that affected this step when it was made: it may need a re-run. */
  fixed_issues?: IssueHit[];
};

export type StepInput = {
  stage?: Stage;
  title: string;
  why?: string;
  how?: string;
  command?: string;
  cwd?: string;
  git_repo?: string;
  git_commit?: string;
  env?: Record<string, unknown>;
  status?: StepStatus;
  started_at?: string | null;
  ended_at?: string | null;
  exit_code?: number | null;
  run_id?: string | null;
  inputs?: RefInput[];
  outputs?: RefInput[];
  outcome?: string;
  done_on?: string | null;
};

/** final round (PLAN C4): the reproducible trail of a run. Extra keys are kept. */
export type RunCode = { repo?: string; commit?: string; branch?: string; dirty?: boolean; diff_sha256?: string; [key: string]: unknown };
export type RunEnvironment = {
  python?: string;
  lockfile?: { name?: string; sha256?: string };
  container_image?: string;
  uenv?: string;
  cuda?: string;
  gpu?: string;
  host?: string;
  slurm_job_id?: string;
  [key: string]: unknown;
};
export type RunCompute = { gpu_hours?: number; nodes?: number; wall_s?: number; [key: string]: unknown };

export type Run = EntityBase & {
  name: string;
  group: string;
  intent: string;
  config: Record<string, unknown>;
  model_summary: string;
  status: RunStatus;
  started_at: string | null;
  ended_at: string | null;
  metrics: Record<string, unknown>;
  compare_to: string[];
  tracker_url: string;
  code?: RunCode | null;
  environment?: RunEnvironment | null;
  seed?: number | number[] | null;
  compute?: RunCompute | null;
  client_key?: string | null;
  duration_s: number | null;
  /** Open or confirmed issues that may affect this run. */
  open_issues?: IssueHit[];
  /** Fixed issues that affected this run when it was made: it may need a re-run. */
  fixed_issues?: IssueHit[];
};

export type { IssueHit };

export type RunDetail = Run & {
  inputs: EntityInfo[];
  upstream: EntityInfo[];
  steps: Step[];
  results: EntityInfo[];
  issues: IssueHit[];
  compare_runs: EntityInfo[];
};

export type RunInput = {
  name: string;
  group?: string;
  intent?: string;
  config?: Record<string, unknown>;
  model_summary?: string;
  status?: RunStatus;
  started_at?: string | null;
  ended_at?: string | null;
  metrics?: Record<string, unknown>;
  compare_to?: string[];
  tracker_url?: string;
  inputs?: RefInput[];
  code?: RunCode | null;
  environment?: RunEnvironment | null;
  seed?: number | number[] | null;
  compute?: RunCompute | null;
};

export type GroupCount = { group: string; count: number };
export type CompareRow = { key: string; values: unknown[]; differs: boolean; best: number | null; lower_is_better: boolean | null };
export type Compare = { runs: Run[]; config: CompareRow[]; metrics: CompareRow[] };

export type Figure = { id: string; filename: string; content_type: string; caption: string; url: string };
export type Evidence = EntityInfo & { link_id: string; note: string };
export type Result = EntityBase & {
  title: string;
  body: string;
  status: ResultStatus;
  stage: Stage | null;
  evidence: Evidence[];
  figures: Figure[];
  /** final round (PLAN C3): who checked it (not the author), when, and the check note */
  checked_by_user_id?: string | null;
  checked_by?: UserRef | null;
  checked_at?: string | null;
  check_note?: string;
  /** true when an issue about its evidence was opened or fixed after it was checked */
  needs_recheck?: boolean;
  client_key?: string | null;
  /** Open or confirmed issues that may affect this result (through its evidence). */
  open_issues?: IssueHit[];
  /** Fixed issues that affected this result when it was made: it may need a re-run. */
  fixed_issues?: IssueHit[];
};
export type ResultInput = {
  title: string;
  body?: string;
  status?: ResultStatus;
  stage?: Stage | null;
  evidence?: RefInput[];
};

export type StepBrief = {
  id: string;
  title: string;
  stage: Stage;
  status: StepStatus;
  why: string;
  command: string;
  source: string;
  exit_code: number | null;
  started_at: string | null;
  ended_at: string | null;
  duration_s: number | null;
};

export type TimelineItem = {
  kind: string;
  ts: string;
  stage: Stage | null;
  actor: ActorRef;
  summary: string;
  entity: EntityInfo | null;
  event: CairnEvent | null;
  step: StepBrief | null;
};
export type TimelineDay = { date: string; items: TimelineItem[] };
export type Timeline = { days: TimelineDay[]; count: number; next_before: string | null };

export type StageLane = {
  stage: Stage;
  steps: number;
  events: number;
  done: number;
  running: number;
  failed: number;
  first: string | null;
  last: string | null;
  counts: number[];
  recent: StepBrief[];
};
export type Lifecycle = { bucket: "day" | "week" | "month"; buckets: string[]; lanes: StageLane[] };

export type ActivityItem = { event: CairnEvent; entity: EntityInfo | null };
export type ActiveActor = { actor: ActorRef; last_ts: string; count: number; last_summary: string };
export type Activity = { items: ActivityItem[]; active: ActiveActor[]; last_seq: number };

// ---------------------------------------------------------------- query keys

export const logKeys = {
  all: (slug: string) => ["project", slug, "log"] as const,
  steps: (slug: string, p?: QueryParams) => ["project", slug, "log", "steps", p ?? {}] as const,
  step: (slug: string, id: string) => ["project", slug, "log", "step", id] as const,
  runs: (slug: string, p?: QueryParams) => ["project", slug, "log", "runs", p ?? {}] as const,
  run: (slug: string, id: string) => ["project", slug, "log", "run", id] as const,
  groups: (slug: string) => ["project", slug, "log", "groups"] as const,
  compare: (slug: string, ids: string[]) => ["project", slug, "log", "compare", ids] as const,
  results: (slug: string, p?: QueryParams) => ["project", slug, "log", "results", p ?? {}] as const,
  result: (slug: string, id: string) => ["project", slug, "log", "result", id] as const,
  timeline: (slug: string, p?: QueryParams) => ["project", slug, "log", "timeline", p ?? {}] as const,
  lifecycle: (slug: string, p?: QueryParams) => ["project", slug, "log", "lifecycle", p ?? {}] as const,
  activity: (slug: string, p?: QueryParams) => ["project", slug, "log", "activity", p ?? {}] as const,
  pointers: (slug: string, runId: string) => ["project", slug, "log", "pointers", runId] as const,
};

/** After any log write: refresh log queries plus the shared things that show them. */
function useInvalidateLog(slug: string) {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: logKeys.all(slug) });
    qc.invalidateQueries({ queryKey: ["project", slug, "links"] });
    qc.invalidateQueries({ queryKey: ["project", slug, "events"] });
    qc.invalidateQueries({ queryKey: ["project", slug, "entity"] });
    qc.invalidateQueries({ queryKey: ["project", slug, "feed"] });
  };
}

// ---------------------------------------------------------------- steps

export function useSteps(slug: string, params?: QueryParams) {
  return useQuery({
    queryKey: logKeys.steps(slug, params),
    queryFn: () => api.get<Page<Step>>(`/projects/${slug}/steps`, params),
    enabled: !!slug,
    placeholderData: keepPreviousData,
  });
}

export function useStep(slug: string, id: string) {
  return useQuery({
    queryKey: logKeys.step(slug, id),
    queryFn: () => api.get<Step>(`/projects/${slug}/steps/${id}`),
    enabled: !!slug && !!id,
  });
}

export function useLogStep(slug: string) {
  const done = useInvalidateLog(slug);
  return useMutation({
    mutationFn: ({ start, ...body }: StepInput & { start?: boolean }) =>
      api.post<Step>(`/projects/${slug}/steps${start ? "/start" : ""}`, body),
    onSuccess: done,
  });
}

export function useUpdateStep(slug: string, id: string) {
  const done = useInvalidateLog(slug);
  return useMutation({
    mutationFn: (body: Partial<StepInput>) => api.patch<Step>(`/projects/${slug}/steps/${id}`, body),
    onSuccess: done,
  });
}

export function useFinishStep(slug: string, id: string) {
  const done = useInvalidateLog(slug);
  return useMutation({
    mutationFn: (body: { status?: StepStatus; exit_code?: number | null; how?: string; outputs?: RefInput[] }) =>
      api.post<Step>(`/projects/${slug}/steps/${id}/finish`, body),
    onSuccess: done,
  });
}

export function useDeleteStep(slug: string) {
  const done = useInvalidateLog(slug);
  return useMutation({ mutationFn: (id: string) => api.del(`/projects/${slug}/steps/${id}`), onSuccess: done });
}

// ---------------------------------------------------------------- runs

export function useRuns(slug: string, params?: QueryParams) {
  return useQuery({
    queryKey: logKeys.runs(slug, params),
    queryFn: () => api.get<Page<Run>>(`/projects/${slug}/runs`, params),
    enabled: !!slug,
    placeholderData: keepPreviousData,
  });
}

export function useRunGroups(slug: string) {
  return useQuery({
    queryKey: logKeys.groups(slug),
    queryFn: () => api.get<GroupCount[]>(`/projects/${slug}/runs/groups`),
    enabled: !!slug,
  });
}

export function useRun(slug: string, id: string) {
  return useQuery({
    queryKey: logKeys.run(slug, id),
    queryFn: () => api.get<RunDetail>(`/projects/${slug}/runs/${id}`),
    enabled: !!slug && !!id,
  });
}

export function useCompareRuns(slug: string, ids: string[]) {
  return useQuery({
    queryKey: logKeys.compare(slug, ids),
    queryFn: () => api.get<Compare>(`/projects/${slug}/runs/compare`, { ids }),
    enabled: !!slug && ids.length >= 2 && ids.length <= 3,
  });
}

export function useCreateRun(slug: string) {
  const done = useInvalidateLog(slug);
  return useMutation({ mutationFn: (body: RunInput) => api.post<RunDetail>(`/projects/${slug}/runs`, body), onSuccess: done });
}

export function useUpdateRun(slug: string, id: string) {
  const done = useInvalidateLog(slug);
  return useMutation({
    mutationFn: (body: Partial<RunInput>) => api.patch<RunDetail>(`/projects/${slug}/runs/${id}`, body),
    onSuccess: done,
  });
}

export function useLogMetrics(slug: string, id: string) {
  const done = useInvalidateLog(slug);
  return useMutation({
    mutationFn: (metrics: Record<string, unknown>) => api.post<RunDetail>(`/projects/${slug}/runs/${id}/metrics`, { metrics }),
    onSuccess: done,
  });
}

export function useDeleteRun(slug: string) {
  const done = useInvalidateLog(slug);
  return useMutation({ mutationFn: (id: string) => api.del(`/projects/${slug}/runs/${id}`), onSuccess: done });
}

// Run pointers and annotations: the Run page uses module A's PointersPanel and AnnotationsPanel.

// ---------------------------------------------------------------- results (findings)

export function useResults(slug: string, params?: QueryParams) {
  return useQuery({
    queryKey: logKeys.results(slug, params),
    queryFn: () => api.get<Page<Result>>(`/projects/${slug}/findings`, params),
    enabled: !!slug,
    placeholderData: keepPreviousData,
  });
}

export function useResult(slug: string, id: string) {
  return useQuery({
    queryKey: logKeys.result(slug, id),
    queryFn: () => api.get<Result>(`/projects/${slug}/findings/${id}`),
    enabled: !!slug && !!id,
  });
}

/** Share a result. Also used by the Home feed composer (module J). */
export function createResult(slug: string, body: ResultInput) {
  return api.post<Result>(`/projects/${slug}/findings`, body);
}

export function useCreateResult(slug: string) {
  const done = useInvalidateLog(slug);
  return useMutation({ mutationFn: (body: ResultInput) => createResult(slug, body), onSuccess: done });
}

export function useUpdateResult(slug: string, id: string) {
  const done = useInvalidateLog(slug);
  return useMutation({
    mutationFn: (body: Partial<ResultInput>) => api.patch<Result>(`/projects/${slug}/findings/${id}`, body),
    onSuccess: done,
  });
}

export function useAddEvidence(slug: string, id: string) {
  const done = useInvalidateLog(slug);
  return useMutation({
    mutationFn: (ref: RefInput) => api.post<Result>(`/projects/${slug}/findings/${id}/evidence`, ref),
    onSuccess: done,
  });
}

export function useRemoveEvidence(slug: string, id: string) {
  const done = useInvalidateLog(slug);
  return useMutation({
    mutationFn: (ref: { type: string; id: string }) =>
      api.del<Result>(`/projects/${slug}/findings/${id}/evidence/${ref.type}/${encodeURIComponent(ref.id)}`),
    onSuccess: done,
  });
}

export function useDeleteResult(slug: string) {
  const done = useInvalidateLog(slug);
  return useMutation({ mutationFn: (id: string) => api.del(`/projects/${slug}/findings/${id}`), onSuccess: done });
}

// ---------------------------------------------------------------- timeline, lifecycle, activity

export function useTimeline(slug: string, params?: QueryParams) {
  return useQuery({
    queryKey: logKeys.timeline(slug, params),
    queryFn: () => api.get<Timeline>(`/projects/${slug}/timeline`, params),
    enabled: !!slug,
    placeholderData: keepPreviousData,
  });
}

/** Load older timeline pages with ?before= (not cached; the page keeps them in state). */
export function fetchTimeline(slug: string, params: QueryParams) {
  return api.get<Timeline>(`/projects/${slug}/timeline`, params);
}

export function useLifecycle(slug: string, params?: QueryParams) {
  return useQuery({
    queryKey: logKeys.lifecycle(slug, params),
    queryFn: () => api.get<Lifecycle>(`/projects/${slug}/timeline/stages`, params),
    enabled: !!slug,
    placeholderData: keepPreviousData,
  });
}

export function useActivity(slug: string, params?: QueryParams) {
  return useQuery({
    queryKey: logKeys.activity(slug, params),
    queryFn: () => api.get<Activity>(`/projects/${slug}/activity`, params),
    enabled: !!slug,
    refetchInterval: 60_000, // keeps "active now" fresh; new events come from the stream
  });
}

export type StreamState = "connecting" | "live" | "reconnecting" | "off";

/**
 * Live project events over Server-Sent Events (GET /activity/stream).
 * Calls onEvent for each new event. The browser reconnects by itself (Last-Event-ID).
 */
export function useActivityStream(slug: string, afterSeq: number | null, onEvent: (item: ActivityItem) => void, enabled = true): StreamState {
  const [state, setState] = useState<StreamState>("connecting");
  const cb = useRef(onEvent);
  cb.current = onEvent;
  useEffect(() => {
    if (!slug || afterSeq === null || !enabled || typeof EventSource === "undefined") {
      setState("off");
      return;
    }
    setState("connecting");
    let lastSeq = afterSeq;
    let es: EventSource | null = null;
    let closed = false;
    let retryTimer: number | undefined;
    const open = () => {
      setState((s) => (s === "live" ? "reconnecting" : s));
      es = new EventSource(apiUrl(`/projects/${slug}/activity/stream`, { after_seq: lastSeq }), { withCredentials: true });
      es.addEventListener("hello", () => setState("live"));
      es.addEventListener("event", (e) => {
        try {
          const item = JSON.parse((e as MessageEvent).data) as ActivityItem;
          if (item.event.seq > lastSeq) {
            lastSeq = item.event.seq;
            cb.current(item);
          }
        } catch {
          /* ignore a bad message */
        }
      });
      es.addEventListener("bye", (e) => {
        // server closed on purpose: on timeout reopen; when access was lost, stop
        let reason = "";
        try {
          reason = JSON.parse((e as MessageEvent).data).reason;
        } catch {
          /* ignore */
        }
        es?.close();
        if (reason === "forbidden") setState("off");
        else if (!closed) retryTimer = window.setTimeout(open, 500);
      });
      es.onerror = () => {
        if (closed) return;
        setState("reconnecting");
        if (es?.readyState === EventSource.CLOSED) {
          retryTimer = window.setTimeout(open, 3000);
        }
      };
    };
    open();
    return () => {
      closed = true;
      window.clearTimeout(retryTimer);
      es?.close();
    };
  }, [slug, afterSeq, enabled]);
  return state;
}
