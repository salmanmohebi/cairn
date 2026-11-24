/**
 * Core API types and React Query hooks (core owns this file).
 * Module files (api/<module>.ts) import shared types from here.
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "react-router";
import { api, ApiError, type QueryParams } from "./client";

// ---------------------------------------------------------------- shared types

export type Page<T> = { items: T[]; total: number };

export type UserRef = { id: string; name: string };
export type AgentRef = { id: string; name: string; kind: string };
/** Who did something: a user, or an agent acting for a user. */
export type ActorRef = { user: UserRef | null; agent: AgentRef | null };

/** Fields every project-scoped entity response has. */
export type EntityBase = {
  id: string;
  project_id: string;
  created_at: string;
  updated_at: string;
  created_by: ActorRef;
};

export const STAGES = ["data", "design", "code", "train", "eval", "write", "submit", "review", "release", "other"] as const;
export type Stage = (typeof STAGES)[number];

export const ENTITY_TYPES = [
  "project", "location", "dataset", "pointer", "issue", "annotation", "step", "run", "finding",
  "decision", "task", "meeting", "doc", "comment", "paper", "suggestion", "idea", "board", "note",
  "thread", "post", "attachment",
  // v2: story (M), GitHub (K), submissions (O), project-folder files (S/N)
  "chapter", "repo", "github_issue", "submission", "review_point", "file",
] as const;
export type EntityType = (typeof ENTITY_TYPES)[number];

/** Display names (finding is shown as "Result"). */
export const ENTITY_LABELS: Record<EntityType, string> = {
  project: "Project", location: "Location", dataset: "Dataset", pointer: "Pointer", issue: "Issue",
  annotation: "Annotation", step: "Step", run: "Run", finding: "Result", decision: "Decision",
  task: "Task", meeting: "Meeting", doc: "Doc", comment: "Comment", paper: "Paper",
  suggestion: "Suggestion", idea: "Idea", board: "Board", note: "Note", thread: "Question",
  post: "Post", attachment: "Attachment",
  chapter: "Chapter", repo: "Repo", github_issue: "GitHub issue", submission: "Submission",
  review_point: "Review point", file: "File",
};

export const RELS = ["derived_from", "produced_by", "affects", "fixes", "mentions", "evidence", "relates", "part_of", "tracks"] as const;
export type Rel = (typeof RELS)[number];

export type User = { id: string; email: string; name: string; is_admin: boolean; created_at: string; disabled_at?: string | null };
export type Me = { user: User | null; agent: AgentRef | null; scopes: string[] };

/** Role ladder (v2): guest < viewer < commenter < editor < owner. A guest sees only its scopes. */
export type Role = "owner" | "editor" | "commenter" | "viewer" | "guest";
export type Project = {
  id: string;
  slug: string;
  name: string;
  description: string;
  visibility: "private" | "public";
  start_here: string;
  created_at: string;
  updated_at: string;
  my_role: Role | null;
  can_write: boolean;
  /** v2: may comment and react (set by the v2 API; any member with a write-capable session today) */
  can_comment?: boolean;
  /** commenter or higher, write session, project not archived: may vote on ideas and add brainstorm notes */
  can_contribute?: boolean;
  member_count: number;
  /** set when the project is archived (read-only) */
  archived_at?: string | null;
  /** final round: "Rules for agents" (Markdown) */
  agent_rules?: string;
  /** final round: when the first-steps checklist on Home was hidden */
  checklist_dismissed_at?: string | null;
};
export type Member = { user: UserRef; email: string; role: Role; created_at: string };

export type CairnEvent = {
  id: string;
  project_id: string;
  seq: number;
  ts: string;
  actor: ActorRef;
  kind: string;
  entity_type: string;
  entity_id: string;
  stage: string | null;
  summary: string;
  payload: Record<string, unknown>;
  hash: string;
  prev_hash: string;
};

export type EntityInfo = {
  type: EntityType;
  id: string;
  title: string;
  url: string;
  status: string | null;
  number: number | null;
  stage: string | null;
  /** false when a soft lookup did not resolve (title = the key, url = "") */
  found?: boolean;
};

/** An issue that may affect an entity. depth 0 = it affects the entity itself; otherwise
 * `via` is the upstream thing (input data, run, evidence) that the issue affects.
 * `fixed_at` is set in `fixed_issues`: the issue was fixed then, after this entity was made. */
export type IssueHit = { issue: EntityInfo; via: EntityInfo; depth: number; fixed_at?: string | null };

export type LinkItem = {
  id: string;
  rel: Rel;
  note: string;
  src: EntityInfo;
  dst: EntityInfo;
  created_at: string;
  created_by: ActorRef;
};
export type LinksOf = { outgoing: LinkItem[]; incoming: LinkItem[] };

export type ImpactItem = {
  type: EntityType;
  id: string;
  title: string;
  depth: number;
  via: string;
  url: string;
  path: { type: string; id: string }[];
};

export type SearchHit = { type: EntityType; id: string; title: string; snippet: string; url: string; project_slug: string | null; score: number };

export type GraphNode = { id: string; type: EntityType; entity_id: string; title: string; url: string; status: string | null; stage: string | null };
export type GraphEdge = { id: string; source: string; target: string; rel: Rel };
export type Graph = { nodes: GraphNode[]; edges: GraphEdge[] };

export type FollowState = { following: boolean; followers: number };
export type Attachment = EntityBase & {
  target_type: string;
  target_id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  sha256: string;
  caption: string;
  url: string;
};
export type Notification = {
  id: string;
  project_id: string;
  project_slug: string;
  reason: "mention" | "follow" | "assigned" | "reply" | "review_requested" | "run";
  read_at: string | null;
  created_at: string;
  event: CairnEvent;
  url: string;
  title: string;
};

// ---------------------------------------------------------------- query keys

export const qk = {
  me: ["me"] as const,
  projects: (scope: string, q?: string) => ["projects", scope, q ?? ""] as const,
  project: (slug: string) => ["project", slug] as const,
  members: (slug: string) => ["project", slug, "members"] as const,
  events: (slug: string, params?: QueryParams) => ["project", slug, "events", params ?? {}] as const,
  entity: (slug: string, type: string, id: string) => ["project", slug, "entity", type, id] as const,
  links: (slug: string, type: string, id: string) => ["project", slug, "links", type, id] as const,
  follow: (slug: string, type?: string, id?: string) => ["project", slug, "follow", type ?? "", id ?? ""] as const,
  attachments: (slug: string, type: string, id: string) => ["project", slug, "attachments", type, id] as const,
  notifications: ["notifications"] as const,
};

// ---------------------------------------------------------------- hooks

/** The current user (null when anonymous). */
export function useMe() {
  return useQuery({ queryKey: qk.me, queryFn: () => api.get<Me>("/me"), staleTime: 60_000 });
}

/** The `:slug` route param of the current project page. */
export function useProjectSlug(): string {
  const { slug } = useParams();
  return slug ?? "";
}

export function useProject(slug: string | undefined) {
  return useQuery({
    queryKey: qk.project(slug ?? ""),
    queryFn: () => api.get<Project>(`/projects/${slug}`),
    enabled: !!slug,
    staleTime: 30_000,
  });
}

/** Am I a guest of this project (my_role "guest")? Guests do not get file paths, file history or new threads. */
export function useIsGuest(slug: string | undefined): boolean {
  const { data } = useProject(slug);
  return data?.my_role === "guest";
}

/** Can the current actor write in this project? (editor/owner and a write-capable session) */
export function useCanWrite(slug: string | undefined): boolean {
  const { data } = useProject(slug);
  return !!data?.can_write;
}

/** Can the current actor take part (vote on ideas, add and vote on brainstorm notes)?
 * True for editors and owners (can_write), and for commenters with a write-capable session in a
 * project that is not archived. The API uses the "commenter" role for these routes (SPEC-V2 L). */
export function useCanContribute(slug: string | undefined): boolean {
  const { data } = useProject(slug);
  if (!data) return false;
  if (typeof data.can_contribute === "boolean") return data.can_contribute; // from the API
  if (data.can_write) return true;
  return data.my_role === "commenter" && !!data.can_comment && !data.archived_at;
}

export function useProjects(scope: "mine" | "public" | "all" | "default" = "default", q?: string) {
  return useQuery({
    queryKey: qk.projects(scope, q),
    queryFn: () => api.get<Page<Project>>("/projects", { scope, q, limit: 200 }),
  });
}

export function useMembers(slug: string | undefined) {
  return useQuery({
    queryKey: qk.members(slug ?? ""),
    queryFn: () => api.get<Member[]>(`/projects/${slug}/members`),
    enabled: !!slug,
  });
}

export function useEvents(slug: string, params?: QueryParams) {
  return useQuery({
    queryKey: qk.events(slug, params),
    queryFn: () => api.get<Page<CairnEvent>>(`/projects/${slug}/events`, params),
    enabled: !!slug,
  });
}

/** Resolve one entity ref (id, number, slug, or doc title) to {title, url, ...}.
 * Uses a soft lookup: a ref that does not resolve comes back with `found: false` (not a 404),
 * so broken wikilinks do not fill the console with errors. A private project you cannot see is still a 404. */
export function useEntity(slug: string, type: string, id: string) {
  return useQuery({
    queryKey: qk.entity(slug, type, id),
    queryFn: () => api.get<EntityInfo>(`/projects/${slug}/entities/${type}/${encodeURIComponent(id)}`, { soft: true }),
    enabled: !!slug && !!type && !!id,
    staleTime: 60_000,
    retry: false,
    // A missing ref is cached like a result: do not ask again on every mount.
    retryOnMount: false,
    refetchOnMount: (q) => q.state.data?.found !== false && !(q.state.error instanceof ApiError && q.state.error.status === 404),
  });
}

export function useLinks(slug: string, type: string, id: string) {
  return useQuery({
    queryKey: qk.links(slug, type, id),
    queryFn: () => api.get<LinksOf>(`/projects/${slug}/links`, { type, id }),
    enabled: !!slug && !!type && !!id,
  });
}

export function useAddLink(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { src_type: string; src_id: string; rel: Rel; dst_type: string; dst_id: string; note?: string }) =>
      api.post<LinkItem>(`/projects/${slug}/links`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["project", slug, "links"] }),
  });
}

export function useRemoveLink(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (linkId: string) => api.del(`/projects/${slug}/links/${linkId}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["project", slug, "links"] }),
  });
}

export function useAttachments(slug: string, type: string, id: string) {
  return useQuery({
    queryKey: qk.attachments(slug, type, id),
    queryFn: () => api.get<Page<Attachment>>(`/projects/${slug}/attachments`, { target_type: type, target_id: id }),
    enabled: !!slug && !!type && !!id,
  });
}

// ---------------------------------------------------------------- project settings

export type ProjectPatch = Partial<Pick<Project, "name" | "description" | "visibility" | "start_here" | "slug">>;

export function useUpdateProject(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: ProjectPatch) => api.patch<Project>(`/projects/${slug}`, body),
    onSuccess: (p) => {
      qc.setQueryData(qk.project(p.slug), p);
      qc.invalidateQueries({ queryKey: ["projects"] });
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

// ---------------------------------------------------------------- account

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
