/**
 * API calls of the document view (module N): comments v2 (anchors with heading_path,
 * suggested edits, guest comments in share links) and the doc context.
 *
 * Inside a project:  /api/projects/{slug}/comments..., /comments/context
 * Inside a share link (module L, api/share_public.py): GET /api/share/{token}/comments gives a
 * list of {id, parent_id, anchor, body, author: {name, kind}, created_at, resolved}; POST adds a
 * visitor comment {target_type, target_id, body, guest_name, anchor?, parent_id?}. Share calls
 * never send the login cookie and add the X-Share-Key header of password links.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "@/api/client";
import { getShareKey } from "@/api/sharing";
import type { Page } from "@/api/core";
import { docKeys, type Comment } from "@/api/docs";
import type { Anchor } from "./anchors";

export type DocComment = Omit<Comment, "anchor"> & {
  anchor: Anchor | null;
  guest_name?: string | null;
  share_id?: string | null;
  external?: boolean;
  suggestion?: string | null;
  suggestion_status?: "open" | "accepted" | "rejected" | null;
  /** P9: this reply is the answer to the question of its thread */
  is_answer?: boolean;
};

export type DocContext = {
  target_type: string;
  target_id: string;
  title: string;
  url: string;
  field: string | null;
  sha256: string | null;
  path: string | null;
  role: string | null;
  can_comment: boolean;
  can_edit: boolean;
  can_accept: boolean;
};


/** (target_type, target_id) of a DocumentView target: an entity or a project-folder file. */
export function targetRef(target: { type: string; id: string } | { path: string }): { type: string; id: string } {
  return "path" in target ? { type: "file", id: target.path } : target;
}

const shareKey = (token: string, type: string, id: string) => ["share", token, "docview-comments", type, id] as const;

/** GET/POST on /api/share/{token}{path}: no cookies, the unlock key of password links. */
export async function shareRequest<T>(token: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  const key = getShareKey(token);
  if (key) headers["X-Share-Key"] = key;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await fetch(`/api/share/${encodeURIComponent(token)}${path}`, {
      method: body === undefined ? "GET" : "POST",
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "omit",
    });
  } catch {
    throw new ApiError(0, "Cannot reach the server. Check your connection.");
  }
  const text = await res.text();
  let data: unknown;
  try {
    data = text ? JSON.parse(text) : undefined;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const detail = data && typeof data === "object" && "detail" in data && typeof (data as { detail: unknown }).detail === "string" ? (data as { detail: string }).detail : res.statusText;
    throw new ApiError(res.status, detail || `Error ${res.status}`, data);
  }
  return data as T;
}

/** Image URL inside a share link (password links pass the key as ?k=). */
export function shareAttachmentUrl(token: string, id: string): string {
  const key = getShareKey(token);
  return `/api/share/${encodeURIComponent(token)}/attachments/${id}${key ? `?k=${encodeURIComponent(key)}` : ""}`;
}

type ShareCommentOut = {
  id: string;
  parent_id: string | null;
  anchor: Anchor | null;
  body: string;
  author: { name: string; kind: "person" | "agent" | "external" };
  created_at: string;
  resolved: boolean;
};

function fromShare(c: ShareCommentOut, type: string, id: string): DocComment {
  const external = c.author.kind === "external";
  return {
    id: c.id,
    project_id: "",
    created_at: c.created_at,
    updated_at: c.created_at,
    created_by: { user: external ? null : { id: "", name: c.author.name }, agent: null },
    target_type: type,
    target_id: id,
    parent_id: c.parent_id,
    anchor: c.anchor,
    body: c.body,
    resolved: c.resolved,
    resolved_at: null,
    edited_at: null,
    reply_count: 0,
    guest_name: external ? c.author.name : null,
    external,
    suggestion: null,
    suggestion_status: null,
  };
}

export function commentsKey(slug: string, type: string, id: string, shareToken?: string) {
  return shareToken ? shareKey(shareToken, type, id) : docKeys.comments(slug, type, id);
}

export function useDocComments(slug: string, type: string, id: string, opts: { shareToken?: string; enabled?: boolean } = {}) {
  const { shareToken, enabled = true } = opts;
  return useQuery({
    queryKey: commentsKey(slug, type, id, shareToken),
    queryFn: async (): Promise<Page<DocComment>> => {
      if (!shareToken) return api.get<Page<DocComment>>(`/projects/${slug}/comments`, { target_type: type, target_id: id, limit: 1000 });
      const qs = new URLSearchParams({ target_type: type, target_id: id });
      const rows = await shareRequest<ShareCommentOut[]>(shareToken, `/comments?${qs}`);
      const items = (Array.isArray(rows) ? rows : []).map((c) => fromShare(c, type, id));
      return { items, total: items.filter((c) => !c.parent_id).length };
    },
    enabled: enabled && !!type && !!id && (!!shareToken || !!slug),
    refetchInterval: 30_000,
  });
}

export function useDocContext(slug: string, type: string, id: string, opts: { field?: string | null; enabled?: boolean } = {}) {
  return useQuery({
    queryKey: ["project", slug, "docview-context", type, id, opts.field ?? ""],
    queryFn: () => api.get<DocContext>(`/projects/${slug}/comments/context`, { target_type: type, target_id: id, field: opts.field ?? undefined }),
    enabled: (opts.enabled ?? true) && !!slug && !!type && !!id,
    staleTime: 10_000,
  });
}

export type NewDocComment = { body: string; anchor?: Anchor | null; parent_id?: string | null; suggestion?: string | null; guest_name?: string };

export function useInvalidateComments(slug: string, type: string, id: string, shareToken?: string) {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: commentsKey(slug, type, id, shareToken) });
    if (!shareToken && type === "doc") qc.invalidateQueries({ queryKey: docKeys.docs(slug) });
  };
}

export function useAddDocComment(slug: string, type: string, id: string, shareToken?: string) {
  const qc = useQueryClient();
  const done = useInvalidateComments(slug, type, id, shareToken);
  return useMutation({
    mutationFn: async (body: NewDocComment): Promise<DocComment> => {
      if (!shareToken) return api.post<DocComment>(`/projects/${slug}/comments`, { target_type: type, target_id: id, ...body });
      const { suggestion: _s, ...rest } = body; // visitors cannot suggest edits
      const c = await shareRequest<ShareCommentOut>(shareToken, "/comments", { target_type: type, target_id: id, ...rest });
      return fromShare(c, type, id);
    },
    onSuccess: () => {
      done();
      if (shareToken) qc.invalidateQueries({ queryKey: ["share", shareToken] });
    },
  });
}

export function useCommentAction(slug: string, type: string, id: string) {
  const done = useInvalidateComments(slug, type, id);
  return useMutation({
    mutationFn: ({ commentId, action, body }: { commentId: string; action: "resolve" | "reopen" | "reject" | "accept"; body?: Record<string, unknown> }) =>
      api.post<DocComment>(`/projects/${slug}/comments/${commentId}/${action}`, body ?? {}),
    onSuccess: done,
  });
}

/** P9: mark a reply as the answer (resolves the thread), optionally recording a decision. */
export type AnswerResult = { comment: DocComment; root: DocComment; decision: { id: string; number: number; title: string; status: string; url: string } | null };

export function useAnswerComment(slug: string, type: string, id: string) {
  const qc = useQueryClient();
  const done = useInvalidateComments(slug, type, id);
  return useMutation({
    mutationFn: ({ commentId, answer, recordDecision }: { commentId: string; answer: boolean; recordDecision?: boolean }) =>
      answer
        ? api.post<AnswerResult>(`/projects/${slug}/comments/${commentId}/answer`, { record_decision: !!recordDecision })
        : api.del(`/projects/${slug}/comments/${commentId}/answer`).then(() => null),
    onSuccess: (r) => {
      done();
      if (r?.decision) qc.invalidateQueries({ queryKey: ["project", slug, "decisions"] });
    },
  });
}

export function useEditDocComment(slug: string, type: string, id: string) {
  const done = useInvalidateComments(slug, type, id);
  return useMutation({
    mutationFn: ({ commentId, body }: { commentId: string; body: string }) => api.patch<DocComment>(`/projects/${slug}/comments/${commentId}`, { body }),
    onSuccess: done,
  });
}

export function useDeleteDocComment(slug: string, type: string, id: string) {
  const done = useInvalidateComments(slug, type, id);
  return useMutation({
    mutationFn: (commentId: string) => api.del(`/projects/${slug}/comments/${commentId}`),
    onSuccess: done,
  });
}

/** Accept a suggestion on the server (entities). Refetches the project's queries: the text changed. */
export function useAcceptSuggestion(slug: string, type: string, id: string) {
  const qc = useQueryClient();
  const done = useInvalidateComments(slug, type, id);
  return useMutation({
    mutationFn: ({ commentId, base_sha256, applied }: { commentId: string; base_sha256?: string | null; applied?: boolean }) =>
      api.post<DocComment>(`/projects/${slug}/comments/${commentId}/accept`, { base_sha256: base_sha256 ?? null, applied: !!applied }),
    onSuccess: () => {
      done();
      qc.invalidateQueries({ queryKey: ["project", slug] });
    },
  });
}
