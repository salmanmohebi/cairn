/**
 * API calls of module P (SPEC-V2 P): the Status page curation (status.md: pins, hidden items,
 * section text, metric settings) and presentations (Marp Markdown decks in presentations/).
 * Backend: cairn/api/status.py and cairn/api/presentations.py (services in cairn/status.py and
 * cairn/presentations.py). The deck text itself is read and saved with the Files API.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type QueryParams } from "./client";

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

export type StatusSection = {
  items: StatusItem[];
  /** the section has pins (status.md) */
  pinned: boolean;
  /** items behind "show old" / "show drafts" / "show failed" */
  hidden: number;
  text: string;
  /** automatic picks not shown (over the limit, or folded away by pins) */
  more?: number;
  /** `auto: fill` in status.md: pins first, then automatic picks up to the limit */
  auto_fill?: boolean;
  limit?: number;
  /** "type:id" of items hidden from the automatic picks */
  hidden_refs?: string[];
};

export type ModelGroup = {
  group: string;
  best: StatusItem | null;
  baseline: StatusItem | null;
  metrics: { name: string; best: number | null; baseline: number | null }[];
  runs: number;
  /** the metric of this group (the chosen one, or the group's own) */
  metric?: string | null;
  goal?: "min" | "max" | "zero" | string;
  /** best vs baseline on the metric, in % */
  delta_pct?: number | null;
  better?: boolean | null;
  counts?: Record<string, number>;
  /** the best run was picked by hand */
  pinned?: boolean;
  /** the baseline was picked by hand */
  baseline_pinned?: boolean;
  /** false: an automatic pick that is not named "baseline" (shown as "compared to") */
  baseline_named?: boolean;
  last_activity?: string | null;
};

export type ModelsSection = {
  metric: string | null;
  goal: string;
  groups: ModelGroup[];
  pinned: StatusItem[];
  hidden: number;
  text: string;
  /** the direction (lower/higher is better) is a guess from the metric name */
  goal_guessed?: boolean;
  metric_from_file?: boolean;
  /** all metric names, most common first */
  metrics?: string[];
  more?: number;
};

export type ProjectStatus = {
  project: string;
  goal: string;
  /** `## Summary` in status.md */
  summary?: string;
  summary_updated?: string | null;
  changes_since?: number;
  /** the summary is old and much changed since */
  stale?: boolean;
  data: StatusSection;
  models: ModelsSection;
  results: StatusSection;
  decisions: StatusSection;
  questions: StatusSection;
  next_steps: StatusSection;
  papers: StatusSection;
  /** the curation file in the project folder (status.md) */
  file: string;
  file_exists?: boolean;
  can_edit: boolean;
  /** status.md could not be read (bad YAML); the page still works */
  problem?: string | null;
};

export type StatusSectionKey = "data" | "models" | "results" | "decisions" | "questions" | "next_steps" | "papers";

export type DeckStatus = "draft" | "ready" | "presented";
export type Deck = { path: string; title: string; slides: number; url: string; status?: DeckStatus; date?: string | null; event?: string; updated?: string | null };
export type Talk = { date: string; by: string; commit: string; event: string };
export type LintItem = { slide: number | null; level: "warn" | "info"; message: string };
export type DeckInfo = Deck & {
  owner: string;
  duration: number | null;
  freeze: boolean;
  theme: string;
  presented: Talk[];
  sources: string[];
  blocks: number;
  warnings: LintItem[];
  /** image path as written in the deck -> URL in the app */
  images: Record<string, string>;
};

/** Item types that can be pinned to the Status page, and the Status section they go to. */
export const PIN_TYPES: Record<string, StatusSectionKey> = {
  dataset: "data",
  run: "models",
  finding: "results",
  decision: "decisions",
  thread: "questions",
  issue: "questions",
  task: "next_steps",
  idea: "next_steps",
  submission: "papers",
};

/** Item types that can become a slide (the "Add to presentation" button). */
export const SLIDE_TYPES = new Set(["finding", "run", "dataset", "decision", "chapter", "submission", "issue", "idea", "paper", "thread", "doc"]);

const statusKey = (slug: string) => ["project", slug, "status"] as const;
const decksKey = (slug: string) => ["project", slug, "presentations"] as const;

export function useStatus(slug: string, enabled = true) {
  return useQuery({ queryKey: statusKey(slug), queryFn: () => api.get<ProjectStatus>(`/projects/${slug}/status`), enabled: !!slug && enabled });
}

/** GET /status with the page toggles (old datasets, draft results, failed runs, a metric, no limits). */
export type StatusParams = { old?: boolean; drafts?: boolean; failed?: boolean; metric?: string; full?: boolean };

export function useStatusView(slug: string, params: StatusParams) {
  const clean = Object.fromEntries(Object.entries(params).filter(([, v]) => v !== undefined && v !== false && v !== ""));
  return useQuery({
    queryKey: [...statusKey(slug), clean],
    queryFn: () => api.get<ProjectStatus>(`/projects/${slug}/status`, clean as QueryParams),
    enabled: !!slug,
    placeholderData: (prev) => prev,
  });
}

/** After a status.md change: show the new data everywhere (all toggle variants). */
function statusWrite<T>(qc: ReturnType<typeof useQueryClient>, slug: string, fn: (body: T) => Promise<ProjectStatus>) {
  return {
    mutationFn: fn,
    onSuccess: (data: ProjectStatus) => {
      qc.setQueryData(statusKey(slug), data);
      qc.invalidateQueries({ queryKey: statusKey(slug) });
      qc.invalidateQueries({ queryKey: ["files", slug] });
    },
  };
}

export function usePin(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { ref: string; pinned: boolean }) => api.post<ProjectStatus>(`/projects/${slug}/status/pins`, body),
    onSuccess: (data) => {
      qc.setQueryData(statusKey(slug), data);
      qc.invalidateQueries({ queryKey: statusKey(slug) });
      qc.invalidateQueries({ queryKey: ["files", slug] });
    },
  });
}

/** Hide an item from the automatic picks (or show it again). */
export function useHide(slug: string) {
  const qc = useQueryClient();
  return useMutation(statusWrite<{ ref: string; hidden: boolean }>(qc, slug, (body) => api.post<ProjectStatus>(`/projects/${slug}/status/hide`, body)));
}

/** Change the text of one section (`## Summary`, `## Data now`, ...) in status.md. */
export function useStatusText(slug: string) {
  const qc = useQueryClient();
  return useMutation(statusWrite<{ section: "summary" | StatusSectionKey; text: string }>(qc, slug, (body) => api.put<ProjectStatus>(`/projects/${slug}/status/text`, body)));
}

export type StatusConfig = { metric?: string; goal?: "min" | "max" | "zero" | ""; section?: StatusSectionKey; auto_fill?: boolean; group?: string; baseline?: string; best?: string };

/** Status settings in status.md: metric and direction, baseline/best per group, `auto: fill`. */
export function useStatusConfig(slug: string) {
  const qc = useQueryClient();
  return useMutation(statusWrite<StatusConfig>(qc, slug, (body) => api.patch<ProjectStatus>(`/projects/${slug}/status/config`, body)));
}

/** A dated, frozen copy of the status as a doc (docs/status-YYYY-MM-DD.md). */
export function useStatusSnapshot(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<{ path: string; url: string | null }>(`/projects/${slug}/status/snapshot`, {}),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["files", slug] });
      qc.invalidateQueries({ queryKey: ["project", slug, "docs"] });
    },
  });
}

export function useDecks(slug: string, enabled = true) {
  return useQuery({ queryKey: decksKey(slug), queryFn: () => api.get<Deck[]>(`/projects/${slug}/presentations`), enabled: !!slug && enabled });
}

export function useMakeDeck(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { title: string; source: "status" | "refs" | "empty"; refs?: string[]; event?: string; duration?: number }) => api.post<Deck>(`/projects/${slug}/presentations`, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: decksKey(slug) });
      qc.invalidateQueries({ queryKey: ["files", slug] });
    },
  });
}

export function useAddSlide(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { deck: string; ref?: string; markdown?: string; figure?: string; after?: number }) => api.post<Deck>(`/projects/${slug}/presentations/slides`, body),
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
  status: "same" | "update" | "edited" | "take" | "keep" | "pinned" | "gone";
  old: string;
  new: string | null;
  slide?: number | null;
};
export type RefreshResult = { path: string; blocks: BlockChange[]; diff: string; written: boolean; frozen?: boolean; warnings?: string[] };

/** "Refresh from data" of a deck: dry_run=true shows the changes, dry_run=false writes them (one commit). */
export function useRefreshDeck(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { deck: string; dry_run: boolean; take?: string[]; keep?: string[] }) => api.post<RefreshResult>(`/projects/${slug}/presentations/refresh`, body),
    onSuccess: (data) => {
      if (!data.written) return;
      qc.invalidateQueries({ queryKey: decksKey(slug) });
      qc.invalidateQueries({ queryKey: ["files", slug] });
    },
  });
}

const deckKey = (slug: string, name: string) => ["project", slug, "presentations", name] as const;

/** Title, status, talk history, problems to fix and image URLs of one deck. */
export function useDeckInfo(slug: string, name: string) {
  return useQuery({ queryKey: deckKey(slug, name), queryFn: () => api.get<DeckInfo>(`/projects/${slug}/presentations/${encodeURIComponent(name)}`), enabled: !!slug && !!name, retry: false });
}

function deckWrite(qc: ReturnType<typeof useQueryClient>, slug: string) {
  qc.invalidateQueries({ queryKey: decksKey(slug) });
  qc.invalidateQueries({ queryKey: ["files", slug] });
}

export function useDeckMeta(slug: string, name: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { status?: DeckStatus; freeze?: boolean; duration?: number; event?: string; date?: string; title?: string }) =>
      api.patch<DeckInfo>(`/projects/${slug}/presentations/${encodeURIComponent(name)}`, body),
    onSuccess: (data) => {
      qc.setQueryData(deckKey(slug, name), data);
      deckWrite(qc, slug);
    },
  });
}

/** Talk history: add {date, by, commit} to `presented:` and set the status to presented. */
export function useMarkPresented(slug: string, name: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { event?: string }) => api.post<DeckInfo>(`/projects/${slug}/presentations/${encodeURIComponent(name)}/presented`, body),
    onSuccess: (data) => {
      qc.setQueryData(deckKey(slug, name), data);
      deckWrite(qc, slug);
    },
  });
}

export function useDuplicateDeck(slug: string, name: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { title?: string }) => api.post<Deck>(`/projects/${slug}/presentations/${encodeURIComponent(name)}/duplicate`, body),
    onSuccess: () => deckWrite(qc, slug),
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
