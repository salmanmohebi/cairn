/**
 * Agent work sessions (D6): API calls and hooks. A session is what one agent (or one `cairn`
 * CLI call) did in one sitting; people review it on the project's Agents page.
 *
 * For other pages:
 *   useActiveSessions(slug)                 Home "Doing now" (sessions with work in the last 30 min)
 *   useSessionFor(slug, type, id)           "part of session ..." on an item page (SessionLine)
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/api/client";
import { formatDate } from "@/components/TimeAgo";

export type SessionPerson = { id: string | null; name: string };
/** steps, runs, results, file_edits, issues, decisions, datasets, data_files, tasks, ... */
export type SessionCounts = Record<string, number> & { file_edits: number };

export type AgentSession = {
  id: string;
  /** "claude-code (for Sara)" or "cairn CLI (Sara)" */
  who: string;
  agent: { id: string; name: string; kind: string } | null;
  for: SessionPerson | null;
  source: "mcp" | "cli" | "api";
  started_at: string;
  last_at: string;
  active: boolean;
  n_events: number;
  last_summary: string;
  note: string;
  reviewed_at: string | null;
  reviewed_by: SessionPerson | null;
  counts: SessionCounts;
  /** "3 steps, 1 run, 1 result, 2 file edits" */
  counts_text: string;
  /** the note is the automatic one ("Ended without a wrap-up: ...") */
  note_auto?: boolean;
  /** the structured wrap-up: done / open / check / next / for_agent (left_open for an automatic note) */
  wrap_up?: WrapUpFields | null;
};

export type LooseEnd = { kind: string; ref: string; why: string; fix: string; blocking: boolean };
export type WrapUpFields = {
  done?: string[];
  open?: string[];
  check?: string[];
  next?: string[];
  for_agent?: string;
  left_open?: Pick<LooseEnd, "kind" | "ref" | "why" | "blocking">[];
};
export type SessionCheck = { session: string | null; items: LooseEnd[]; blocking: number };

export type SessionItem = {
  type: string;
  id: string;
  title: string;
  url: string;
  status: string | null;
  did: string[];
  summary: string;
  at: string | null;
  file_edit: boolean;
};

export type AgentSessionDetail = AgentSession & { items: SessionItem[] };
export type SessionDiff = { available: boolean; files: { path: string; added: number; removed: number }[]; patch: string; truncated: boolean };
export type AiUseStatement = {
  markdown: string;
  cff: string;
  agents: number;
  agent_results: number;
  agent_results_checked: number;
  sessions: number;
  sessions_reviewed: number;
};

const base = (slug: string) => `/projects/${slug}/agent-sessions`;
export const sessionKeys = {
  all: (slug: string) => ["agent-sessions", slug] as const,
};

export function useAgentSessions(slug: string, opts: { unreviewed?: boolean; limit?: number } = {}) {
  return useQuery({
    queryKey: [...sessionKeys.all(slug), "list", opts],
    queryFn: () => api.get<{ items: AgentSession[]; total: number }>(base(slug), { unreviewed: opts.unreviewed || undefined, limit: opts.limit ?? 20 }),
    refetchInterval: 60_000,
  });
}

/** Home "Doing now": agent sessions with work in the last 30 minutes. */
export function useActiveSessions(slug: string | undefined) {
  return useQuery({
    queryKey: [...sessionKeys.all(slug ?? ""), "active"],
    queryFn: () => api.get<{ items: AgentSession[]; total: number }>(base(slug!), { active: true, limit: 10 }),
    enabled: !!slug,
    refetchInterval: 30_000,
  });
}

export function useAgentSession(slug: string, sid: string | null) {
  return useQuery({
    queryKey: [...sessionKeys.all(slug), "one", sid],
    queryFn: () => api.get<AgentSessionDetail>(`${base(slug)}/${sid}`),
    enabled: !!sid,
  });
}

export function useSessionDiff(slug: string, sid: string, enabled: boolean) {
  return useQuery({
    queryKey: [...sessionKeys.all(slug), "diff", sid],
    queryFn: () => api.get<SessionDiff>(`${base(slug)}/${sid}/diff`),
    enabled,
    staleTime: 60_000,
  });
}

/** What a session leaves open ("Left open" on the card; the same list as check_my_session). */
export function useSessionCheck(slug: string, sid: string, enabled: boolean) {
  return useQuery({
    queryKey: [...sessionKeys.all(slug), "check", sid],
    queryFn: () => api.get<SessionCheck>(`${base(slug)}/${sid}/check`),
    enabled,
    staleTime: 30_000,
  });
}

/** The session that made an item, or null ("part of session ..."). */
export function useSessionFor(slug: string, type: string, id: string | undefined) {
  return useQuery({
    queryKey: [...sessionKeys.all(slug), "for", type, id],
    queryFn: () => api.get<AgentSession | null>(`${base(slug)}/for/${type}/${encodeURIComponent(id!)}`),
    enabled: !!id,
    staleTime: 60_000,
  });
}

export function useReviewSession(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, on }: { id: string; on: boolean }) =>
      on ? api.post<AgentSession>(`${base(slug)}/${id}/review`) : api.del<AgentSession>(`${base(slug)}/${id}/review`),
    onSuccess: () => qc.invalidateQueries({ queryKey: sessionKeys.all(slug) }),
  });
}

export function useAiUseStatement(slug: string, submission: string | undefined, enabled: boolean) {
  return useQuery({
    queryKey: ["ai-use-statement", slug, submission ?? ""],
    queryFn: () => api.get<AiUseStatement>(`/projects/${slug}/ai-use-statement`, { submission }),
    enabled,
  });
}

/** "Tue 24 Nov, 14:02–15:30" (one day) or "24 Nov 14:02 – 25 Nov 09:10". */
export function sessionWhen(s: Pick<AgentSession, "started_at" | "last_at">): string {
  const a = new Date(s.started_at);
  const b = new Date(s.last_at);
  if (formatDate(a, "yyyy-MM-dd") === formatDate(b, "yyyy-MM-dd")) {
    const end = formatDate(b, "HH:mm");
    const start = formatDate(a, "HH:mm");
    return `${formatDate(a, "EEE d MMM")}, ${start}${end !== start ? `–${end}` : ""}`;
  }
  return `${formatDate(a, "d MMM HH:mm")} – ${formatDate(b, "d MMM HH:mm")}`;
}

