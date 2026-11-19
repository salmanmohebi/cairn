/**
 * API calls of module S (SPEC-V2): project folder files (tree, raw, history, diff, restore)
 * and the vault (status, remote, push, rebuild, export .zip).
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, apiUrl } from "./client";
import type { EntityInfo } from "./core";

// ---------------------------------------------------------------- types

export type TreeItem = {
  path: string;
  name: string;
  kind: "dir" | "file";
  size: number | null;
  entity: (Partial<EntityInfo> & { type: string; id: string; title: string; url: string | null }) | null;
  problem: string | null;
  free: boolean;
};
export type FileTree = { items: TreeItem[]; folder: string | null; exists: boolean };

export type RawFile = { path: string; content: string; sha256: string; size: number; entity: TreeItem["entity"]; editable: boolean; problem: string | null; free: boolean };

export type SaveResult = { path: string; sha256: string; created: boolean; entity: TreeItem["entity"]; warnings: string[] };

export type FileCommit = { sha: string; author: string; date: string; message: string };
export type FileHistory = { path: string; git: boolean; items: FileCommit[] };
export type FileAt = { path: string; sha: string; content: string };

export type DiffRow = { kind: "same" | "add" | "del" | "change"; left_no: number | null; left: string | null; right_no: number | null; right: string | null };
export type FileDiff = { path: string; from_sha: string | null; to_sha: string | null; unified: string; rows: DiffRow[]; added: number; removed: number };

export type VaultProblem = { path: string; error: string; seen_at: string | null };
export type VaultStatus = {
  exists: boolean;
  folder: string | null;
  files: number;
  git: { available: boolean; enabled: boolean; repo: boolean; branch: string | null; dirty: string[]; commits: number };
  last_commit: { sha: string; author: string; date: string; message: string } | null;
  remote: string | null;
  problems: VaultProblem[];
  events: { ok?: boolean; count?: number; broken_at?: number | null };
  can_manage: boolean;
  /** this person may press "Pull now" (owners and editors, when a remote is set) */
  can_pull?: boolean;
  /** the server pulls pushed changes from the remote every N minutes (null = no background pull) */
  pull_every_minutes?: number | null;
};
export type RebuildReport = { project: string; entities: number; files: number; problems: { path: string; error: string }[]; events: Record<string, unknown> };
/** path is null when the item has no file (yet) */
export type FileOfEntity = { path: string | null; problem: string | null; extra: Record<string, unknown> };

// ---------------------------------------------------------------- keys

const base = (slug: string) => `/projects/${slug}/files`;
export const fileKeys = {
  all: (slug: string) => ["files", slug] as const,
  tree: (slug: string) => ["files", slug, "tree"] as const,
  raw: (slug: string, path: string) => ["files", slug, "raw", path] as const,
  history: (slug: string, path: string) => ["files", slug, "history", path] as const,
  at: (slug: string, path: string, sha: string) => ["files", slug, "at", path, sha] as const,
  diff: (slug: string, path: string, from: string, to: string) => ["files", slug, "diff", path, from, to] as const,
  entity: (slug: string, type: string, id: string) => ["files", slug, "entity", type, id] as const,
  status: (slug: string) => ["vault", slug, "status"] as const,
};

// ---------------------------------------------------------------- hooks

export function useFileTree(slug: string) {
  return useQuery({ queryKey: fileKeys.tree(slug), queryFn: () => api.get<FileTree>(`${base(slug)}/tree`) });
}

export function useRawFile(slug: string, path: string | null) {
  return useQuery({ queryKey: fileKeys.raw(slug, path ?? ""), queryFn: () => api.get<RawFile>(`${base(slug)}/raw`, { path }), enabled: !!path, retry: false });
}

export function useSaveFile(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { path: string; content: string; base_sha: string | null }) => api.put<SaveResult>(`${base(slug)}/raw`, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: fileKeys.all(slug) });
      qc.invalidateQueries({ queryKey: ["vault", slug] });
    },
  });
}

export function useFileHistory(slug: string, path: string | null) {
  return useQuery({ queryKey: fileKeys.history(slug, path ?? ""), queryFn: () => api.get<FileHistory>(`${base(slug)}/history`, { path }), enabled: !!path });
}

export function useFileAt(slug: string, path: string, sha: string | null) {
  return useQuery({ queryKey: fileKeys.at(slug, path, sha ?? ""), queryFn: () => api.get<FileAt>(`${base(slug)}/at`, { path, sha }), enabled: !!sha });
}

/** Diff from `from` to `to` (a commit sha, or "current" for the file as it is now). */
export function useFileDiff(slug: string, path: string, from: string | null, to: string) {
  return useQuery({ queryKey: fileKeys.diff(slug, path, from ?? "", to), queryFn: () => api.get<FileDiff>(`${base(slug)}/diff`, { path, from, to }), enabled: !!from });
}

export function useRestoreFile(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { path: string; sha: string }) => api.post<SaveResult>(`${base(slug)}/restore`, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: fileKeys.all(slug) });
      qc.invalidateQueries({ queryKey: ["vault", slug] });
    },
  });
}

/** The file of an item ("Open file" on entity pages). */
export function useFileOfEntity(slug: string, type: string, id: string | undefined) {
  return useQuery({ queryKey: fileKeys.entity(slug, type, id ?? ""), queryFn: () => api.get<FileOfEntity>(`${base(slug)}/entity`, { type, id, soft: true }), enabled: !!id, retry: false });
}

export function useVaultStatus(slug: string) {
  return useQuery({ queryKey: fileKeys.status(slug), queryFn: () => api.get<VaultStatus>(`/projects/${slug}/vault/status`) });
}

export function useSetRemote(slug: string) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (remote: string | null) => api.put<VaultStatus>(`/projects/${slug}/vault/remote`, { remote }), onSuccess: (data) => qc.setQueryData(fileKeys.status(slug), data) });
}

export function usePushVault(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    // confirm_public: the person saw that the GitHub repo is public and still wants to push
    mutationFn: (opts?: { confirm_public?: boolean }) =>
      api.post<{ ok: boolean; branch: string | null; message: string }>(`/projects/${slug}/vault/push`, opts?.confirm_public ? { confirm_public: true } : undefined),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["vault", slug] }),
  });
}

/** Pull from the git remote and merge (front matter per key; body conflicts go to .cairn/conflicts/). */
export function usePullVault(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<{ status: string; changed: number; conflicts: string[]; message: string }>(`/projects/${slug}/vault/pull`),
    onSuccess: () => qc.invalidateQueries(),
  });
}

/** Write an older project folder again in the current file format (one git commit). */
export function useMigrateFormat(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<{ changed: boolean; written: number; renamed: number; removed: number; commit: string | null; was: string; message: string }>(`/projects/${slug}/vault/migrate-format`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["vault", slug] }),
  });
}

export function useRebuildVault(slug: string) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: () => api.post<RebuildReport>(`/projects/${slug}/vault/rebuild`), onSuccess: () => qc.invalidateQueries() });
}

/** URL of the .zip download (a plain link: the browser sends the session cookie). */
export function exportZipUrl(slug: string): string {
  return apiUrl(`/projects/${slug}/export.zip`);
}

/** Front-end URL of a file in the Files page. */
export function fileUrl(slug: string, path: string, tab?: "history"): string {
  const enc = path.split("/").map(encodeURIComponent).join("/");
  return `/p/${slug}/files/${enc}${tab ? `?tab=${tab}` : ""}`;
}
