/**
 * Graph design, Phase 2 (lane B): loose ends, suspect items and For and against.
 * Backend: src/cairn/api/loose_ends.py (GET /loose-ends, POST /loose-ends/ignore, GET /suspect,
 * GET /for-against). Agents get the same loose ends with MCP `gaps(project)`.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/api/client";

export type LooseEndRule =
  | "agent_unchecked"
  | "result_no_evidence"
  | "result_one_run"
  | "decision_no_evidence"
  | "idea_untested"
  | "question_open"
  | "run_orphan"
  | "dataset_unused";

export type LooseEndAction = {
  kind: "link_evidence" | "plan_run" | "open";
  label: string;
  url: string;
  /** a write the page can make directly: POST /projects/<slug><path> with body */
  api?: { method: "POST"; path: string; body: Record<string, unknown> } | null;
};

export type LooseEnd = {
  rule: LooseEndRule;
  /** "type:id" */
  ref: string;
  /** what people type: "idea:3" */
  key: string;
  type: string;
  title: string;
  url: string;
  why: string;
  action: LooseEndAction;
  age_days: number;
};

export type LooseEnds = { items: LooseEnd[]; total: number; ignored: number };

export function useLooseEnds(slug: string, enabled = true) {
  return useQuery({
    queryKey: ["project", slug, "loose-ends"],
    queryFn: () => api.get<LooseEnds>(`/projects/${slug}/loose-ends`),
    enabled: !!slug && enabled,
    staleTime: 60_000,
  });
}

export function useIgnoreLooseEnd(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { rule: LooseEndRule; ref: string; undo?: boolean }) => api.post<{ ok: boolean; ignored: number }>(`/projects/${slug}/loose-ends/ignore`, body),
    onSettled: () => qc.invalidateQueries({ queryKey: ["project", slug, "loose-ends"] }),
  });
}

/** Run the row's own write (for example "Plan a run" on an idea) and return where it leads. */
export function useLooseEndAction(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (a: LooseEndAction) => {
      if (!a.api) return a.url;
      const out = await api.post<{ created?: { url?: string } }>(`/projects/${slug}${a.api.path}`, a.api.body);
      return out?.created?.url || a.url;
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["project", slug, "loose-ends"] });
      void qc.invalidateQueries({ queryKey: ["project", slug, "ideas"] });
    },
  });
}

/** "type:id" -> one plain line: why an item may be wrong (a problem upstream). */
export function useSuspect(slug: string, refs: string[] | null) {
  const key = refs === null ? null : [...new Set(refs)].sort();
  const { data } = useQuery({
    queryKey: ["project", slug, "suspect", key],
    queryFn: () => api.get<{ items: Record<string, string> }>(`/projects/${slug}/suspect`, key && key.length ? { refs: key.join(",") } : undefined),
    enabled: !!slug && (key === null || key.length > 0),
    staleTime: 60_000,
  });
  return data?.items ?? {};
}

export type ForAgainst = {
  supports: number;
  supports_checked: number;
  opposes: number;
  opposes_checked: number;
  informs: number;
  informs_checked: number;
  /** "3 support (2 checked) · 1 contradicts"; "" when nothing is linked */
  line: string;
  refs: Record<string, "supports" | "opposes" | "informs">;
};

/** For and against of ideas, questions and results ("idea:<id>", "finding:<id>"), one request. */
export function useForAgainst(slug: string, refs: string[]) {
  const key = [...new Set(refs)].sort();
  const { data } = useQuery({
    queryKey: ["project", slug, "for-against", key],
    queryFn: () => api.get<Record<string, ForAgainst>>(`/projects/${slug}/for-against`, { refs: key.join(",") }),
    enabled: !!slug && key.length > 0,
    staleTime: 30_000,
  });
  return data ?? {};
}
