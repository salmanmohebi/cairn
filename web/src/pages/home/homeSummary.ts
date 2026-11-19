/**
 * Home summary (PLAN C1): GET /api/projects/{slug}/home-summary, POST .../seen, POST .../checklist.
 * Backend: src/cairn/api/home.py.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "@/api/client";

export type HomeItem = { id: string; title: string; url: string; meta: string; ts: string | null };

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
  total: number;
};

export type SinceVisit = {
  since: string | null;
  first_visit: boolean;
  counts: Record<string, number>;
  total: number;
  by_people: number;
  by_agents: number;
};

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
};

const key = (slug: string) => ["project", slug, "home-summary"] as const;

/** The summary, or null when the server does not have the endpoint yet (older server). */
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

export function useSetChecklist(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (dismissed: boolean) => api.post<Checklist>(`/projects/${slug}/home-summary/checklist`, { dismissed }),
    onSuccess: (checklist) => {
      qc.setQueryData<HomeSummary | null>(key(slug), (old) => (old ? { ...old, checklist } : old));
    },
  });
}

/** Labels of the "since your last visit" counts, in the order they are shown. */
export const SINCE_LABELS: [string, string, string][] = [
  ["results", "new result", "new results"],
  ["decisions", "decision", "decisions"],
  ["issues", "new issue", "new issues"],
  ["ideas", "new idea", "new ideas"],
  ["discussions", "new discussion", "new discussions"],
  ["replies", "reply", "replies"],
  ["comments", "comment", "comments"],
  ["tasks", "new task", "new tasks"],
  ["docs", "new doc or meeting", "new docs or meetings"],
  ["runs", "new run", "new runs"],
  ["steps", "step", "steps"],
  ["papers", "new paper", "new papers"],
];

/** Where each "since" count links to (relative to the project). */
export const SINCE_LINKS: Record<string, string> = {
  results: "results",
  decisions: "decisions",
  issues: "issues",
  ideas: "ideas",
  discussions: "discussions",
  replies: "discussions",
  comments: "timeline?kind=talk",
  tasks: "tasks",
  docs: "docs",
  runs: "runs",
  steps: "steps",
  papers: "literature",
};
