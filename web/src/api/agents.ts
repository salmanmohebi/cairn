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
export type ConnectInfo = { base_url: string; mcp_url: string; server_name: string; tools: McpTool[] };

export type AgentInput = { name: string; kind: AgentKind; description?: string; create_token?: boolean };
export type TokenInput = { name: string; agent_id?: string | null; scopes: Scope[]; projects?: string[] | null; expires_at?: string | null };

// ---------------------------------------------------------------- query keys

export const agentKeys = {
  all: ["agents"] as const,
  list: ["agents", "list"] as const,
  detail: (id: string) => ["agents", "detail", id] as const,
  tokens: (includeRevoked: boolean) => ["agents", "tokens", includeRevoked] as const,
  connect: ["agents", "connect-info"] as const,
  project: (slug: string) => ["project", slug, "agents"] as const,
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

export function useConnectInfo() {
  return useQuery({ queryKey: agentKeys.connect, queryFn: () => api.get<ConnectInfo>("/agents/connect-info"), staleTime: 300_000 });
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

export function useRevokeToken() {
  const invalidate = useInvalidateAgents();
  return useMutation({ mutationFn: (id: string) => api.post<ApiToken>(`/tokens/${id}/revoke`), onSuccess: invalidate });
}

// ---------------------------------------------------------------- connect snippets

/** The MCP endpoint as the browser sees it (works behind the Vite proxy and in production). */
export function mcpUrlFromBrowser(): string {
  return `${window.location.origin}/mcp`;
}

export const TOKEN_PLACEHOLDER = "<YOUR_CAIRN_TOKEN>";

export function claudeCodeCommand(mcpUrl: string, token: string): string {
  return `claude mcp add --transport http cairn ${mcpUrl} \\\n  --header "Authorization: Bearer ${token}"`;
}

export function codexConfig(mcpUrl: string): string {
  return [
    "# ~/.codex/config.toml",
    "[mcp_servers.cairn]",
    `url = "${mcpUrl}"`,
    'bearer_token_env_var = "CAIRN_TOKEN"',
  ].join("\n");
}

export function codexEnv(token: string): string {
  return `export CAIRN_TOKEN="${token}"   # add to your shell profile`;
}

export function cursorConfig(mcpUrl: string, token: string): string {
  return JSON.stringify({ mcpServers: { cairn: { url: mcpUrl, headers: { Authorization: `Bearer ${token}` } } } }, null, 2);
}

export function genericMcpJson(mcpUrl: string, token: string): string {
  return JSON.stringify({ mcpServers: { cairn: { type: "http", url: mcpUrl, headers: { Authorization: `Bearer ${token}` } } } }, null, 2);
}

/** Suggested text for CLAUDE.md / AGENTS.md in the user's code repo. */
export function agentInstructions(projectSlug: string | null): string {
  const project = projectSlug ?? "<project-slug>";
  return `## Cairn (shared research log)

This repo belongs to the Cairn project \`${project}\`. Use the \`cairn\` MCP tools to keep a clear
trail of your work, so the team can follow it.

- At the start, call \`get_project_state(project="${project}")\`. If a task matches your work, \`claim_task\`.
- After each meaningful step, call \`log_step\` with: title (what), **why** (the reason - always),
  how (method, key parameters), stage, the command, git commit, and inputs/outputs as refs
  ("dataset:<slug>", "run:<id>"). For long jobs use \`start_step\` and \`finish_step\`.
- Problems in data or code: \`report_issue\` (say what it affects).
- Training or evaluation: \`register_run\` with the intent, config and metrics.
- Results worth sharing: \`share_result\` with the claim and the evidence refs.
- Choices others should know about: \`record_decision\`.
- Never put secrets, tokens or personal data in Cairn. Never upload data; use \`add_pointer\`.
- Read the \`cairn://guide\` resource if you are unsure.
`;
}
