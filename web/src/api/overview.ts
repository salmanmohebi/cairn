/**
 * Module G (overview, search, graph, settings): typed API calls and React Query hooks.
 * Shared types (Page, ActorRef, Graph, SearchHit, ImpactItem, ...) come from ./core.
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import { qk, type ActorRef, type Graph, type ImpactItem, type Member, type Me, type Page, type Project, type Role, type SearchHit } from "./core";

// ---------------------------------------------------------------- overview

export type OverviewCounts = {
  ideas: number;
  ideas_open: number;
  boards_open: number;
  threads_open: number;
  results: number;
  tasks_open: number;
  issues_open: number;
  decisions: number;
  datasets: number;
  runs: number;
  steps: number;
  papers: number;
  docs: number;
  meetings: number;
  members: number;
  events: number;
};

export type StageProgress = {
  stage: string;
  steps: number;
  by_status: Record<string, number>;
  last_activity_at: string | null;
  last_summary: string;
};

export type OverviewIssue = {
  id: string;
  number: number;
  title: string;
  severity: "low" | "medium" | "high" | "critical";
  status: string;
  kind: string;
  stage: string | null;
  url: string;
  created_at: string;
};

export type OverviewTask = {
  id: string;
  number: number;
  title: string;
  status: string;
  priority: string;
  stage: string | null;
  due_date: string | null;
  assignee: ActorRef;
  url: string;
  updated_at: string;
};

export type OverviewStep = {
  id: string;
  title: string;
  stage: string;
  status: string;
  source: string;
  created_at: string;
  created_by: ActorRef;
  url: string;
};

export type OverviewDecision = { id: string; number: number; title: string; status: string; decided_on: string | null; created_at: string; url: string };

export type OverviewSuggestion = { id: string; title: string; source: string; reason: string; score: number | null; year: number | null; url: string; created_at: string };

export type ActiveActor = { actor: ActorRef; last_seen: string; events: number; last_summary: string; last_url: string };

export type Overview = {
  project_id: string;
  slug: string;
  start_here: string;
  counts: OverviewCounts;
  stages: StageProgress[];
  issues: { open_total: number; by_severity: Record<string, number>; items: OverviewIssue[] };
  tasks: { total: number; by_status: Record<string, number>; active: OverviewTask[] };
  latest_steps: OverviewStep[];
  recent_decisions: OverviewDecision[];
  suggestions: { pending_total: number; items: OverviewSuggestion[] };
  active_now: ActiveActor[];
  active_minutes: number;
  last_event_at: string | null;
  generated_at: string;
};

export const overviewKey = (slug: string) => ["project", slug, "overview"] as const;

/** The project dashboard. Refreshes every 30 s so "active now" stays fresh. */
export function useOverview(slug: string) {
  return useQuery({
    queryKey: overviewKey(slug),
    queryFn: () => api.get<Overview>(`/projects/${slug}/overview`),
    enabled: !!slug,
    refetchInterval: 30_000,
  });
}

// ---------------------------------------------------------------- projects (settings)

export type ProjectPatch = Partial<Pick<Project, "name" | "description" | "visibility" | "start_here" | "slug">>;

export function useUpdateProject(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: ProjectPatch) => api.patch<Project>(`/projects/${slug}`, body),
    onSuccess: (p) => {
      qc.setQueryData(qk.project(p.slug), p);
      qc.invalidateQueries({ queryKey: ["projects"] });
      qc.invalidateQueries({ queryKey: overviewKey(slug) });
      qc.invalidateQueries({ queryKey: qk.project(slug) });
    },
  });
}

export function useDeleteProject(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.del(`/projects/${slug}`),
    onSuccess: () => {
      qc.removeQueries({ queryKey: ["project", slug] });
      qc.invalidateQueries({ queryKey: ["projects"] });
    },
  });
}

/** Archive (read-only) or unarchive a project. Owner only. */
export function useArchiveProject(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (archived: boolean) => api.post<Project>(`/projects/${slug}/${archived ? "archive" : "unarchive"}`),
    onSuccess: (p) => {
      qc.setQueryData(qk.project(p.slug), p);
      qc.invalidateQueries({ queryKey: ["projects"] });
      qc.invalidateQueries({ queryKey: ["project", slug] });
    },
  });
}

export function useAddMember(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { email: string; role: Role }) => api.post<Member>(`/projects/${slug}/members`, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: qk.members(slug) });
      qc.invalidateQueries({ queryKey: qk.project(slug) });
    },
  });
}

export function useUpdateMember(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ userId, role }: { userId: string; role: Role }) => api.patch<Member>(`/projects/${slug}/members/${userId}`, { role }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: qk.members(slug) });
      qc.invalidateQueries({ queryKey: qk.project(slug) });
    },
  });
}

export function useRemoveMember(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (userId: string) => api.del(`/projects/${slug}/members/${userId}`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: qk.members(slug) });
      qc.invalidateQueries({ queryKey: qk.project(slug) });
      qc.invalidateQueries({ queryKey: ["projects"] });
    },
  });
}

// ---------------------------------------------------------------- user settings

export function useUpdateMe() {
  const qc = useQueryClient();
  return useMutation({
    /** With a new password, other browser sessions end; `revoke_tokens` also revokes all API tokens. */
    mutationFn: (body: { name?: string; password?: string; current_password?: string; revoke_tokens?: boolean }) => api.patch<Me>("/me", body),
    onSuccess: (me, body) => {
      qc.setQueryData(qk.me, me);
      // Token lists live under ["agents", ...] (see api/agents.ts).
      if (body.revoke_tokens) qc.invalidateQueries({ queryKey: ["agents"] });
    },
  });
}

// ---------------------------------------------------------------- search

export type SearchParams = { q: string; types?: string[]; limit?: number; offset?: number; includePublic?: boolean };

/** Search one project (slug given) or all your projects (slug empty). */
export function useSearch(slug: string | undefined, p: SearchParams) {
  const q = p.q.trim();
  return useQuery({
    queryKey: ["search", slug ?? "", q, p.types ?? [], p.limit ?? 20, p.offset ?? 0, !!p.includePublic],
    queryFn: ({ signal }) =>
      api.get<Page<SearchHit>>(
        slug ? `/projects/${slug}/search` : "/search",
        { q, types: p.types, limit: p.limit ?? 20, offset: p.offset ?? 0, include_public: slug ? undefined : p.includePublic || undefined },
        signal,
      ),
    enabled: q.length > 0,
    placeholderData: keepPreviousData,
    staleTime: 10_000,
  });
}

// ---------------------------------------------------------------- graph

export function useGraph(slug: string, params: { types?: string[]; rels?: string[]; focus?: string; depth?: number }) {
  return useQuery({
    queryKey: ["project", slug, "graph", params],
    queryFn: () => api.get<Graph>(`/projects/${slug}/graph`, { types: params.types, rels: params.rels, focus: params.focus, depth: params.depth }),
    enabled: !!slug,
    placeholderData: keepPreviousData,
  });
}

export function useImpact(slug: string, type: string | undefined, id: string | undefined) {
  return useQuery({
    queryKey: ["project", slug, "impact", type ?? "", id ?? ""],
    queryFn: () => api.get<Page<ImpactItem>>(`/projects/${slug}/impact/${type}/${encodeURIComponent(id ?? "")}`),
    enabled: !!slug && !!type && !!id,
    retry: false,
  });
}
