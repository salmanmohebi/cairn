/**
 * API calls of module L (SPEC-V2): members and roles, invites, share links, the shared view,
 * pinned projects. Backend: cairn/api/{projects,invites,shares,share_public}.py.
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "./client";
import { qk, type ActorRef, type Me, type Page, type Project, type Role, type UserRef } from "./core";
import type { StageView, Story, StoryGroup, StoryItem } from "./story";

// ---------------------------------------------------------------- types

/** Parts of a project a guest can be given (SPEC-V2 L). */
export const SECTIONS = [
  "home",
  "story",
  "ideas",
  "boards",
  "discussions",
  "literature",
  "results",
  "tasks",
  "meetings",
  "decisions",
  "docs",
  "files",
  "data",
  "issues",
  "runs",
  "steps",
  "repos",
  "submissions",
] as const;
export type Section = (typeof SECTIONS)[number];

export const SECTION_LABELS: Record<Section, string> = {
  home: "Home and Start here",
  story: "Story",
  ideas: "Ideas",
  boards: "Brainstorm boards",
  discussions: "Discussions",
  literature: "Literature",
  results: "Results",
  tasks: "Tasks",
  meetings: "Meetings",
  decisions: "Decisions",
  docs: "Docs",
  files: "Files",
  data: "Data",
  issues: "Issues",
  runs: "Runs",
  steps: "Steps",
  repos: "Repos",
  submissions: "Submissions",
};

/** The scope flag that lets a guest comment. */
export const COMMENT_SCOPE = "comment";

export const ROLE_INFO: Record<Role, { label: string; help: string }> = {
  owner: { label: "Owner", help: "Everything, also members, settings and deletion" },
  editor: { label: "Editor", help: "Can add and change things" },
  commenter: { label: "Commenter", help: "Can read, comment, react, vote and add brainstorm notes" },
  viewer: { label: "Viewer", help: "Can read" },
  guest: { label: "Guest", help: "Can read only the parts or items you choose" },
};

/** Project with the module L fields. */
export type ProjectV2 = Project & { pinned?: boolean; can_comment?: boolean; my_scopes?: string[] };

export type MemberV2 = {
  user: UserRef;
  email: string;
  role: Role;
  created_at: string;
  scopes: string[];
  handle: string | null;
  /** false for a guest in a public project: everyone reads all of it, so the scopes do not limit reading */
  scopes_apply?: boolean;
};

export type InviteStatus = "pending" | "used" | "expired" | "revoked";

export type Invite = {
  id: string;
  role: Role;
  email: string | null;
  scopes: string[];
  expires_at: string | null;
  max_uses: number | null;
  uses: number;
  revoked_at: string | null;
  status: InviteStatus;
  created_at: string;
  created_by: ActorRef;
};

export type InviteCreated = Invite & { token: string; url: string; emailed: boolean; email_error: string | null; warning?: string | null };

export type InviteIn = { role: Role; email?: string | null; scopes?: string[]; expires_in_days?: number | null; max_uses?: number | null; send_email?: boolean };

export type InvitePublic = {
  project_name: string;
  project_slug: string;
  project_description: string;
  role: Role;
  invited_by: string | null;
  expires_at: string | null;
  status: InviteStatus;
  valid: boolean;
  email_hint: string | null;
  logged_in: boolean;
  already_member: boolean;
  my_role: Role | null;
  signup_open: boolean;
  /** a public project: a guest reads all of it anyway */
  project_public?: boolean;
};

export type SharingSettings = {
  editors_can_invite: boolean;
  editors_can_share: boolean;
  can_invite: boolean;
  can_share: boolean;
  smtp_enabled: boolean;
  roles_i_can_invite: Role[];
  /** a public project: everyone reads everything, guest scopes do not limit reading */
  project_public?: boolean;
};

export type ShareTarget = { kind: "entity"; refs: string[] } | { kind: "collection"; refs: string[] } | { kind: "section"; section: Section };

export type EntityInfo = { type: string; id: string; title: string; url: string; status?: string | null; number?: number | null; stage?: string | null };

export type ShareStatus = "active" | "expired" | "revoked";

export type Share = {
  id: string;
  title: string;
  target: { kind: "entity" | "collection" | "section"; refs?: string[]; section?: Section };
  items: EntityInfo[];
  allow_comments: boolean;
  has_password: boolean;
  expires_at: string | null;
  revoked_at: string | null;
  status: ShareStatus;
  views: number;
  last_viewed_at: string | null;
  created_at: string;
  created_by: ActorRef;
};

export type ShareCreated = Share & { token: string; url: string };

export type ShareIn = { title?: string; target: ShareTarget; allow_comments?: boolean; expires_in_days?: number | null; password?: string | null };

export type SharePatch = { title?: string; allow_comments?: boolean; expires_in_days?: number; password?: string };

// shared view (/s/:token)
export type ShareItemRef = { type: string; id: string; title: string; status?: string | null; stage?: string | null; number?: number | null };
export type ShareView = {
  title: string;
  project_name: string;
  kind: "entity" | "section" | "collection" | "";
  section: Section | null;
  allow_comments: boolean;
  needs_password: boolean;
  locked: boolean;
  expires_at: string | null;
  items: ShareItemRef[];
};
export type ShareItem = {
  type: string;
  id: string;
  title: string;
  markdown: string;
  fields: { label: string; value: string }[];
  comments_allowed: boolean;
  comment_count: number;
  updated_at: string | null;
};
export type ShareComment = {
  id: string;
  parent_id: string | null;
  anchor: { quote: string; prefix?: string; suffix?: string } | null;
  body: string;
  author: { name: string; kind: "person" | "agent" | "external" };
  created_at: string;
  resolved: boolean;
};

// ---------------------------------------------------------------- keys

export const sk = {
  members: (slug: string) => qk.members(slug),
  invites: (slug: string) => ["project", slug, "invites"] as const,
  sharing: (slug: string) => ["project", slug, "sharing"] as const,
  shares: (slug: string, target?: string) => ["project", slug, "shares", target ?? ""] as const,
  invite: (token: string) => ["invite", token] as const,
  shareView: (token: string, key: string) => ["share", token, "view", key] as const,
  shareItem: (token: string, key: string, type: string, id: string) => ["share", token, "item", key, type, id] as const,
  shareComments: (token: string, key: string, type: string, id: string) => ["share", token, "comments", key, type, id] as const,
};

// ---------------------------------------------------------------- members

export function useMembersV2(slug: string | undefined) {
  return useQuery({ queryKey: qk.members(slug ?? ""), queryFn: () => api.get<MemberV2[]>(`/projects/${slug}/members`), enabled: !!slug });
}

function useInvalidateMembers(slug: string) {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: qk.members(slug) });
    qc.invalidateQueries({ queryKey: qk.project(slug) });
  };
}

/** POST /members always makes a one-use invite for that email (the same answer for known and
 * unknown emails), so nobody can find out who has an account. */
export type MemberInvite = InviteCreated & { message: string };

export function useAddMemberV2(slug: string) {
  const done = useInvalidateMembers(slug);
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { email: string; role: Role; scopes?: string[] }) => api.post<MemberInvite>(`/projects/${slug}/members`, body),
    onSuccess: () => {
      done();
      qc.invalidateQueries({ queryKey: sk.invites(slug) });
    },
  });
}

export function useUpdateMemberV2(slug: string) {
  const done = useInvalidateMembers(slug);
  return useMutation({ mutationFn: ({ userId, ...body }: { userId: string; role?: Role; scopes?: string[] }) => api.patch<MemberV2>(`/projects/${slug}/members/${userId}`, body), onSuccess: done });
}

export function useRemoveMemberV2(slug: string) {
  const qc = useQueryClient();
  const done = useInvalidateMembers(slug);
  return useMutation({
    mutationFn: (userId: string) => api.del(`/projects/${slug}/members/${userId}`),
    onSuccess: () => {
      done();
      qc.invalidateQueries({ queryKey: ["projects"] });
    },
  });
}

// ---------------------------------------------------------------- invites and settings

export function useSharingSettings(slug: string | undefined) {
  return useQuery({ queryKey: sk.sharing(slug ?? ""), queryFn: () => api.get<SharingSettings>(`/projects/${slug}/sharing`), enabled: !!slug });
}

export function useUpdateSharingSettings(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: Partial<Pick<SharingSettings, "editors_can_invite" | "editors_can_share">>) => api.patch<SharingSettings>(`/projects/${slug}/sharing`, body),
    onSuccess: (data) => qc.setQueryData(sk.sharing(slug), data),
  });
}

export function useInvites(slug: string | undefined, enabled = true) {
  return useQuery({ queryKey: sk.invites(slug ?? ""), queryFn: () => api.get<Invite[]>(`/projects/${slug}/invites`), enabled: !!slug && enabled });
}

export function useCreateInvite(slug: string) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (body: InviteIn) => api.post<InviteCreated>(`/projects/${slug}/invites`, body), onSuccess: () => qc.invalidateQueries({ queryKey: sk.invites(slug) }) });
}

export function useRevokeInvite(slug: string) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: (id: string) => api.del(`/projects/${slug}/invites/${id}`), onSuccess: () => qc.invalidateQueries({ queryKey: sk.invites(slug) }) });
}

/** What an invite link is for (works without login). */
export function useInviteInfo(token: string) {
  return useQuery({ queryKey: sk.invite(token), queryFn: () => api.get<InvitePublic>(`/invites/${encodeURIComponent(token)}`), retry: false });
}

export function useAcceptInvite(token: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<{ project_slug: string; role: Role; already_member: boolean }>(`/invites/${encodeURIComponent(token)}/accept`),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["projects"] });
      qc.invalidateQueries({ queryKey: sk.invite(token) });
    },
  });
}

export function useRegisterWithInvite() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { token: string; name: string; email: string; password: string }) => api.post<Me>("/auth/register-invite", body),
    onSuccess: (me) => {
      qc.clear();
      qc.setQueryData(qk.me, me);
    },
  });
}

// ---------------------------------------------------------------- share links (project side)

export function useShares(slug: string | undefined, target?: { type: string; id: string }, enabled = true) {
  const key = target ? `${target.type}:${target.id}` : undefined;
  return useQuery({
    queryKey: sk.shares(slug ?? "", key),
    queryFn: () => api.get<Share[]>(`/projects/${slug}/shares`, target ? { target_type: target.type, target_id: target.id } : undefined),
    enabled: !!slug && enabled,
    placeholderData: keepPreviousData,
  });
}

function useInvalidateShares(slug: string) {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: ["project", slug, "shares"] });
}

export function useCreateShare(slug: string) {
  const done = useInvalidateShares(slug);
  return useMutation({ mutationFn: (body: ShareIn) => api.post<ShareCreated>(`/projects/${slug}/shares`, body), onSuccess: done });
}

export function useUpdateShare(slug: string) {
  const done = useInvalidateShares(slug);
  return useMutation({ mutationFn: ({ id, ...body }: SharePatch & { id: string }) => api.patch<Share>(`/projects/${slug}/shares/${id}`, body), onSuccess: done });
}

export function useRevokeShare(slug: string) {
  const done = useInvalidateShares(slug);
  return useMutation({ mutationFn: (id: string) => api.post<Share>(`/projects/${slug}/shares/${id}/revoke`), onSuccess: done });
}

export function useDeleteShare(slug: string) {
  const done = useInvalidateShares(slug);
  return useMutation({ mutationFn: (id: string) => api.del(`/projects/${slug}/shares/${id}`), onSuccess: done });
}

// ---------------------------------------------------------------- pins

export function usePinProject() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ slug, pinned }: { slug: string; pinned: boolean }) => (pinned ? api.put<{ pinned: boolean }>(`/projects/${slug}/pin`) : api.del<{ pinned: boolean }>(`/projects/${slug}/pin`)),
    onSuccess: (_d, { slug }) => {
      qc.invalidateQueries({ queryKey: ["projects"] });
      qc.invalidateQueries({ queryKey: qk.project(slug) });
    },
  });
}

/** Project list with the module L filters (search, archived, pinned first). */
export function useProjectList(params: { scope: "mine" | "public" | "all" | "pinned"; q?: string; archived?: "all" | "active" | "archived" }) {
  return useQuery({
    queryKey: ["projects", "v2", params.scope, params.q ?? "", params.archived ?? "all"],
    queryFn: () => api.get<Page<ProjectV2>>("/projects", { scope: params.scope, q: params.q, archived: params.archived, limit: 200 }),
    placeholderData: keepPreviousData,
  });
}

// ---------------------------------------------------------------- shared view (/s/:token)

const KEY_STORE = "cairn.share-keys";

/** The unlock key of a password link (kept for this browser tab only). */
export function getShareKey(token: string): string {
  try {
    const all = JSON.parse(sessionStorage.getItem(KEY_STORE) || "{}") as Record<string, string>;
    return all[token] ?? "";
  } catch {
    return "";
  }
}

export function setShareKey(token: string, key: string) {
  try {
    const all = JSON.parse(sessionStorage.getItem(KEY_STORE) || "{}") as Record<string, string>;
    all[token] = key;
    sessionStorage.setItem(KEY_STORE, JSON.stringify(all));
  } catch {
    /* private mode: the key lives in memory only */
  }
}

async function shareFetch<T>(token: string, key: string, path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json", ...(init.headers as Record<string, string>) };
  if (key) headers["X-Share-Key"] = key;
  let res: Response;
  try {
    // credentials "omit": a share link never uses the viewer's login
    res = await fetch(`/api/share/${encodeURIComponent(token)}${path}`, { ...init, headers, credentials: "omit" });
  } catch {
    throw new ApiError(0, "Cannot reach the server. Check your connection.");
  }
  const text = await res.text();
  let data: unknown = undefined;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }
  if (!res.ok) {
    const detail = data && typeof data === "object" && "detail" in data && typeof (data as { detail: unknown }).detail === "string" ? (data as { detail: string }).detail : res.statusText;
    throw new ApiError(res.status, detail || `Error ${res.status}`, data);
  }
  return data as T;
}

/** Share links already counted as a view in this page load: a refetch (after a comment, on focus) is not a new view. */
const countedViews = new Set<string>();

export function useShareView(token: string, key: string) {
  return useQuery({
    queryKey: sk.shareView(token, key),
    queryFn: async () => {
      const first = !countedViews.has(token);
      const view = await shareFetch<ShareView>(token, key, first ? "" : "?count=false");
      if (!view.locked) countedViews.add(token);
      return view;
    },
    retry: false,
    staleTime: 60_000,
  });
}

export function useShareItem(token: string, key: string, type: string | undefined, id: string | undefined) {
  return useQuery({
    queryKey: sk.shareItem(token, key, type ?? "", id ?? ""),
    queryFn: () => shareFetch<ShareItem>(token, key, `/items/${encodeURIComponent(type!)}/${id!.split("/").map(encodeURIComponent).join("/")}`),
    enabled: !!type && !!id,
    retry: false,
  });
}

export function useShareComments(token: string, key: string, type: string, id: string, enabled: boolean) {
  return useQuery({
    queryKey: sk.shareComments(token, key, type, id),
    queryFn: () => shareFetch<ShareComment[]>(token, key, `/comments?target_type=${encodeURIComponent(type)}&target_id=${encodeURIComponent(id)}`),
    enabled,
  });
}

export function useAddShareComment(token: string, key: string, type: string, id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { body: string; guest_name: string; parent_id?: string | null }) =>
      shareFetch<ShareComment>(token, key, "/comments", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ target_type: type, target_id: id, ...body }) }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: sk.shareComments(token, key, type, id) });
      qc.invalidateQueries({ queryKey: ["share", token, "item"] });
    },
  });
}

// ---------------------------------------------------------------- shared story (links of the Story part)

/** Level 3 of a shared story: the items you may see, and how many others are private. */
export type ShareStoryGroup = { group: StoryGroup; items: StoryItem[]; hidden: number };

export function useShareStory(token: string, key: string, enabled: boolean) {
  return useQuery({ queryKey: ["share", token, "story", key] as const, queryFn: () => shareFetch<Story>(token, key, "/story"), enabled, retry: false });
}

export function useShareStoryStage(token: string, key: string, stage: string | null) {
  return useQuery({
    queryKey: ["share", token, "story", key, "stage", stage ?? ""] as const,
    queryFn: () => shareFetch<StageView>(token, key, `/story/stages/${encodeURIComponent(stage ?? "")}`),
    enabled: !!stage,
    retry: false,
    placeholderData: keepPreviousData,
  });
}

export function useShareStoryGroup(token: string, key: string, group: string | null) {
  return useQuery({
    queryKey: ["share", token, "story", key, "group", group ?? ""] as const,
    queryFn: () => shareFetch<ShareStoryGroup>(token, key, `/story/groups/${encodeURIComponent(group ?? "")}`),
    enabled: !!group,
    retry: false,
  });
}

export function unlockShare(token: string, password: string) {
  return shareFetch<{ key: string; expires_at: string }>(token, "", "/unlock", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ password }) });
}

// ---------------------------------------------------------------- small helpers

/** Human text for a share target, e.g. "Section: Results" or "3 items". */
export function describeTarget(share: Pick<Share, "target" | "items">): string {
  const t = share.target;
  if (t.kind === "section" && t.section) return `Section: ${SECTION_LABELS[t.section] ?? t.section}`;
  const n = t.refs?.length ?? share.items.length;
  if (t.kind === "entity") return share.items[0]?.title ? `One item: ${share.items[0].title}` : "One item";
  return `${n} item${n === 1 ? "" : "s"}`;
}

/** Shown where guest scopes are chosen or listed in a public project. */
export const PUBLIC_GUEST_NOTE = "This project is public: everyone can read all of it. The parts you choose do not limit what a guest reads. Make the project private to share only some parts.";

/** Human text for guest scopes, e.g. "Results, Story · can comment". */
export function describeScopes(scopes: string[]): string {
  const parts = scopes.filter((s) => s !== COMMENT_SCOPE && !s.includes(":")).map((s) => SECTION_LABELS[s as Section] ?? s);
  const items = scopes.filter((s) => s.includes(":")).length;
  if (items) parts.push(items === 1 ? "1 single item" : `${items} single items`);
  const text = parts.length ? parts.join(", ") : "nothing yet";
  return scopes.includes(COMMENT_SCOPE) ? `${text} · can comment` : text;
}

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}
