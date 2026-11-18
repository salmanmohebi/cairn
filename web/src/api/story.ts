/**
 * API calls of module M (SPEC-V2 M): the project story.
 *
 *   level 1  useStory(slug)                the path of stages
 *   level 2  useStoryStage(slug, stage)    chapters + automatic groups of one stage
 *   level 3  useStoryGroup(slug, key)      items of a chapter ("3") or group ("unsorted:eval:2026-10")
 *   chapters useChapters, useCreateChapter, useUpdateChapter, useDeleteChapter
 *   curate   useAssignToChapter, useChapterSuggestions, useAcceptSuggestions, useItemChapters
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type { ActorRef, Stage } from "./core";

// ---------------------------------------------------------------- types

/** The stages on the story path, in order ("other" shows only when it has items). */
export const PATH_STAGES = ["data", "design", "code", "train", "eval", "write", "submit", "review", "release"] as const;
export const CHAPTER_STATUSES = ["planned", "active", "done"] as const;
export type ChapterStatus = (typeof CHAPTER_STATUSES)[number];
export type StageStatus = "not_started" | "active" | "done";

/** Item types that can be part of a chapter. */
export const STORY_ITEM_TYPES = ["step", "run", "finding", "decision", "issue", "meeting", "task", "idea", "doc", "submission"] as const;
export type StoryItemType = (typeof STORY_ITEM_TYPES)[number];

export type StoryCounts = { by_type: Partial<Record<StoryItemType, number>>; open_issues: number; total: number };

export type StoryItem = {
  type: StoryItemType;
  id: string;
  ref: string;
  title: string;
  url: string;
  status: string | null;
  stage: string;
  when: string;
  day: string;
  number: number | null;
  /** decisions, results, issues, meetings, submissions: highlighted rows */
  key: boolean;
  open: boolean;
  created_by: ActorRef;
};

/** A chapter card (kind "chapter") or an automatic group of items without a chapter (kind "unsorted"). */
export type StoryGroup = {
  kind: "chapter" | "unsorted";
  key: string;
  id: string | null;
  number: number | null;
  title: string;
  stage: string;
  status: ChapterStatus | "unsorted";
  summary: string;
  abstract: string;
  start_date: string | null;
  end_date: string | null;
  position: number | null;
  counts: StoryCounts;
  key_items: StoryItem[];
  url: string;
};

export type StoryStage = {
  stage: string;
  status: StageStatus;
  abstract: string;
  /** true when the abstract was made from the counts (no chapter summary) */
  abstract_auto: boolean;
  start_date: string | null;
  end_date: string | null;
  last_activity: string | null;
  here: boolean;
  counts: StoryCounts;
  chapters: number;
  unsorted: number;
};

export type Story = {
  stages: StoryStage[];
  here: string | null;
  chapters: number;
  unsorted: number;
  counts: StoryCounts;
  start_date: string | null;
  end_date: string | null;
};

export type StageView = { stage: StoryStage; chapters: StoryGroup[]; unsorted: StoryGroup[] };
export type GroupView = { group: StoryGroup; items: StoryItem[] };

export type Chapter = {
  id: string;
  project_id: string;
  number: number;
  title: string;
  stage: Stage | null;
  summary: string;
  status: ChapterStatus;
  start_date: string | null;
  end_date: string | null;
  position: number;
  created_at: string;
  updated_at: string;
  created_by: ActorRef;
  url: string;
  item_count: number;
};

export type ChapterRef = { id: string; number: number; title: string; stage: string | null; status: ChapterStatus; url: string };

export type ItemChapters = { type: string; id: string; in_story: boolean; chapters: ChapterRef[]; stage: string | null };

export type ChapterInput = {
  title: string;
  stage?: Stage | null;
  summary?: string;
  status?: ChapterStatus;
  start_date?: string | null;
  end_date?: string | null;
  position?: number;
  /** refs like "step:<id>" */
  items?: string[];
};

export type AssignResult = { chapter: ChapterRef | null; assigned: number; moved: number; unchanged: number };

export type ChapterSuggestion = {
  key: string;
  title: string;
  stage: string;
  summary: string;
  status: ChapterStatus;
  start_date: string;
  end_date: string;
  counts: StoryCounts;
  refs: string[];
  key_items: StoryItem[];
};

// ---------------------------------------------------------------- labels

const WORDS: Record<StoryItemType, [string, string]> = {
  step: ["step", "steps"],
  run: ["run", "runs"],
  finding: ["result", "results"],
  decision: ["decision", "decisions"],
  issue: ["issue", "issues"],
  meeting: ["meeting", "meetings"],
  task: ["task", "tasks"],
  idea: ["idea", "ideas"],
  doc: ["doc", "docs"],
  submission: ["submission", "submissions"],
};

/** "3 steps", "1 result" */
export function plural(type: StoryItemType, n: number): string {
  const [one, many] = WORDS[type] ?? [type, `${type}s`];
  return `${n} ${n === 1 ? one : many}`;
}

/** "4 steps · 1 decision · 1 open issue" (at most `max` parts). */
export function countsLine(c: StoryCounts, max = 4): string {
  const parts = STORY_ITEM_TYPES.filter((t) => t !== "issue" && c.by_type[t]).map((t) => plural(t, c.by_type[t] ?? 0));
  if (c.open_issues) parts.push(`${c.open_issues} open ${c.open_issues === 1 ? "issue" : "issues"}`);
  else if (c.by_type.issue) parts.push(plural("issue", c.by_type.issue));
  return parts.slice(0, max).join(" · ");
}

export const STAGE_STATUS_LABEL: Record<StageStatus, string> = { not_started: "not started", active: "active", done: "done" };

// ---------------------------------------------------------------- query keys

const root = (slug: string) => ["project", slug, "story"] as const;
export const storyKeys = {
  root,
  path: (slug: string) => [...root(slug), "path"] as const,
  stage: (slug: string, stage: string) => [...root(slug), "stage", stage] as const,
  group: (slug: string, key: string) => [...root(slug), "group", key] as const,
  chapters: (slug: string) => [...root(slug), "chapters"] as const,
  item: (slug: string, type: string, id: string) => [...root(slug), "item", type, id] as const,
  suggestions: (slug: string) => [...root(slug), "suggestions"] as const,
};

// ---------------------------------------------------------------- reads

export function useStory(slug: string) {
  return useQuery({
    queryKey: storyKeys.path(slug),
    queryFn: () => api.get<Story>(`/projects/${slug}/story`),
    enabled: !!slug,
  });
}

export function useStoryStage(slug: string, stage: string | null) {
  return useQuery({
    queryKey: storyKeys.stage(slug, stage ?? ""),
    queryFn: () => api.get<StageView>(`/projects/${slug}/story/stages/${stage}`),
    enabled: !!slug && !!stage,
    placeholderData: keepPreviousData,
  });
}

export function useStoryGroup(slug: string, key: string | null) {
  return useQuery({
    queryKey: storyKeys.group(slug, key ?? ""),
    queryFn: () => api.get<GroupView>(`/projects/${slug}/story/groups/${encodeURIComponent(key ?? "")}`),
    enabled: !!slug && !!key,
    retry: false,
  });
}

export function useChapters(slug: string, enabled = true) {
  return useQuery({
    queryKey: storyKeys.chapters(slug),
    queryFn: () => api.get<Chapter[]>(`/projects/${slug}/story/chapters`),
    enabled: !!slug && enabled,
    staleTime: 15_000,
  });
}

/** The chapters an entity is part of (ChapterChip). `in_story` is false for types that cannot be in a chapter. */
export function useItemChapters(slug: string, type: string, id: string, enabled = true) {
  return useQuery({
    queryKey: storyKeys.item(slug, type, id),
    queryFn: () => api.get<ItemChapters>(`/projects/${slug}/story/item`, { type, id }),
    enabled: !!slug && !!type && !!id && enabled,
    retry: false,
    staleTime: 30_000,
  });
}

export function useChapterSuggestions(slug: string, enabled: boolean) {
  return useQuery({
    queryKey: storyKeys.suggestions(slug),
    queryFn: () => api.get<ChapterSuggestion[]>(`/projects/${slug}/story/suggestions`),
    enabled: !!slug && enabled,
  });
}

// ---------------------------------------------------------------- writes

function useStoryMutation<TVars, TOut>(slug: string, fn: (vars: TVars) => Promise<TOut>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: root(slug) });
      // part_of links show in LinksPanel and on the timeline
      qc.invalidateQueries({ queryKey: ["project", slug, "links"] });
    },
  });
}

export function useCreateChapter(slug: string) {
  return useStoryMutation(slug, (body: ChapterInput) => api.post<Chapter>(`/projects/${slug}/story/chapters`, body));
}

export function useUpdateChapter(slug: string) {
  return useStoryMutation(slug, ({ key, ...body }: Partial<ChapterInput> & { key: string | number }) =>
    api.patch<Chapter>(`/projects/${slug}/story/chapters/${key}`, body),
  );
}

export function useDeleteChapter(slug: string) {
  return useStoryMutation(slug, (key: string | number) => api.del(`/projects/${slug}/story/chapters/${key}`));
}

/** Put items in a chapter (chapter = number or id), or take them out of every chapter (chapter = null). */
export function useAssignToChapter(slug: string) {
  return useStoryMutation(slug, (body: { refs: string[]; chapter: string | null }) => api.post<AssignResult>(`/projects/${slug}/story/assign`, body));
}

export function useAcceptSuggestions(slug: string) {
  return useStoryMutation(slug, (keys: string[]) => api.post<Chapter[]>(`/projects/${slug}/story/suggestions/accept`, { keys }));
}
