/**
 * Module K (SPEC-V2 K): GitHub repos, issues, PRs, commits and your GitHub token.
 * Backend: src/cairn/api/github.py. The token is never sent back by the server.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type QueryParams } from "./client";

// ---------------------------------------------------------------- types

export type GitHubToken = {
  connected: boolean;
  login: string;
  scopes: string[];
  last4: string;
  token_kind: string;
  checked_at: string | null;
  error: string;
};

export type RepoCounts = { open_issues: number; closed_issues: number; open_prs: number; closed_prs: number; commits: number };
export type Release = { tag: string; name: string; url: string; published_at: string; prerelease?: boolean; draft?: boolean };

export type Repo = {
  id: string;
  /** "owner/name" */
  key: string;
  owner: string;
  name: string;
  why: string;
  default_branch: string;
  /** the repo on GitHub */
  url: string;
  /** the repo page in Cairn */
  cairn_url: string;
  description: string;
  private: boolean | null;
  archived: boolean;
  stars: number;
  connected_by: { id: string; name: string } | null;
  reads_with_token: boolean;
  auto_import_label: string;
  last_synced_at: string | null;
  last_error: string;
  counts: RepoCounts;
  releases: Release[];
  readme: string | null;
  /** private on GitHub and you are not a project member: no issues, commits or README */
  hidden: boolean;
  created_at: string;
};

export type LinkedEntity = { type: string; id: string; title: string; url: string; status: string | null; number: number | null };

export type GhItemKind = "issue" | "pr";
export type GhItemState = "open" | "closed" | "merged";

export type GhItem = {
  id: string;
  /** "owner/name#12" */
  key: string;
  repo: string;
  number: number;
  kind: GhItemKind;
  title: string;
  state: GhItemState;
  labels: string[];
  assignees: string[];
  author: string;
  comments: number;
  url: string;
  cairn_url: string;
  created_at: string | null;
  updated_at: string | null;
  closed_at: string | null;
  body: string | null;
  tracked_by: LinkedEntity[];
};

export type StepRef = { id: string; title: string; url: string; status: string };
export type GhCommit = { sha: string; short_sha: string; title: string; message: string; author: string; date: string | null; url: string; steps: StepRef[] };

export type SyncResult = { ok: boolean; error: string; new_items: number; updated_items: number; commits: number; imported: { key: string; type: string; id: string; number: number }[]; repo: Repo };

export type TrackedItem = { link_id: string; key: string; repo: string; number: number | null; found: boolean; title: string; state: string; kind: string; url: string; cairn_url: string; synced_at: string | null };
export type TrackedCommit = { sha: string; short_sha: string; repo: string; title: string; url: string; repo_url: string };
export type Tracked = { items: TrackedItem[]; commits: TrackedCommit[] };

export type RepoInput = { repo: string; why?: string; auto_import_label?: string | null; default_branch?: string | null; sync?: boolean };
export type RepoPatch = { why?: string; default_branch?: string; auto_import_label?: string | null; use_my_token?: boolean };
export type CreateIssueInput = { repo: string; title: string; body: string; link_to?: { type: string; id: string } | null };
export type ImportResult = { created: boolean; entity: LinkedEntity; item: GhItem };

/** Entity types the "Create GitHub issue" button shows on. */
export const ISSUE_SOURCE_TYPES = ["issue", "task", "idea", "decision", "finding", "comment"] as const;

// ---------------------------------------------------------------- keys

const repoPath = (slug: string, key: string) => `/projects/${slug}/repos/${key}`;

export const ghKeys = {
  token: ["github", "token"] as const,
  repos: (slug: string) => ["github", slug, "repos"] as const,
  repo: (slug: string, key: string) => ["github", slug, "repo", key] as const,
  items: (slug: string, key: string, params?: QueryParams) => ["github", slug, "items", key, params ?? {}] as const,
  item: (slug: string, key: string, number: number) => ["github", slug, "item", key, number] as const,
  commits: (slug: string, key: string) => ["github", slug, "commits", key] as const,
  tracked: (slug: string, type: string, id: string) => ["github", slug, "tracked", type, id] as const,
  draft: (slug: string, type: string, id: string) => ["github", slug, "draft", type, id] as const,
  byKey: (slug: string, key: string) => ["github", slug, "by-key", key] as const,
  all: (slug: string) => ["github", slug] as const,
};

// ---------------------------------------------------------------- your token

export function useGitHubToken(enabled = true) {
  return useQuery({ queryKey: ghKeys.token, queryFn: () => api.get<GitHubToken>("/me/github"), enabled, staleTime: 30_000 });
}

export function useSaveGitHubToken() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (token: string) => api.put<GitHubToken>("/me/github", { token }),
    onSuccess: (data) => qc.setQueryData(ghKeys.token, data),
  });
}

export function useTestGitHubToken() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<GitHubToken>("/me/github/test"),
    onSuccess: (data) => qc.setQueryData(ghKeys.token, data),
  });
}

export function useDeleteGitHubToken() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.del("/me/github"),
    onSuccess: () => qc.setQueryData<GitHubToken>(ghKeys.token, { connected: false, login: "", scopes: [], last4: "", token_kind: "", checked_at: null, error: "" }),
  });
}

// ---------------------------------------------------------------- repos

export function useRepos(slug: string) {
  return useQuery({ queryKey: ghKeys.repos(slug), queryFn: () => api.get<Repo[]>(`/projects/${slug}/repos`), enabled: !!slug });
}

export function useRepo(slug: string, key: string) {
  return useQuery({ queryKey: ghKeys.repo(slug, key), queryFn: () => api.get<Repo>(repoPath(slug, key)), enabled: !!slug && !!key, retry: false });
}

export function useConnectRepo(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: RepoInput) => api.post<SyncResult>(`/projects/${slug}/repos`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ghKeys.all(slug) }),
  });
}

export function useUpdateRepo(slug: string, key: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: RepoPatch) => api.patch<Repo>(repoPath(slug, key), body),
    onSuccess: (data) => {
      qc.setQueryData(ghKeys.repo(slug, key), data);
      qc.invalidateQueries({ queryKey: ghKeys.repos(slug) });
    },
  });
}

export function useDisconnectRepo(slug: string, key: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.del(repoPath(slug, key)),
    onSuccess: () => {
      qc.removeQueries({ queryKey: ghKeys.repo(slug, key) });
      qc.invalidateQueries({ queryKey: ghKeys.all(slug) });
    },
  });
}

export function useSyncRepo(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (key: string) => api.post<SyncResult>(`${repoPath(slug, key)}/sync`),
    onSuccess: (data) => {
      qc.setQueryData(ghKeys.repo(slug, data.repo.key), data.repo);
      qc.invalidateQueries({ queryKey: ghKeys.all(slug) });
    },
  });
}

// ---------------------------------------------------------------- items and commits

export function useGhItems(slug: string, key: string, params: { kind: GhItemKind; state: string; q?: string; label?: string; limit?: number }) {
  const p: QueryParams = { ...params, limit: params.limit ?? 100 };
  return useQuery({
    queryKey: ghKeys.items(slug, key, p),
    queryFn: () => api.get<{ items: GhItem[]; total: number }>(`${repoPath(slug, key)}/items`, p),
    enabled: !!slug && !!key,
    placeholderData: (prev) => prev,
  });
}

export function useGhItem(slug: string, key: string, number: number | null) {
  return useQuery({
    queryKey: ghKeys.item(slug, key, number ?? 0),
    queryFn: () => api.get<GhItem>(`${repoPath(slug, key)}/items/${number}`),
    enabled: !!slug && !!key && !!number,
    retry: false,
  });
}

export function useGhItemByKey(slug: string, key: string) {
  return useQuery({
    queryKey: ghKeys.byKey(slug, key),
    queryFn: () => api.get<GhItem>(`/projects/${slug}/github/item`, { key }),
    enabled: !!slug && !!key,
    retry: false,
    staleTime: 60_000,
  });
}

export function useImportGhItem(slug: string, key: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ number, as }: { number: number; as: "issue" | "task" }) => api.post<ImportResult>(`${repoPath(slug, key)}/items/${number}/import`, { as }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ghKeys.all(slug) });
      // new Cairn issue/task + links: refresh the project's lists
      qc.invalidateQueries({ queryKey: ["project", slug] });
    },
  });
}

export function useGhCommits(slug: string, key: string, enabled = true) {
  return useQuery({
    queryKey: ghKeys.commits(slug, key),
    queryFn: () => api.get<GhCommit[]>(`${repoPath(slug, key)}/commits`, { limit: 100 }),
    enabled: !!slug && !!key && enabled,
  });
}

// ---------------------------------------------------------------- Cairn entities <-> GitHub

export function useTracked(slug: string, type: string, id: string) {
  return useQuery({
    queryKey: ghKeys.tracked(slug, type, id),
    queryFn: () => api.get<Tracked>(`/projects/${slug}/github/tracked`, { type, id }),
    enabled: !!slug && !!type && !!id,
    retry: false,
    staleTime: 30_000,
  });
}

export function useIssueDraft(slug: string, type: string, id: string, enabled: boolean) {
  return useQuery({
    queryKey: ghKeys.draft(slug, type, id),
    queryFn: () => api.get<{ title: string; body: string; back_link: string }>(`/projects/${slug}/github/draft`, { type, id }),
    enabled: enabled && !!slug && !!type && !!id,
    retry: false,
    staleTime: 0,
  });
}

export function useCreateGitHubIssue(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: CreateIssueInput) => api.post<{ item: GhItem; linked: LinkedEntity | null }>(`/projects/${slug}/github/issues`, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ghKeys.all(slug) });
      qc.invalidateQueries({ queryKey: ["project", slug, "links"] });
    },
  });
}

/** "owner/name#12" -> parts, or null. */
export function parseItemKey(key: string): { repo: string; owner: string; name: string; number: number } | null {
  const m = /^([A-Za-z0-9][\w.-]*)\/([A-Za-z0-9][\w.-]*)#(\d+)$/.exec(key.trim());
  return m ? { repo: `${m[1]}/${m[2]}`, owner: m[1], name: m[2], number: Number(m[3]) } : null;
}
