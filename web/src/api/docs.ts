/**
 * Module C (docs): typed API calls and React Query hooks for docs, versions, meetings and comments.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "./client";
import type { ActorRef, EntityBase, EntityInfo, Page } from "./core";

// ---------------------------------------------------------------- types

export const DOC_KINDS = ["note", "report", "paper", "rebuttal", "readme", "other"] as const;
export type DocKind = (typeof DOC_KINDS)[number];

export type DocListItem = EntityBase & {
  title: string;
  slug: string;
  kind: DocKind;
  version: number;
  excerpt: string;
  words: number;
  open_comments: number;
  last_edited_by: ActorRef | null;
};
export type Doc = DocListItem & { body: string; url: string };

export type DocVersion = {
  id: string;
  doc_id: string;
  version: number;
  title: string;
  kind: DocKind;
  message: string;
  created_at: string;
  author: ActorRef;
  words: number;
};
export type DocVersionDetail = DocVersion & { body: string };

/** Body of the 409 answer when someone else saved first. */
export type DocConflict = { detail: string; current: Doc; base: DocVersionDetail | null };

export type Backlink = EntityInfo & { link_id: string; auto: boolean };
export type WikiTarget = { raw: string; type: string; key: string; label: string | null; resolved: EntityInfo | null };
export type Backlinks = { backlinks: Backlink[]; outgoing: WikiTarget[] };

export type ExtractedItem = {
  type: "task" | "decision";
  id: string;
  number: number;
  title: string;
  status: string;
  url: string;
  owner_guess: string | null;
  assignee: { id: string; name: string } | null;
};

export type MeetingListItem = EntityBase & {
  date: string;
  title: string;
  attendees: string[];
  task_count: number;
  decision_count: number;
  has_raw: boolean;
};
export type Meeting = MeetingListItem & {
  notes: string;
  raw: string;
  url: string;
  tasks: ExtractedItem[];
  decisions: ExtractedItem[];
};

export type ParsedItem = {
  type: "task" | "decision";
  title: string;
  line: string;
  owner_guess: string | null;
  assignee: { id: string; name: string } | null;
  due_date: string | null;
  done: boolean;
  exists: boolean;
};
export type ParsedMinutes = { date: string | null; title: string; attendees: string[]; notes: string; items: ParsedItem[] };
export type ExtractResult = { dry_run: boolean; items: ParsedItem[]; created: ExtractedItem[]; skipped: number };

export type Anchor = { quote: string; prefix: string; suffix: string };
export type Comment = EntityBase & {
  target_type: string;
  target_id: string;
  parent_id: string | null;
  anchor: Anchor | null;
  body: string;
  resolved: boolean;
  resolved_at: string | null;
  edited_at: string | null;
  reply_count: number;
};

// ---------------------------------------------------------------- keys

export const docKeys = {
  docs: (slug: string) => ["project", slug, "docs"] as const,
  docList: (slug: string, params: Record<string, unknown>) => ["project", slug, "docs", "list", params] as const,
  doc: (slug: string, key: string) => ["project", slug, "docs", "one", key] as const,
  versions: (slug: string, key: string) => ["project", slug, "docs", "versions", key] as const,
  version: (slug: string, key: string, n: number) => ["project", slug, "docs", "version", key, n] as const,
  backlinks: (slug: string, key: string) => ["project", slug, "docs", "backlinks", key] as const,
  meetings: (slug: string) => ["project", slug, "meetings"] as const,
  meetingList: (slug: string, q: string) => ["project", slug, "meetings", "list", q] as const,
  meeting: (slug: string, id: string) => ["project", slug, "meetings", "one", id] as const,
  comments: (slug: string, type: string, id: string) => ["project", slug, "comments", type, id] as const,
};

// ---------------------------------------------------------------- docs

export function useDocs(slug: string, params: { q?: string; kind?: string; sort?: string; limit?: number } = {}) {
  return useQuery({
    queryKey: docKeys.docList(slug, params),
    queryFn: () => api.get<Page<DocListItem>>(`/projects/${slug}/docs`, { limit: 200, ...params }),
    enabled: !!slug,
  });
}

export function useDoc(slug: string, key: string | undefined) {
  return useQuery({
    queryKey: docKeys.doc(slug, key ?? ""),
    queryFn: () => api.get<Doc>(`/projects/${slug}/docs/${encodeURIComponent(key ?? "")}`),
    enabled: !!slug && !!key,
    retry: (n, err) => !(err instanceof ApiError && err.status === 404) && n < 2,
  });
}

export function useCreateDoc(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { title: string; kind?: DocKind; body?: string }) => api.post<Doc>(`/projects/${slug}/docs`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: docKeys.docs(slug) }),
  });
}

export type SaveDocInput = { base_version: number; body?: string; title?: string; kind?: DocKind; message?: string };

/** PUT a new version. On 409 the error is an ApiError whose `body` is a DocConflict. */
export function useSaveDoc(slug: string, docId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: SaveDocInput) => api.put<Doc>(`/projects/${slug}/docs/${docId}`, body),
    onSuccess: (doc) => {
      qc.setQueryData(docKeys.doc(slug, doc.id), doc);
      qc.invalidateQueries({ queryKey: docKeys.docs(slug) });
      qc.invalidateQueries({ queryKey: ["project", slug, "links"] });
    },
  });
}

export function conflictOf(err: unknown): DocConflict | null {
  if (err instanceof ApiError && err.status === 409 && err.body && typeof err.body === "object" && "current" in err.body) {
    return err.body as DocConflict;
  }
  return null;
}

export function useDeleteDoc(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (docId: string) => api.del(`/projects/${slug}/docs/${docId}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: docKeys.docs(slug) }),
  });
}

export function useDocVersions(slug: string, docId: string | undefined) {
  return useQuery({
    queryKey: docKeys.versions(slug, docId ?? ""),
    queryFn: () => api.get<Page<DocVersion>>(`/projects/${slug}/docs/${docId}/versions`, { limit: 500 }),
    enabled: !!slug && !!docId,
  });
}

export function useDocVersion(slug: string, docId: string | undefined, version: number | null) {
  return useQuery({
    queryKey: docKeys.version(slug, docId ?? "", version ?? 0),
    queryFn: () => api.get<DocVersionDetail>(`/projects/${slug}/docs/${docId}/versions/${version}`),
    enabled: !!slug && !!docId && !!version,
    staleTime: Infinity,
  });
}

export function useBacklinks(slug: string, docId: string | undefined) {
  return useQuery({
    queryKey: docKeys.backlinks(slug, docId ?? ""),
    queryFn: () => api.get<Backlinks>(`/projects/${slug}/docs/${docId}/backlinks`),
    enabled: !!slug && !!docId,
  });
}

// ---------------------------------------------------------------- meetings

export function useMeetings(slug: string, q = "") {
  return useQuery({
    queryKey: docKeys.meetingList(slug, q),
    queryFn: () => api.get<Page<MeetingListItem>>(`/projects/${slug}/meetings`, { q, limit: 200 }),
    enabled: !!slug,
  });
}

export function useMeeting(slug: string, id: string | undefined) {
  return useQuery({
    queryKey: docKeys.meeting(slug, id ?? ""),
    queryFn: () => api.get<Meeting>(`/projects/${slug}/meetings/${id}`),
    enabled: !!slug && !!id,
    retry: (n, err) => !(err instanceof ApiError && err.status === 404) && n < 2,
  });
}

export type MeetingInput = {
  date?: string | null;
  title?: string;
  attendees?: string[];
  notes?: string;
  raw?: string;
  from_template?: boolean;
};

export function useCreateMeeting(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: MeetingInput) => api.post<Meeting>(`/projects/${slug}/meetings`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: docKeys.meetings(slug) }),
  });
}

export function useUpdateMeeting(slug: string, id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: Omit<MeetingInput, "from_template">) => api.patch<Meeting>(`/projects/${slug}/meetings/${id}`, body),
    onSuccess: (m) => {
      qc.setQueryData(docKeys.meeting(slug, id), m);
      qc.invalidateQueries({ queryKey: docKeys.meetings(slug) });
    },
  });
}

export function useDeleteMeeting(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.del(`/projects/${slug}/meetings/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: docKeys.meetings(slug) }),
  });
}

export function parseMinutes(slug: string, raw: string) {
  return api.post<ParsedMinutes>(`/projects/${slug}/meetings/parse`, { raw });
}

export function useExtractMeeting(slug: string, id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (dryRun: boolean) => api.post<ExtractResult>(`/projects/${slug}/meetings/${id}/extract`, {}, { dry_run: dryRun }),
    onSuccess: (res) => {
      if (res.dry_run) return;
      qc.invalidateQueries({ queryKey: docKeys.meetings(slug) });
      qc.invalidateQueries({ queryKey: ["project", slug, "tasks"] });
      qc.invalidateQueries({ queryKey: ["project", slug, "decisions"] });
    },
  });
}

// ---------------------------------------------------------------- comments

export function useComments(slug: string, targetType: string, targetId: string) {
  return useQuery({
    queryKey: docKeys.comments(slug, targetType, targetId),
    queryFn: () => api.get<Page<Comment>>(`/projects/${slug}/comments`, { target_type: targetType, target_id: targetId, limit: 1000 }),
    enabled: !!slug && !!targetType && !!targetId,
  });
}

function useCommentsInvalidate(slug: string, targetType: string, targetId: string) {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: docKeys.comments(slug, targetType, targetId) });
    if (targetType === "doc") qc.invalidateQueries({ queryKey: docKeys.docs(slug) });
  };
}

export function useAddComment(slug: string, targetType: string, targetId: string) {
  const done = useCommentsInvalidate(slug, targetType, targetId);
  return useMutation({
    mutationFn: (body: { body: string; parent_id?: string | null; anchor?: Anchor | null }) =>
      api.post<Comment>(`/projects/${slug}/comments`, { target_type: targetType, target_id: targetId, ...body }),
    onSuccess: done,
  });
}

export function useEditComment(slug: string, targetType: string, targetId: string) {
  const done = useCommentsInvalidate(slug, targetType, targetId);
  return useMutation({
    mutationFn: ({ id, body }: { id: string; body: string }) => api.patch<Comment>(`/projects/${slug}/comments/${id}`, { body }),
    onSuccess: done,
  });
}

export function useResolveComment(slug: string, targetType: string, targetId: string) {
  const done = useCommentsInvalidate(slug, targetType, targetId);
  return useMutation({
    mutationFn: ({ id, resolved }: { id: string; resolved: boolean }) =>
      api.post<Comment>(`/projects/${slug}/comments/${id}/${resolved ? "resolve" : "reopen"}`),
    onSuccess: done,
  });
}

export function useDeleteComment(slug: string, targetType: string, targetId: string) {
  const done = useCommentsInvalidate(slug, targetType, targetId);
  return useMutation({
    mutationFn: (id: string) => api.del(`/projects/${slug}/comments/${id}`),
    onSuccess: done,
  });
}
