/**
 * API calls of module O (SPEC-V2): submissions, review points, digest, templates, W&B.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type { ActorRef, EntityBase, Page } from "./core";

// ---------------------------------------------------------------- submissions

export const SUBMISSION_STATUSES = ["drafting", "submitted", "under_review", "rebuttal", "accepted", "rejected", "withdrawn", "camera_ready", "published"] as const;
export type SubmissionStatus = (typeof SUBMISSION_STATUSES)[number];
export const SUBMISSION_STATUS_LABELS: Record<SubmissionStatus, string> = {
  drafting: "Drafting",
  submitted: "Submitted",
  under_review: "Under review",
  rebuttal: "Rebuttal",
  accepted: "Accepted",
  rejected: "Rejected",
  withdrawn: "Withdrawn",
  camera_ready: "Camera ready",
  published: "Published",
};
export const CLOSED_SUBMISSION_STATUSES: SubmissionStatus[] = ["rejected", "withdrawn", "published"];

export const REVIEW_CATEGORIES = ["experiment", "clarity", "related_work", "novelty", "other"] as const;
export type ReviewCategory = (typeof REVIEW_CATEGORIES)[number];
export const REVIEW_CATEGORY_LABELS: Record<ReviewCategory, string> = {
  clarity: "Clarity",
  experiment: "Experiment",
  related_work: "Related work",
  novelty: "Novelty",
  other: "Other",
};

export const POINT_STATUSES = ["todo", "drafted", "done", "wont_address"] as const;
export type PointStatus = (typeof POINT_STATUSES)[number];
export const POINT_STATUS_LABELS: Record<PointStatus, string> = {
  todo: "To do",
  drafted: "Drafted",
  done: "Done",
  wont_address: "Won't address",
};

export type LinkedRef = { type: string; id: string; title: string; url: string; status: string | null; rel: string };
export type Progress = { total: number; todo: number; drafted: number; done: number; wont_address: number; addressed: number; percent: number };

export type ReviewPoint = EntityBase & {
  submission_id: string;
  reviewer: string;
  number: number;
  label: string;
  quote: string;
  category: ReviewCategory;
  response: string;
  status: PointStatus;
  position: number;
  linked: LinkedRef[];
};

export type ReviewerGroup = { reviewer: string; progress: Progress; points: ReviewPoint[] };

export type Submission = EntityBase & {
  slug: string;
  title: string;
  venue: string;
  track: string;
  deadline: string | null;
  days_left: number | null;
  status: SubmissionStatus;
  paper_doc_id: string | null;
  paper_doc: LinkedRef | null;
  arxiv_url: string;
  openreview_url: string;
  decision_date: string | null;
  notes: string;
  url: string;
  progress: Progress;
};

export type SubmissionDetail = Submission & { reviewers: ReviewerGroup[]; linked: LinkedRef[] };

export type SubmissionInput = {
  title: string;
  venue?: string;
  track?: string;
  deadline?: string | null;
  status?: SubmissionStatus;
  paper_doc_id?: string | null;
  arxiv_url?: string;
  openreview_url?: string;
  decision_date?: string | null;
  notes?: string;
};
export type SubmissionPatch = Partial<SubmissionInput>;

export type PointInput = { reviewer?: string; quote: string; category?: ReviewCategory; response?: string; status?: PointStatus; number?: number };
export type PointPatch = Partial<Omit<PointInput, "quote">> & { quote?: string };

const subKeys = {
  all: (slug: string) => ["project", slug, "submissions"] as const,
  list: (slug: string, params: object) => ["project", slug, "submissions", "list", params] as const,
  one: (slug: string, key: string) => ["project", slug, "submissions", "one", key] as const,
};

export function submissionsBase(slug: string) {
  return `/projects/${slug}/submissions`;
}

export function useSubmissions(slug: string, params: { q?: string; status?: string; active?: boolean } = {}) {
  return useQuery({
    queryKey: subKeys.list(slug, params),
    queryFn: () => api.get<Page<Submission>>(submissionsBase(slug), { ...params, limit: 200 }),
    enabled: !!slug,
  });
}

export function useSubmission(slug: string, key: string | undefined) {
  return useQuery({
    queryKey: subKeys.one(slug, key ?? ""),
    queryFn: () => api.get<SubmissionDetail>(`${submissionsBase(slug)}/${key}`),
    enabled: !!slug && !!key,
  });
}

function useInvalidateSubs(slug: string) {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: subKeys.all(slug) });
    qc.invalidateQueries({ queryKey: ["project", slug, "links"] });
  };
}

export function useCreateSubmission(slug: string) {
  const done = useInvalidateSubs(slug);
  return useMutation({
    mutationFn: (body: SubmissionInput) => api.post<SubmissionDetail>(submissionsBase(slug), body),
    onSuccess: done,
  });
}

export function useUpdateSubmission(slug: string, key: string) {
  const qc = useQueryClient();
  const done = useInvalidateSubs(slug);
  return useMutation({
    mutationFn: (patch: SubmissionPatch) => api.patch<SubmissionDetail>(`${submissionsBase(slug)}/${key}`, patch),
    onSuccess: (data) => {
      qc.setQueryData(subKeys.one(slug, key), data);
      done();
    },
  });
}

export function useDeleteSubmission(slug: string) {
  const done = useInvalidateSubs(slug);
  return useMutation({ mutationFn: (key: string) => api.del(`${submissionsBase(slug)}/${key}`), onSuccess: done });
}

export function useSubmissionLink(slug: string, key: string) {
  const done = useInvalidateSubs(slug);
  return useMutation({
    mutationFn: (v: { ref: string } | { remove: { type: string; id: string } }) =>
      "ref" in v
        ? api.post<SubmissionDetail>(`${submissionsBase(slug)}/${key}/links`, { ref: v.ref })
        : api.del<SubmissionDetail>(`${submissionsBase(slug)}/${key}/links/${v.remove.type}/${encodeURIComponent(v.remove.id)}`),
    onSuccess: done,
  });
}

export function useAddPoint(slug: string, key: string) {
  const done = useInvalidateSubs(slug);
  return useMutation({ mutationFn: (body: PointInput) => api.post<ReviewPoint>(`${submissionsBase(slug)}/${key}/points`, body), onSuccess: done });
}

export function useAddPointsBulk(slug: string, key: string) {
  const done = useInvalidateSubs(slug);
  return useMutation({
    mutationFn: (body: { reviewer: string; text: string; category?: ReviewCategory }) => api.post<ReviewPoint[]>(`${submissionsBase(slug)}/${key}/points/bulk`, body),
    onSuccess: done,
  });
}

export function useUpdatePoint(slug: string, key: string) {
  const done = useInvalidateSubs(slug);
  return useMutation({
    mutationFn: ({ point, patch }: { point: string; patch: PointPatch }) => api.patch<ReviewPoint>(`${submissionsBase(slug)}/${key}/points/${point}`, patch),
    onSuccess: done,
  });
}

export function useDeletePoint(slug: string, key: string) {
  const done = useInvalidateSubs(slug);
  return useMutation({ mutationFn: (point: string) => api.del(`${submissionsBase(slug)}/${key}/points/${point}`), onSuccess: done });
}

export function usePointLink(slug: string, key: string) {
  const done = useInvalidateSubs(slug);
  return useMutation({
    mutationFn: (v: { point: string; ref: string } | { point: string; remove: { type: string; id: string } }) =>
      "ref" in v
        ? api.post<ReviewPoint>(`${submissionsBase(slug)}/${key}/points/${v.point}/links`, { ref: v.ref })
        : api.del<ReviewPoint>(`${submissionsBase(slug)}/${key}/points/${v.point}/links/${v.remove.type}/${encodeURIComponent(v.remove.id)}`),
    onSuccess: done,
  });
}

export function usePointTask(slug: string, key: string) {
  const qc = useQueryClient();
  const done = useInvalidateSubs(slug);
  return useMutation({
    mutationFn: (point: string) => api.post<ReviewPoint>(`${submissionsBase(slug)}/${key}/points/${point}/task`, {}),
    onSuccess: () => {
      done();
      qc.invalidateQueries({ queryKey: ["project", slug, "tasks"] });
    },
  });
}

export async function fetchRebuttalMarkdown(slug: string, key: string, onlyReady = false): Promise<string> {
  const res = await fetch(`/api${submissionsBase(slug)}/${key}/rebuttal.md${onlyReady ? "?only_ready=true" : ""}`, { credentials: "same-origin" });
  if (!res.ok) throw new Error("Could not export the rebuttal.");
  return res.text();
}

export function rebuttalDownloadUrl(slug: string, key: string, onlyReady = false) {
  return `/api${submissionsBase(slug)}/${key}/rebuttal.md?download=true${onlyReady ? "&only_ready=true" : ""}`;
}

export type SavedDoc = { id: string; title: string; slug: string; url: string };

export function useRebuttalDoc(slug: string, key: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { only_ready?: boolean; title?: string }) => api.post<SavedDoc>(`${submissionsBase(slug)}/${key}/rebuttal/doc`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["project", slug, "docs"] }),
  });
}

// ---------------------------------------------------------------- digest

export type DigestItem = {
  type: string;
  id: string;
  title: string;
  url: string;
  status: string | null;
  number: number | null;
  stage: string | null;
  ts: string | null;
  by: string;
  actor: ActorRef;
};
export type StageSteps = { stage: string; count: number; failed: number; steps: DigestItem[] };
export type PersonActivity = { name: string; is_agent: boolean; actor: ActorRef; total: number; counts: Record<string, number>; summary: string };
export type Deadline = { type: "task" | "submission"; id: string; title: string; url: string; date: string; days_left: number; status: string; who: string };
export type DigestCounts = {
  events: number;
  results: number;
  decisions: number;
  issues_opened: number;
  issues_fixed: number;
  ideas: number;
  steps: number;
  people: number;
  agents: number;
};
export type Digest = {
  project: { slug: string; name: string };
  since: string;
  until: string;
  days: number;
  counts: DigestCounts;
  summary: string;
  results: DigestItem[];
  decisions: DigestItem[];
  issues_opened: DigestItem[];
  issues_fixed: DigestItem[];
  ideas: DigestItem[];
  submissions: DigestItem[];
  steps_by_stage: StageSteps[];
  people: PersonActivity[];
  deadlines: Deadline[];
  empty: boolean;
};

export function useDigest(slug: string, range: { since?: string; until?: string }) {
  return useQuery({
    queryKey: ["project", slug, "digest", range],
    queryFn: () => api.get<Digest>(`/projects/${slug}/digest`, range),
    enabled: !!slug,
  });
}

export async function fetchDigestMarkdown(slug: string, range: { since?: string; until?: string }): Promise<string> {
  const qs = new URLSearchParams(Object.entries(range).filter(([, v]) => !!v) as [string, string][]).toString();
  const res = await fetch(`/api/projects/${slug}/digest/markdown${qs ? `?${qs}` : ""}`, { credentials: "same-origin" });
  if (!res.ok) throw new Error("Could not make the Markdown.");
  return res.text();
}

export function useSaveDigest(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { since?: string; until?: string; title?: string; body?: string }) => api.post<SavedDoc>(`/projects/${slug}/digest/doc`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["project", slug, "docs"] }),
  });
}

export type DigestSubscription = { email_enabled: boolean; subscribed: boolean };

export function useDigestSubscription(slug: string, enabled = true) {
  return useQuery({
    queryKey: ["project", slug, "digest-subscription"],
    queryFn: () => api.get<DigestSubscription>(`/projects/${slug}/digest/subscription`),
    enabled: !!slug && enabled,
  });
}

export function useSetDigestSubscription(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (subscribed: boolean) => api.put<DigestSubscription>(`/projects/${slug}/digest/subscription`, { subscribed }),
    onSuccess: (data) => qc.setQueryData(["project", slug, "digest-subscription"], data),
  });
}

// ---------------------------------------------------------------- templates

export type DocTemplate = { id: string; title: string; description: string; kind: string; doc_title: string; body: string | null };
export type ProjectTemplate = {
  id: string;
  title: string;
  description: string;
  chapters: { stage: string; title: string; summary: string }[];
  docs: DocTemplate[];
  start_here: string | null;
};
export type ApplyTemplateResult = {
  template: string;
  project: string;
  start_here: boolean;
  chapters: { id: string; number: number; title: string; stage: string; url: string }[];
  docs: { id: string; title: string; kind: string; url: string }[];
  skipped: string[];
};

export function useDocTemplates(enabled = true) {
  return useQuery({ queryKey: ["templates", "docs"], queryFn: () => api.get<DocTemplate[]>("/templates/docs"), staleTime: 5 * 60_000, enabled });
}

export function fetchDocTemplate(id: string, project?: string) {
  return api.get<DocTemplate>(`/templates/docs/${id}`, { project });
}

export function useProjectTemplates() {
  return useQuery({ queryKey: ["templates", "projects"], queryFn: () => api.get<ProjectTemplate[]>("/templates/projects"), staleTime: 5 * 60_000 });
}

export function applyProjectTemplate(id: string, project: string) {
  return api.post<ApplyTemplateResult>(`/templates/projects/${id}/apply`, { project });
}

// ---------------------------------------------------------------- W&B

export type WandbKey = { connected: boolean; login: string; entity: string; last4: string; checked_at: string | null; error: string };
export type WandbRunLink = {
  linked: boolean;
  entity: string;
  project: string;
  run_id: string;
  url: string;
  has_key: boolean;
  last_fetched_at: string | null;
  last_fetched_by: string;
  metrics_count: number;
  config_count: number;
};
export type WandbFetchResult = WandbRunLink & { metrics_changed: string[]; config_changed: string[] };

export function useWandbKey(enabled = true) {
  return useQuery({ queryKey: ["me", "wandb"], queryFn: () => api.get<WandbKey>("/me/wandb"), enabled });
}

export function useSaveWandbKey() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (apiKey: string) => api.put<WandbKey>("/me/wandb", { api_key: apiKey }),
    onSuccess: (data) => {
      qc.setQueryData(["me", "wandb"], data);
      qc.invalidateQueries({ queryKey: ["wandb-run"] });
    },
  });
}

export function useTestWandbKey() {
  const qc = useQueryClient();
  return useMutation({ mutationFn: () => api.post<WandbKey>("/me/wandb/test"), onSuccess: (data) => qc.setQueryData(["me", "wandb"], data) });
}

export function useDeleteWandbKey() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.del("/me/wandb"),
    onSuccess: () => {
      qc.setQueryData(["me", "wandb"], { connected: false, login: "", entity: "", last4: "", checked_at: null, error: "" });
      qc.invalidateQueries({ queryKey: ["wandb-run"] });
    },
  });
}

export function useWandbRun(slug: string, runId: string) {
  return useQuery({
    queryKey: ["wandb-run", slug, runId],
    queryFn: () => api.get<WandbRunLink>(`/projects/${slug}/runs/${runId}/wandb`),
    enabled: !!slug && !!runId,
  });
}

export function useFetchWandbRun(slug: string, runId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<WandbFetchResult>(`/projects/${slug}/runs/${runId}/wandb/fetch`),
    onSuccess: (data) => {
      qc.setQueryData(["wandb-run", slug, runId], data);
      qc.invalidateQueries({ queryKey: ["project", slug, "log"] });
      qc.invalidateQueries({ queryKey: ["project", slug, "events"] });
    },
  });
}
