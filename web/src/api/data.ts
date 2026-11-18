/**
 * Module A (data): typed API calls and React Query hooks for locations, datasets, pointers,
 * issues and annotations. Backend: src/cairn/api/data.py.
 *
 * Other modules can reuse the pointer and annotation hooks, e.g. on a run page:
 *   usePointers(slug, { owner_type: "run", owner_id: run.id })
 *   useAnnotations(slug, { target_type: "run", target_id: run.id })
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type QueryParams } from "./client";
import type { EntityBase, EntityInfo, EntityType, Graph, ImpactItem, IssueHit, Page, Stage, UserRef } from "./core";

// ---------------------------------------------------------------- enums

export const LOCATION_KINDS = ["hpc", "s3", "hf", "http", "share", "git", "local", "other"] as const;
export type LocationKind = (typeof LOCATION_KINDS)[number];
export const POINTER_KINDS = ["file", "dir", "zarr", "parquet", "netcdf", "geotiff", "table", "url", "other"] as const;
export type PointerKind = (typeof POINTER_KINDS)[number];
export const POINTER_STATUSES = ["unknown", "ok", "missing", "changed", "no_access"] as const;
export type PointerStatus = (typeof POINTER_STATUSES)[number];
export const DATASET_ROLES = ["input", "target", "auxiliary", "derived", "output", "other"] as const;
export type DatasetRole = (typeof DATASET_ROLES)[number];
export const DATASET_STATUSES = ["active", "legacy", "deprecated"] as const;
export type DatasetStatus = (typeof DATASET_STATUSES)[number];
export const ISSUE_KINDS = ["data_bug", "code_bug", "question", "erratum", "other"] as const;
export type IssueKind = (typeof ISSUE_KINDS)[number];
export const SEVERITIES = ["low", "medium", "high", "critical"] as const;
export type Severity = (typeof SEVERITIES)[number];
export const ISSUE_STATUSES = ["open", "confirmed", "fixed", "wontfix", "closed"] as const;
export type IssueStatus = (typeof ISSUE_STATUSES)[number];
export type PointerOwner = "dataset" | "run";
export type AnnotationTarget = "dataset" | "pointer" | "run";

export const LOCATION_KIND_LABELS: Record<LocationKind, string> = {
  hpc: "HPC cluster", s3: "S3 bucket", hf: "Hugging Face", http: "Web (HTTP)", share: "Network share", git: "Git repository", local: "Local disk", other: "Other",
};
export const ISSUE_KIND_LABELS: Record<IssueKind, string> = {
  data_bug: "Data bug", code_bug: "Code bug", question: "Question", erratum: "Erratum", other: "Other",
};
export const ISSUE_STATUS_LABELS: Record<IssueStatus, string> = {
  open: "Open", confirmed: "Confirmed", fixed: "Fixed", wontfix: "Won't fix", closed: "Closed",
};
export const POINTER_STATUS_LABELS: Record<PointerStatus, string> = {
  unknown: "Not checked", ok: "OK", missing: "Missing", changed: "Changed", no_access: "No access",
};

// ---------------------------------------------------------------- types

export type Location = EntityBase & {
  name: string;
  kind: LocationKind;
  root: string;
  env_var: string;
  access_note: string;
  pointer_count: number;
};
export type LocationInput = { name: string; kind: LocationKind; root: string; env_var: string; access_note: string };

export type CardVariable = { name: string; description?: string; units?: string; dtype?: string };
/** Croissant-like dataset card. All fields are optional; unknown keys are kept by the server. */
export type DatasetCard = {
  summary?: string;
  variables?: CardVariable[];
  temporal_coverage?: { start?: string; end?: string; description?: string };
  spatial_coverage?: { bbox?: number[]; crs?: string; description?: string };
  resolution?: { spatial?: string; temporal?: string };
  format?: string;
  size?: string;
  keywords?: string[];
  citation?: string;
  creators?: string[];
  known_limitations?: string;
  [key: string]: unknown;
};

export type Dataset = EntityBase & {
  name: string;
  slug: string;
  description: string;
  role: DatasetRole;
  source_url: string;
  license: string;
  version: string;
  status: DatasetStatus;
  card: DatasetCard;
  pointer_count: number;
  open_issue_count: number;
  annotation_count: number;
  pointer_status: Partial<Record<PointerStatus, number>>;
  /** Open or confirmed issues on this dataset, its pointers or its upstream data. */
  open_issues?: IssueHit[];
};
export type DatasetInput = {
  name: string;
  slug?: string | null;
  description?: string;
  role?: DatasetRole;
  source_url?: string;
  license?: string;
  version?: string;
  status?: DatasetStatus;
  card?: DatasetCard;
};

export type LocationRef = { id: string; name: string; kind: LocationKind; root: string; env_var: string };
export type Pointer = EntityBase & {
  owner_type: PointerOwner;
  owner_id: string;
  location_id: string | null;
  location: LocationRef | null;
  path: string;
  full_path: string;
  kind: PointerKind;
  size_bytes: number | null;
  checksum: string;
  meta: Record<string, unknown>;
  status: PointerStatus;
  last_checked_at: string | null;
  note: string;
};
export type PointerInput = {
  owner_type: PointerOwner;
  owner_id: string;
  location_id?: string | null;
  path: string;
  kind?: PointerKind;
  size_bytes?: number | null;
  checksum?: string;
  meta?: Record<string, unknown>;
  status?: PointerStatus;
  note?: string;
};
export type PointerPatch = Partial<Omit<PointerInput, "owner_type" | "owner_id">>;
export type BulkResult = { created: Pointer[]; skipped: string[]; errors: { line: number; text: string; error: string }[] };

export type AffectsItem = { link_id: string; note: string; target: EntityInfo };
export type Issue = EntityBase & {
  number: number;
  title: string;
  body: string;
  kind: IssueKind;
  severity: Severity;
  status: IssueStatus;
  stage: Stage | null;
  assignee_user_id: string | null;
  assignee: UserRef | null;
  workaround: string;
  affects: AffectsItem[];
  fixed_by: EntityInfo[];
};
/** An open issue that may be the same problem as a new one (GET /issues/similar). */
export type SimilarIssue = {
  issue: Issue;
  /** 0..1: how close the titles are */
  score: number;
  /** it affects the same data (or its pointers) */
  same_target: boolean;
  /** close enough that a new issue is probably not needed */
  likely_duplicate: boolean;
  reasons: string[];
};
export type RefInput = { type: EntityType; id: string; note?: string };
export type IssueInput = {
  title: string;
  body?: string;
  kind?: IssueKind;
  severity?: Severity;
  status?: IssueStatus;
  stage?: Stage | null;
  assignee_user_id?: string | null;
  workaround?: string;
  affects?: RefInput[];
};
/** `fixed_by`: the steps or runs that fixed the issue (adds "fixes" links). Send it with
 * status "fixed", or alone later to add a fix. */
export type IssuePatch = Partial<Omit<IssueInput, "affects">> & { fixed_by?: RefInput[] };

/** Which part of the target an annotation is about. Known keys get friendly forms; others are kept. */
export type Selector = {
  samples?: (string | number)[];
  region?: { bbox?: [number, number, number, number]; [k: string]: unknown };
  time?: [string | null, string | null];
  column?: string;
  columns?: string[];
  [key: string]: unknown;
};
export type Annotation = EntityBase & {
  target_type: AnnotationTarget;
  target_id: string;
  target: EntityInfo | null;
  selector: Selector;
  label: string;
  body: string;
};
export type AnnotationInput = { target_type: AnnotationTarget; target_id: string; selector: Selector; label?: string; body?: string };

// ---------------------------------------------------------------- query keys

const base = (slug: string) => `/projects/${slug}`;
export const dk = {
  all: (slug: string) => ["project", slug, "data"] as const,
  locations: (slug: string, p?: QueryParams) => ["project", slug, "data", "locations", p ?? {}] as const,
  datasets: (slug: string, p?: QueryParams) => ["project", slug, "data", "datasets", p ?? {}] as const,
  dataset: (slug: string, key: string) => ["project", slug, "data", "dataset", key] as const,
  pointers: (slug: string, p?: QueryParams) => ["project", slug, "data", "pointers", p ?? {}] as const,
  issues: (slug: string, p?: QueryParams) => ["project", slug, "data", "issues", p ?? {}] as const,
  issue: (slug: string, key: string) => ["project", slug, "data", "issue", key] as const,
  annotations: (slug: string, p?: QueryParams) => ["project", slug, "data", "annotations", p ?? {}] as const,
};

/** After any data write: refresh data lists, links, impact and the event log of the project. */
function useInvalidate(slug: string) {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: dk.all(slug) });
    qc.invalidateQueries({ queryKey: ["project", slug, "links"] });
    qc.invalidateQueries({ queryKey: ["project", slug, "impact"] });
    qc.invalidateQueries({ queryKey: ["project", slug, "graph"] });
    qc.invalidateQueries({ queryKey: ["project", slug, "entity"] });
    qc.invalidateQueries({ queryKey: ["project", slug, "events"] });
  };
}

// ---------------------------------------------------------------- locations

export function useLocations(slug: string, params?: QueryParams) {
  return useQuery({
    queryKey: dk.locations(slug, params),
    queryFn: () => api.get<Page<Location>>(`${base(slug)}/locations`, { limit: 500, ...params }),
    enabled: !!slug,
  });
}

export function useSaveLocation(slug: string) {
  const inv = useInvalidate(slug);
  return useMutation({
    mutationFn: ({ id, ...body }: Partial<LocationInput> & { id?: string }) =>
      id ? api.patch<Location>(`${base(slug)}/locations/${id}`, body) : api.post<Location>(`${base(slug)}/locations`, body),
    onSuccess: inv,
  });
}

export function useDeleteLocation(slug: string) {
  const inv = useInvalidate(slug);
  return useMutation({ mutationFn: (id: string) => api.del(`${base(slug)}/locations/${id}`), onSuccess: inv });
}

// ---------------------------------------------------------------- datasets

export function useDatasets(slug: string, params?: QueryParams) {
  return useQuery({
    queryKey: dk.datasets(slug, params),
    queryFn: () => api.get<Page<Dataset>>(`${base(slug)}/datasets`, { limit: 200, ...params }),
    enabled: !!slug,
  });
}

export function useDataset(slug: string, key: string | undefined) {
  return useQuery({
    queryKey: dk.dataset(slug, key ?? ""),
    queryFn: () => api.get<Dataset>(`${base(slug)}/datasets/${encodeURIComponent(key ?? "")}`),
    enabled: !!slug && !!key,
    retry: (n, err) => (err as { status?: number }).status !== 404 && n < 2,
  });
}

export function useCreateDataset(slug: string) {
  const inv = useInvalidate(slug);
  return useMutation({ mutationFn: (body: DatasetInput) => api.post<Dataset>(`${base(slug)}/datasets`, body), onSuccess: inv });
}

export function useUpdateDataset(slug: string, id: string) {
  const inv = useInvalidate(slug);
  return useMutation({ mutationFn: (body: Partial<DatasetInput>) => api.patch<Dataset>(`${base(slug)}/datasets/${id}`, body), onSuccess: inv });
}

export function useDeleteDataset(slug: string) {
  const inv = useInvalidate(slug);
  return useMutation({ mutationFn: (id: string) => api.del(`${base(slug)}/datasets/${id}`), onSuccess: inv });
}

/** Steps, runs and datasets around a dataset, linked by derived_from / produced_by (core graph). */
export function usePipeline(slug: string, datasetId: string | undefined, depth = 4) {
  return useQuery({
    queryKey: ["project", slug, "graph", "pipeline", datasetId ?? "", depth],
    queryFn: () => api.get<Graph>(`${base(slug)}/graph`, { focus: `dataset:${datasetId}`, rels: "derived_from,produced_by", depth }),
    enabled: !!slug && !!datasetId,
  });
}

// ---------------------------------------------------------------- pointers

export function usePointers(slug: string, params: QueryParams, enabled = true) {
  return useQuery({
    queryKey: dk.pointers(slug, params),
    queryFn: () => api.get<Page<Pointer>>(`${base(slug)}/pointers`, { limit: 500, ...params }),
    enabled: !!slug && enabled,
  });
}

export function useSavePointer(slug: string) {
  const inv = useInvalidate(slug);
  return useMutation({
    mutationFn: ({ id, body }: { id?: string; body: PointerInput | PointerPatch }) =>
      id ? api.patch<Pointer>(`${base(slug)}/pointers/${id}`, body) : api.post<Pointer>(`${base(slug)}/pointers`, body),
    onSuccess: inv,
  });
}

export function useBulkPointers(slug: string) {
  const inv = useInvalidate(slug);
  return useMutation({
    mutationFn: (body: { owner_type: PointerOwner; owner_id: string; location_id?: string | null; lines: string; default_kind?: PointerKind }) =>
      api.post<BulkResult>(`${base(slug)}/pointers/bulk`, body),
    onSuccess: inv,
  });
}

export function useDeletePointer(slug: string) {
  const inv = useInvalidate(slug);
  return useMutation({ mutationFn: (id: string) => api.del(`${base(slug)}/pointers/${id}`), onSuccess: inv });
}

// ---------------------------------------------------------------- issues

export function useIssues(slug: string, params?: QueryParams, enabled = true) {
  return useQuery({
    queryKey: dk.issues(slug, params),
    queryFn: () => api.get<Page<Issue>>(`${base(slug)}/issues`, { limit: 200, ...params }),
    enabled: !!slug && enabled,
  });
}

export function useIssue(slug: string, key: string | undefined) {
  return useQuery({
    queryKey: dk.issue(slug, key ?? ""),
    queryFn: () => api.get<Issue>(`${base(slug)}/issues/${encodeURIComponent(key ?? "")}`),
    enabled: !!slug && !!key,
    retry: (n, err) => (err as { status?: number }).status !== 404 && n < 2,
  });
}

/** Open issues that may be the same as the one being written. Pass a debounced title. */
export function useSimilarIssues(slug: string, params: { title: string; affects: string[]; exclude?: string | number }, enabled = true) {
  const title = params.title.trim();
  const q: QueryParams = { title, affects: params.affects.join(",") || undefined, exclude: params.exclude, limit: 5 };
  return useQuery({
    queryKey: dk.issues(slug, { similar: true, ...q }),
    queryFn: () => api.get<SimilarIssue[]>(`${base(slug)}/issues/similar`, q),
    enabled: !!slug && enabled && (title.length >= 3 || params.affects.length > 0),
    staleTime: 30_000,
    placeholderData: (prev) => prev,
  });
}

export function useCreateIssue(slug: string) {
  const inv = useInvalidate(slug);
  return useMutation({ mutationFn: (body: IssueInput) => api.post<Issue>(`${base(slug)}/issues`, body), onSuccess: inv });
}

export function useUpdateIssue(slug: string, number: number | string) {
  const inv = useInvalidate(slug);
  return useMutation({ mutationFn: (body: IssuePatch) => api.patch<Issue>(`${base(slug)}/issues/${number}`, body), onSuccess: inv });
}

export function useDeleteIssue(slug: string) {
  const inv = useInvalidate(slug);
  return useMutation({ mutationFn: (number: number) => api.del(`${base(slug)}/issues/${number}`), onSuccess: inv });
}

export function useAddAffects(slug: string, number: number | string) {
  const inv = useInvalidate(slug);
  return useMutation({ mutationFn: (ref: RefInput) => api.post<Issue>(`${base(slug)}/issues/${number}/affects`, ref), onSuccess: inv });
}

export function useRemoveAffects(slug: string, number: number | string) {
  const inv = useInvalidate(slug);
  return useMutation({ mutationFn: (linkId: string) => api.del<Issue>(`${base(slug)}/issues/${number}/affects/${linkId}`), onSuccess: inv });
}

/** What an issue (or any entity) affects, with depth and path (core links.impact). */
export function useImpact(slug: string, type: string, key: string | undefined) {
  return useQuery({
    queryKey: ["project", slug, "impact", type, key ?? ""],
    queryFn: () => api.get<Page<ImpactItem>>(`${base(slug)}/impact/${type}/${encodeURIComponent(key ?? "")}`),
    enabled: !!slug && !!key,
  });
}

// ---------------------------------------------------------------- annotations

export function useAnnotations(slug: string, params: QueryParams, enabled = true) {
  return useQuery({
    queryKey: dk.annotations(slug, params),
    queryFn: () => api.get<Page<Annotation>>(`${base(slug)}/annotations`, { limit: 500, ...params }),
    enabled: !!slug && enabled,
  });
}

export function useSaveAnnotation(slug: string) {
  const inv = useInvalidate(slug);
  return useMutation({
    mutationFn: ({ id, body }: { id?: string; body: AnnotationInput | Partial<Omit<AnnotationInput, "target_type" | "target_id">> }) =>
      id ? api.patch<Annotation>(`${base(slug)}/annotations/${id}`, body) : api.post<Annotation>(`${base(slug)}/annotations`, body),
    onSuccess: inv,
  });
}

export function useDeleteAnnotation(slug: string) {
  const inv = useInvalidate(slug);
  return useMutation({ mutationFn: (id: string) => api.del(`${base(slug)}/annotations/${id}`), onSuccess: inv });
}

// ---------------------------------------------------------------- helpers

/** 1536 -> "1.5 KB" */
export function formatBytes(n: number | null | undefined): string {
  if (n === null || n === undefined) return "";
  if (n < 1024) return `${n} B`;
  const units = ["KB", "MB", "GB", "TB", "PB"];
  let v = n / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v >= 10 ? v.toFixed(0) : v.toFixed(1)} ${units[i]}`;
}
