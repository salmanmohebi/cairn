/**
 * Module E (literature): typed API calls and React Query hooks for papers, suggestions, radar.
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type { EntityBase, EntityInfo, Page, UserRef } from "./core";

// ---------------------------------------------------------------- types

export const PAPER_STATUSES = ["to_read", "reading", "read", "relevant", "used", "not_relevant"] as const;
export type PaperStatus = (typeof PAPER_STATUSES)[number];

export const PAPER_STATUS_LABELS: Record<PaperStatus, string> = {
  to_read: "To read",
  reading: "Reading",
  read: "Read",
  relevant: "Relevant",
  used: "Used",
  not_relevant: "Not relevant",
};

export type PaperFields = {
  title: string;
  authors: string[];
  year: number | null;
  venue: string;
  url: string;
  arxiv_id: string;
  doi: string;
  abstract: string;
};

export type Paper = EntityBase &
  PaperFields & {
    tags: string[];
    status: PaperStatus;
    why: string;
    notes: string;
    /** final round: BibTeX key, e.g. "smith2024deep" */
    citekey?: string | null;
  };

export type Backlink = { rel: string; direction: "incoming" | "outgoing"; link_id: string; entity: EntityInfo };

export type PaperDetail = Paper & {
  backlinks: Backlink[];
  from_suggestion: { id: string; source: string; reason: string; score: number | null } | null;
};

export type PaperInput = Partial<PaperFields> & {
  identifier?: string;
  tags?: string[];
  status?: PaperStatus;
  why?: string;
  notes?: string;
};

export type PaperPatch = Partial<Omit<PaperInput, "identifier">> & { citekey?: string };

export type LookupResult = {
  ok: boolean;
  kind: "arxiv" | "doi" | "openreview" | "url" | "title" | "empty";
  source: string;
  error: string;
  meta: PaperFields & { published: string };
  existing_paper_id: string | null;
  existing_suggestion_id: string | null;
};

export type Facets = {
  total: number;
  statuses: Record<PaperStatus, number>;
  tags: { tag: string; count: number }[];
  pending_suggestions: number;
};

export type SuggestionStatus = "pending" | "accepted" | "rejected";
export type SuggestionSource = "radar" | "user" | "agent";

export type Suggestion = EntityBase &
  PaperFields & {
    source: SuggestionSource;
    radar_query_id: string | null;
    radar_query: string | null;
    reason: string;
    score: number | null;
    status: SuggestionStatus;
    decided_by: UserRef | null;
    decided_at: string | null;
    decision_note: string;
    paper_id: string | null;
  };

export type RadarSource = "arxiv" | "openalex";
export const RADAR_SOURCES: { value: RadarSource; label: string }[] = [
  { value: "arxiv", label: "arXiv" },
  { value: "openalex", label: "OpenAlex" },
];

export type RadarQuery = EntityBase & {
  query: string;
  sources: RadarSource[];
  active: boolean;
  interval_days: number;
  last_run_at: string | null;
  last_result: { fetched?: number; added?: number; duplicates?: number; not_relevant?: number; errors?: string[] };
  next_run_at: string | null;
  pending_count: number;
  found_count: number;
};

export type RadarRun = {
  query: RadarQuery;
  fetched: number;
  added: number;
  duplicates: number;
  not_relevant: number;
  errors: string[];
  suggestion_ids: string[];
};

/** Body of a 409 "already there" answer. */
export type DuplicateBody = { detail: string; existing_type: "paper" | "suggestion"; existing_id: string };

export function duplicateOf(err: unknown): DuplicateBody | null {
  const body = (err as { status?: number; body?: unknown })?.body;
  if ((err as { status?: number })?.status === 409 && body && typeof body === "object" && "existing_id" in body) {
    return body as DuplicateBody;
  }
  return null;
}

// ---------------------------------------------------------------- query keys

const base = (slug: string) => `/projects/${slug}`;

export const litKeys = {
  all: (slug: string) => ["project", slug, "lit"] as const,
  papers: (slug: string, params: object) => ["project", slug, "lit", "papers", params] as const,
  paper: (slug: string, id: string) => ["project", slug, "lit", "paper", id] as const,
  facets: (slug: string) => ["project", slug, "lit", "facets"] as const,
  suggestions: (slug: string, params: object) => ["project", slug, "lit", "suggestions", params] as const,
  radar: (slug: string) => ["project", slug, "lit", "radar"] as const,
  radarStatus: (slug: string) => ["project", slug, "lit", "radar-status"] as const,
};

function useInvalidateLit(slug: string) {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: litKeys.all(slug) });
    qc.invalidateQueries({ queryKey: ["project", slug, "events"] });
    qc.invalidateQueries({ queryKey: ["project", slug, "overview"] });
  };
}

// ---------------------------------------------------------------- papers

export type PaperListParams = { q?: string; tag?: string; status?: string; sort?: "new" | "updated" | "title" | "year"; limit?: number; offset?: number };

export function usePapers(slug: string, params: PaperListParams) {
  return useQuery({
    queryKey: litKeys.papers(slug, params),
    queryFn: () => api.get<Page<Paper>>(`${base(slug)}/papers`, params),
    enabled: !!slug,
    placeholderData: keepPreviousData,
  });
}

export function usePaperFacets(slug: string) {
  return useQuery({
    queryKey: litKeys.facets(slug),
    queryFn: () => api.get<Facets>(`${base(slug)}/papers/facets`),
    enabled: !!slug,
  });
}

export function usePaper(slug: string, id: string) {
  return useQuery({
    queryKey: litKeys.paper(slug, id),
    queryFn: () => api.get<PaperDetail>(`${base(slug)}/papers/${id}`),
    enabled: !!slug && !!id,
    retry: (count, err) => (err as { status?: number })?.status !== 404 && count < 2,
  });
}

export function lookupPaper(slug: string, q: string) {
  return api.get<LookupResult>(`${base(slug)}/papers/lookup`, { q });
}

export function useAddPaper(slug: string) {
  const invalidate = useInvalidateLit(slug);
  return useMutation({
    mutationFn: (body: PaperInput) => api.post<Paper>(`${base(slug)}/papers`, body),
    onSuccess: invalidate,
  });
}

export function useUpdatePaper(slug: string, id: string) {
  const qc = useQueryClient();
  const invalidate = useInvalidateLit(slug);
  return useMutation({
    mutationFn: (body: PaperPatch) => api.patch<Paper>(`${base(slug)}/papers/${id}`, body),
    onSuccess: (paper) => {
      qc.setQueryData<PaperDetail>(litKeys.paper(slug, id), (old) => (old ? { ...old, ...paper } : old));
      invalidate();
    },
  });
}

export function useDeletePaper(slug: string) {
  const invalidate = useInvalidateLit(slug);
  return useMutation({
    mutationFn: (id: string) => api.del(`${base(slug)}/papers/${id}`),
    onSuccess: invalidate,
  });
}

// ---------------------------------------------------------------- suggestions

export type SuggestionListParams = {
  status?: SuggestionStatus | "all";
  source?: SuggestionSource;
  radar_query_id?: string;
  q?: string;
  sort?: "score" | "new";
  limit?: number;
  offset?: number;
};

export function useSuggestions(slug: string, params: SuggestionListParams) {
  return useQuery({
    queryKey: litKeys.suggestions(slug, params),
    queryFn: () => api.get<Page<Suggestion>>(`${base(slug)}/suggestions`, params),
    enabled: !!slug,
    placeholderData: keepPreviousData,
  });
}

export function useSuggestPaper(slug: string) {
  const invalidate = useInvalidateLit(slug);
  return useMutation({
    mutationFn: (body: PaperInput & { reason?: string; score?: number | null }) => api.post<Suggestion>(`${base(slug)}/suggestions`, body),
    onSuccess: invalidate,
  });
}

export function useAcceptSuggestion(slug: string) {
  const invalidate = useInvalidateLit(slug);
  return useMutation({
    mutationFn: ({ id, ...body }: { id: string; tags?: string[]; status?: PaperStatus; why?: string; note?: string }) =>
      api.post<{ suggestion: Suggestion; paper: Paper; created: boolean }>(`${base(slug)}/suggestions/${id}/accept`, body),
    onSuccess: invalidate,
  });
}

export function useRejectSuggestion(slug: string) {
  const invalidate = useInvalidateLit(slug);
  return useMutation({
    mutationFn: ({ id, reason }: { id: string; reason: string }) => api.post<Suggestion>(`${base(slug)}/suggestions/${id}/reject`, { reason }),
    onSuccess: invalidate,
  });
}

export function useReopenSuggestion(slug: string) {
  const invalidate = useInvalidateLit(slug);
  return useMutation({
    mutationFn: (id: string) => api.post<Suggestion>(`${base(slug)}/suggestions/${id}/reopen`),
    onSuccess: invalidate,
  });
}

// ---------------------------------------------------------------- radar

export function useRadarQueries(slug: string) {
  return useQuery({
    queryKey: litKeys.radar(slug),
    queryFn: () => api.get<Page<RadarQuery>>(`${base(slug)}/radar`),
    enabled: !!slug,
  });
}

export function useRadarStatus(slug: string) {
  return useQuery({
    queryKey: litKeys.radarStatus(slug),
    queryFn: () => api.get<{ scheduler_enabled: boolean; sources: RadarSource[] }>(`${base(slug)}/radar/status`),
    enabled: !!slug,
    staleTime: 5 * 60_000,
  });
}

export type RadarInput = { query: string; sources: RadarSource[]; active?: boolean; interval_days: number };

export function useCreateRadar(slug: string) {
  const invalidate = useInvalidateLit(slug);
  return useMutation({
    mutationFn: (body: RadarInput) => api.post<RadarQuery>(`${base(slug)}/radar`, body),
    onSuccess: invalidate,
  });
}

export function useUpdateRadar(slug: string) {
  const invalidate = useInvalidateLit(slug);
  return useMutation({
    mutationFn: ({ id, ...body }: Partial<RadarInput> & { id: string }) => api.patch<RadarQuery>(`${base(slug)}/radar/${id}`, body),
    onSuccess: invalidate,
  });
}

export function useDeleteRadar(slug: string) {
  const invalidate = useInvalidateLit(slug);
  return useMutation({
    mutationFn: (id: string) => api.del(`${base(slug)}/radar/${id}`),
    onSuccess: invalidate,
  });
}

export function useRunRadar(slug: string) {
  const invalidate = useInvalidateLit(slug);
  return useMutation({
    mutationFn: (id: string) => api.post<RadarRun>(`${base(slug)}/radar/${id}/run`),
    onSuccess: invalidate,
  });
}

// ---------------------------------------------------------------- helpers

/** "Ada Example, Ben Sample et al." */
export function shortAuthors(authors: string[], max = 3): string {
  if (!authors?.length) return "";
  if (authors.length <= max) return authors.join(", ");
  return `${authors.slice(0, max).join(", ")} et al.`;
}

/** Best outside link for a paper: url, else arXiv, else DOI. */
export function paperLink(p: Pick<PaperFields, "url" | "arxiv_id" | "doi">): string {
  if (p.url) return p.url;
  if (p.arxiv_id) return `https://arxiv.org/abs/${p.arxiv_id}`;
  if (p.doi) return `https://doi.org/${p.doi}`;
  return "";
}

/** Markdown -> short plain text for previews ("**a** [[run:x|b]]" -> "a b"). */
export function plainText(md: string): string {
  return md
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/\[\[([^\]|]+?)(?:\|([^\]]+))?\]\]/g, (_m, t: string, label?: string) => label ?? t.replace(/^[a-z]+:/, ""))
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/[*_`~>#]+/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

/** "snow, ML ,  ice" -> ["snow", "ml", "ice"] */
export function parseTags(text: string): string[] {
  const out: string[] = [];
  for (const raw of text.split(/[,\n]/)) {
    const t = raw.trim().replace(/^#/, "").toLowerCase();
    if (t && !out.includes(t)) out.push(t);
  }
  return out;
}
