/**
 * Module F (agents): typed API calls and React Query hooks for agents, API tokens,
 * the agents of a project, and the MCP connect info.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type { AgentRef, CairnEvent, UserRef } from "./core";

// ---------------------------------------------------------------- types

export const AGENT_KINDS = ["claude-code", "codex", "cursor", "custom"] as const;
export type AgentKind = (typeof AGENT_KINDS)[number];

export const AGENT_KIND_LABELS: Record<string, string> = {
  "claude-code": "Claude Code",
  codex: "Codex",
  cursor: "Cursor",
  custom: "Other MCP client",
};

export type Agent = {
  id: string;
  name: string;
  kind: string;
  description: string;
  created_at: string;
  updated_at: string;
  owner: UserRef;
  /** active (not revoked) tokens */
  token_count: number;
  last_used_at: string | null;
  event_count: number;
  last_active_at: string | null;
  /** final round: set while the agent is paused (its tokens are refused) */
  paused_at?: string | null;
};

export type AgentProject = { slug: string; name: string; event_count: number; last_active_at: string | null };
export type ProjectEvent = CairnEvent & { project_slug: string };
export type AgentDetail = Agent & { projects: AgentProject[]; recent_events: ProjectEvent[] };

/** "log" (final round, PLAN D6): add work (steps, runs, draft results, comments...) but no status changes or closing. */
export type Scope = "read" | "write" | "log";

export type ApiToken = {
  id: string;
  name: string;
  prefix: string;
  scopes: Scope[];
  agent: AgentRef | null;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  active: boolean;
  /** final round: the project slugs the token is limited to (null = all) */
  projects?: string[] | null;
  /** final round: when the token stops working (null = never) */
  expires_at?: string | null;
};
/** Returned once, when the token is created. */
export type ApiTokenCreated = ApiToken & { token: string };

export type AgentCreated = { agent: Agent; token: ApiTokenCreated | null };
export type AgentDeleted = { deleted: boolean; revoked_tokens: number; detail: string };

export type ProjectAgent = {
  agent: AgentRef;
  owner: UserRef;
  is_mine: boolean;
  event_count: number;
  last_active_at: string | null;
  last_summary: string;
};

export type McpTool = { name: string; title: string; description: string; read_only: boolean };
export type ConnectSnippet = { title: string; code: string; note: string };
export type ConnectClient = "claude" | "codex" | "cursor" | "other";
export type ProjectAgentRules = { slug: string; name: string; agent_rules: string; can_edit: boolean };
export type ConnectInfo = {
  base_url: string;
  mcp_url: string;
  server_name: string;
  tools: McpTool[];
  /** the placeholder in the snippets that the new token replaces */
  token_placeholder: string;
  env_var: string;
  /** copy-paste setup per client, made by the server (the one source of this text) */
  snippets: Partial<Record<ConnectClient, ConnectSnippet[]>>;
  /** suggested text for CLAUDE.md / AGENTS.md */
  instructions: string;
  project: ProjectAgentRules | null;
};

export type AgentInput = {
  name: string;
  kind: AgentKind;
  description?: string;
  create_token?: boolean;
  /** limits of the first token: only these projects (null = all my projects) */
  projects?: string[] | null;
  /** the first token stops working after this many days (null = never) */
  expires_in_days?: number | null;
};
export type TokenInput = { name: string; agent_id?: string | null; scopes: Scope[]; projects?: string[] | null; expires_at?: string | null };

// ---------------------------------------------------------------- query keys

export const agentKeys = {
  all: ["agents"] as const,
  list: ["agents", "list"] as const,
  detail: (id: string) => ["agents", "detail", id] as const,
  tokens: (includeRevoked: boolean) => ["agents", "tokens", includeRevoked] as const,
  connect: (project: string | null) => ["agents", "connect-info", project ?? ""] as const,
  project: (slug: string) => ["project", slug, "agents"] as const,
  rules: (slug: string) => ["project", slug, "agent-rules"] as const,
};

// ---------------------------------------------------------------- hooks

export function useAgents(enabled = true) {
  return useQuery({ queryKey: agentKeys.list, queryFn: () => api.get<Agent[]>("/agents"), enabled });
}

export function useAgent(id: string | undefined) {
  return useQuery({
    queryKey: agentKeys.detail(id ?? ""),
    queryFn: () => api.get<AgentDetail>(`/agents/${id}`),
    enabled: !!id,
  });
}

export function useTokens(includeRevoked = false, enabled = true) {
  return useQuery({
    queryKey: agentKeys.tokens(includeRevoked),
    queryFn: () => api.get<ApiToken[]>("/tokens", { include_revoked: includeRevoked || undefined }),
    enabled,
  });
}

export function useConnectInfo(project: string | null = null) {
  return useQuery({
    queryKey: agentKeys.connect(project),
    queryFn: () => api.get<ConnectInfo>("/agents/connect-info", { project: project || undefined }),
    staleTime: 300_000,
  });
}

export function useAgentRules(slug: string) {
  return useQuery({ queryKey: agentKeys.rules(slug), queryFn: () => api.get<ProjectAgentRules>(`/projects/${slug}/agent-rules`), enabled: !!slug });
}

export function useSaveAgentRules(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (agent_rules: string) => api.put<ProjectAgentRules>(`/projects/${slug}/agent-rules`, { agent_rules }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: agentKeys.rules(slug) });
      qc.invalidateQueries({ queryKey: ["agents", "connect-info"] });
    },
  });
}

export function useProjectAgents(slug: string) {
  return useQuery({
    queryKey: agentKeys.project(slug),
    queryFn: () => api.get<ProjectAgent[]>(`/projects/${slug}/agents`),
    enabled: !!slug,
  });
}

function useInvalidateAgents() {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: agentKeys.all });
    qc.invalidateQueries({ predicate: (q) => q.queryKey[0] === "project" && q.queryKey[2] === "agents" });
  };
}

export function useCreateAgent() {
  const invalidate = useInvalidateAgents();
  return useMutation({ mutationFn: (body: AgentInput) => api.post<AgentCreated>("/agents", body), onSuccess: invalidate });
}

export function useUpdateAgent(id: string) {
  const invalidate = useInvalidateAgents();
  return useMutation({
    mutationFn: (body: Partial<Pick<Agent, "name" | "description">> & { kind?: AgentKind }) => api.patch<Agent>(`/agents/${id}`, body),
    onSuccess: invalidate,
  });
}

export function useDeleteAgent() {
  const invalidate = useInvalidateAgents();
  return useMutation({ mutationFn: (id: string) => api.del<AgentDeleted>(`/agents/${id}`), onSuccess: invalidate });
}

export function useCreateToken() {
  const invalidate = useInvalidateAgents();
  return useMutation({ mutationFn: (body: TokenInput) => api.post<ApiTokenCreated>("/tokens", body), onSuccess: invalidate });
}

/** Pause (its tokens can read but not write) or resume one of my agents. */
export function usePauseAgent() {
  const invalidate = useInvalidateAgents();
  return useMutation({
    mutationFn: ({ id, paused }: { id: string; paused: boolean }) => api.post<Agent>(`/agents/${id}/${paused ? "pause" : "resume"}`),
    onSuccess: invalidate,
  });
}

export function useRevokeToken() {
  const invalidate = useInvalidateAgents();
  return useMutation({ mutationFn: (id: string) => api.post<ApiToken>(`/tokens/${id}/revoke`), onSuccess: invalidate });
}

// ---------------------------------------------------------------- connect snippets

/** Put the new token into a snippet from the server (only the "export CAIRN_TOKEN=" line has it). */
export function fillToken(code: string, placeholder: string, token: string | null): string {
  return token ? code.split(placeholder).join(token) : code;
}

/** Access levels of a token, as the Connect page and the token form show them. */
export type Access = "log" | "write" | "read";
export const ACCESS_SCOPES: Record<Access, Scope[]> = { log: ["read", "log"], write: ["read", "write"], read: ["read"] };
export const ACCESS_LABELS: Record<Access, string> = {
  log: "Log work (recommended)",
  write: "Full access",
  read: "Read only",
};
export const ACCESS_HINTS: Record<Access, string> = {
  log: "Steps, runs, draft results, comments, ideas, issues and notes. No status changes, no closing, no overwriting.",
  write: "Everything you can do in the project, also closing issues and accepting decisions.",
  read: "Can look, never changes anything.",
};

export function accessOf(scopes: string[]): Access {
  if (scopes.includes("write")) return "write";
  if (scopes.includes("log")) return "log";
  return "read";
}

/** Expiry choices: days from now, or null for never. */
export const EXPIRY_CHOICES: { value: string; label: string; days: number | null }[] = [
  { value: "90", label: "In 90 days", days: 90 },
  { value: "365", label: "In 1 year", days: 365 },
  { value: "never", label: "Never", days: null },
];

export function expiryDate(choice: string): string | null {
  const days = EXPIRY_CHOICES.find((c) => c.value === choice)?.days ?? null;
  return days === null ? null : new Date(Date.now() + days * 86_400_000).toISOString();
}
