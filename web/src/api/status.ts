/**
 * API calls of module P (SPEC-V2 P): the Status page curation (status.md pins) and presentations
 * (Marp Markdown decks in presentations/). Backend: cairn/api/status.py.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";

export type StatusItem = {
  type: string;
  id: string;
  title: string;
  url: string;
  status: string | null;
  number: number | null;
  stage: string | null;
  pinned: boolean;
  line: string;
  extra: Record<string, unknown>;
};

export type StatusSection = { items: StatusItem[]; pinned: boolean; hidden: number; text: string };

export type ModelGroup = {
  group: string;
  best: StatusItem | null;
  baseline: StatusItem | null;
  metrics: { name: string; best: number | null; baseline: number | null }[];
  runs: number;
};

export type ModelsSection = { metric: string | null; goal: string; groups: ModelGroup[]; pinned: StatusItem[]; hidden: number; text: string };

export type ProjectStatus = {
  project: string;
  goal: string;
  data: StatusSection;
  models: ModelsSection;
  results: StatusSection;
  decisions: StatusSection;
  questions: StatusSection;
  next_steps: StatusSection;
  papers: StatusSection;
  /** the curation file in the project folder (status.md) */
  file: string;
  can_edit: boolean;
};

export type Deck = { path: string; title: string; slides: number; url: string };

/** Item types that can be pinned to the Status page, and the Status section they go to. */
export const PIN_TYPES: Record<string, keyof Pick<ProjectStatus, "data" | "results" | "decisions"> | "models"> = {
  dataset: "data",
  run: "models",
  finding: "results",
  decision: "decisions",
};

/** Item types that can become a slide (the "Add to presentation" button). */
export const SLIDE_TYPES = new Set(["finding", "run", "dataset", "decision", "chapter"]);

const statusKey = (slug: string) => ["project", slug, "status"] as const;
const decksKey = (slug: string) => ["project", slug, "presentations"] as const;

export function useStatus(slug: string, enabled = true) {
  return useQuery({ queryKey: statusKey(slug), queryFn: () => api.get<ProjectStatus>(`/projects/${slug}/status`), enabled: !!slug && enabled });
}

export function usePin(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { ref: string; pinned: boolean }) => api.post<ProjectStatus>(`/projects/${slug}/status/pins`, body),
    onSuccess: (data) => {
      qc.setQueryData(statusKey(slug), data);
      qc.invalidateQueries({ queryKey: ["files", slug] });
    },
  });
}

export function useDecks(slug: string, enabled = true) {
  return useQuery({ queryKey: decksKey(slug), queryFn: () => api.get<Deck[]>(`/projects/${slug}/presentations`), enabled: !!slug && enabled });
}

export function useMakeDeck(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { title: string; source: "status" | "refs" | "empty"; refs?: string[] }) => api.post<Deck>(`/projects/${slug}/presentations`, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: decksKey(slug) });
      qc.invalidateQueries({ queryKey: ["files", slug] });
    },
  });
}

export function useAddSlide(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { deck: string; ref?: string; markdown?: string }) => api.post<Deck>(`/projects/${slug}/presentations/slides`, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: decksKey(slug) });
      qc.invalidateQueries({ queryKey: ["files", slug] });
    },
  });
}

/** One data block of a deck in a refresh (POST /presentations/refresh). */
export type BlockChange = {
  key: string;
  /** same: no change; update: new data, block not edited; edited: changed by a person (kept unless taken);
   * take: edited, but the new data is taken; gone: no data now (the block is kept) */
  status: "same" | "update" | "edited" | "take" | "gone";
  old: string;
  new: string | null;
};
export type RefreshResult = { path: string; blocks: BlockChange[]; diff: string; written: boolean };

/** "Refresh from data" of a deck: dry_run=true shows the changes, dry_run=false writes them (one commit). */
export function useRefreshDeck(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { deck: string; dry_run: boolean; take?: string[] }) => api.post<RefreshResult>(`/projects/${slug}/presentations/refresh`, body),
    onSuccess: (data) => {
      if (!data.written) return;
      qc.invalidateQueries({ queryKey: decksKey(slug) });
      qc.invalidateQueries({ queryKey: ["files", slug] });
    },
  });
}

/** The slides of a Marp deck: the body without front matter, split at `---` lines outside code. */
export function splitSlides(text: string): string[] {
  let body = text.replace(/\r\n/g, "\n");
  const fm = body.match(/^---\n[\s\S]*?\n---\n/);
  if (fm) body = body.slice(fm[0].length);
  const slides: string[] = [];
  let cur: string[] = [];
  let fence: string | null = null;
  for (const line of body.split("\n")) {
    const f = line.match(/^\s*(```+|~~~+)/);
    if (f) fence = fence === null ? f[1] : line.trim().startsWith(fence) ? null : fence;
    if (fence === null && /^---\s*$/.test(line)) {
      slides.push(cur.join("\n"));
      cur = [];
    } else cur.push(line);
  }
  slides.push(cur.join("\n"));
  return slides.map((s) => s.replace(/^\[\/\/\]: # \(cairn:[^)]*\)\s*$/gm, "").trim()).filter(Boolean);
}
