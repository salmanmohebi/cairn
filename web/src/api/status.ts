/**
 * API calls of module P (SPEC-V2 P): the Status page curation (status.md: pins, hidden items,
 * section text, metric settings) and presentations (Marp Markdown decks in presentations/).
 * Backend: cairn/api/status.py and cairn/api/presentations.py (services in cairn/status.py and
 * cairn/presentations.py). The deck text itself is read and saved with the Files API.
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

const statusKey = (slug: string) => ["project", slug, "status"] as const;

export function useStatus(slug: string, enabled = true) {
  return useQuery({ queryKey: statusKey(slug), queryFn: () => api.get<ProjectStatus>(`/projects/${slug}/status`), enabled: !!slug && enabled });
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

/** Change the text of one section (`## Summary`, `## Data now`, ...) in status.md. */
export function useStatusText(slug: string) {
  const qc = useQueryClient();
  return useMutation(statusWrite<{ section: "summary" | StatusSectionKey; text: string }>(qc, slug, (body) => api.put<ProjectStatus>(`/projects/${slug}/status/text`, body)));
}


