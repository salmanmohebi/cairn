/**
 * Home summary (PLAN C1): GET /api/projects/{slug}/home-summary, POST .../seen, POST .../checklist.
 * Backend: src/cairn/api/home.py.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { api, ApiError } from "@/api/client";
import type { ActorRef } from "@/api/core";
import type { WaitingItem } from "@/api/inbox";

export type HomeItem = { id: string; title: string; url: string; meta: string; ts: string | null; label?: string };

export type NeedsYou = {
  tasks: HomeItem[];
  tasks_total: number;
  mentions: HomeItem[];
  mentions_total: number;
  issues: HomeItem[];
  issues_total: number;
  checks: HomeItem[];
  checks_total: number;
  stale_steps: HomeItem[];
  stale_total: number;
  runs: HomeItem[];
  runs_total: number;
  total: number;
};

export type SinceItem = { kind: string; title: string; url: string; by: ActorRef; at: string; touches_you: boolean; why: string };

export type SinceVisit = {
  since: string | null;
  first_visit: boolean;
  counts: Record<string, number>;
  total: number;
  by_people: number;
  by_agents: number;
  summary: string;
  items: SinceItem[];
  issues_on_your_data: number;
};

export type DoingRow = {
  kind: "step" | "run" | "task" | "session";
  id: string;
  who: ActorRef;
  what: string;
  url: string;
  since: string | null;
  state: AgentStateKey | "lost" | null;
  /** "Waiting for Lena", "No update for 7 days" */
  state_label?: string | null;
  /** the user the agent waits for (the UI says "Waiting for you" to this person only) */
  state_person?: string | null;
};
/** quiet: "working", but no sign of life for 48 h (computed) */
export type AgentStateKey = "working" | "waiting" | "done" | "failed" | "quiet";
export type AgentState = {
  state: AgentStateKey;
  label: string;
  since: string | null;
  note: string;
  agent: { id: string; name: string; kind: string } | null;
  person?: { id: string; name: string } | null;
};
export type DoingNow = { items: DoingRow[]; total: number; task_states: Record<string, AgentState> };
export type TidyItem = { key: string; ref: string; title: string; url: string; line: string };
export type FirstWeekItem = { key: string; label: string; done: boolean; url: string };
export type FirstWeek = { show: boolean; items: FirstWeekItem[]; done: number; total: number };

export type ChecklistItem = { key: string; label: string; done: boolean; url: string };
export type Checklist = { show: boolean; can_dismiss: boolean; dismissed_at: string | null; items: ChecklistItem[]; done: number; total: number };

export type HomeSummary = {
  member: boolean;
  role: string | null;
  new_member: boolean;
  needs_you: NeedsYou;
  since: SinceVisit | null;
  checklist: Checklist;
  last_seen_at: string | null;
  doing_now?: DoingNow;
  waiting?: { items: WaitingItem[]; total: number };
  tidy_up?: TidyItem[];
  first_week?: FirstWeek;
};

export const homeSummaryKey = (slug: string) => ["project", slug, "home-summary"] as const;
const key = homeSummaryKey;

/** The summary, or null when the server does not have the endpoint yet (older server). */
/** Doing now (GET /projects/{slug}/doing): also the agent state of each task in Doing
 * (`task_states[task.id]`), used on the Tasks board and the task page. */
export function useDoingNow(slug: string, enabled = true) {
  return useQuery({
    queryKey: ["project", slug, "doing"],
    queryFn: () => api.get<DoingNow>(`/projects/${slug}/doing`),
    enabled: !!slug && enabled,
    staleTime: 30_000,
  });
}

export function useHomeSummary(slug: string) {
  return useQuery({
    queryKey: key(slug),
    queryFn: async () => {
      try {
        return await api.get<HomeSummary>(`/projects/${slug}/home-summary`);
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) return null;
        throw err;
      }
    },
    enabled: !!slug,
    staleTime: 60_000,
    // "since your last visit" must not change under the reader while the page is open
    refetchOnWindowFocus: false,
  });
}

/** Tell the server I saw Home now (once per page view). Errors are ignored. */
export async function markHomeSeen(slug: string): Promise<void> {
  try {
    await api.post(`/projects/${slug}/home-summary/seen`);
  } catch {
    /* not a member, or an older server: nothing to remember */
  }
}

/** "Mark all seen": "Since your last visit" starts again now. */
export function useMarkAllSeen(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post(`/projects/${slug}/home-summary/seen`, { all: true }),
    onSuccess: () => qc.invalidateQueries({ queryKey: key(slug) }),
  });
}

/** Tick one item of my first-week list ("start_here", "decisions", "data") or hide it ("dismissed"). */
export function useTickFirstWeek(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (k: string) => api.post<FirstWeek>(`/projects/${slug}/home-summary/first-week`, { key: k }),
    onSuccess: (first_week) => qc.setQueryData<HomeSummary | null>(key(slug), (old) => (old ? { ...old, first_week } : old)),
  });
}

/**
 * Tick a first-week item when the person opens a page of that kind (a decision, a dataset), but
 * only when the cached Home summary says the list is open and the item is not done yet. Never
 * fetches by itself, so other pages pay nothing.
 */
export function useFirstWeekTick(slug: string, itemKey: string | null) {
  const qc = useQueryClient();
  useEffect(() => {
    if (!slug || !itemKey) return;
    const summary = qc.getQueryData<HomeSummary | null>(key(slug));
    const item = summary?.first_week?.show ? summary.first_week.items.find((i) => i.key === itemKey) : undefined;
    if (!item || item.done) return;
    api
      .post<FirstWeek>(`/projects/${slug}/home-summary/first-week`, { key: itemKey })
      .then((first_week) => qc.setQueryData<HomeSummary | null>(key(slug), (old) => (old ? { ...old, first_week } : old)))
      .catch(() => undefined);
  }, [qc, slug, itemKey]);
}

export function useSetChecklist(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (dismissed: boolean) => api.post<Checklist>(`/projects/${slug}/home-summary/checklist`, { dismissed }),
    onSuccess: (checklist) => {
      qc.setQueryData<HomeSummary | null>(key(slug), (old) => (old ? { ...old, checklist } : old));
    },
  });
}
