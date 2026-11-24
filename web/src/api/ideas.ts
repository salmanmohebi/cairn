/**
 * Module I (ideas & brainstorm): typed API calls and React Query hooks for ideas, votes, boards, notes.
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type { EntityBase, EntityInfo, Page, Stage, UserRef } from "./core";

// ---------------------------------------------------------------- ideas: types

export const IDEA_STATUSES = ["raw", "discussing", "planned", "testing", "validated", "rejected", "parked"] as const;
export type IdeaStatus = (typeof IDEA_STATUSES)[number];
export const IDEA_STATUS_LABELS: Record<IdeaStatus, string> = {
  raw: "Raw",
  discussing: "Discussing",
  planned: "Planned",
  testing: "Testing",
  validated: "Validated",
  rejected: "Rejected",
  parked: "Parked",
};
export const IDEA_STATUS_HELP: Record<IdeaStatus, string> = {
  raw: "Just written down.",
  discussing: "The team is talking about it.",
  planned: "We agreed to try it.",
  testing: "A task or run is testing it now.",
  validated: "The evidence supports it.",
  rejected: "The evidence does not support it, or we decided against it.",
  parked: "Not now. Maybe later.",
};
/** The usual next steps from each status (the API allows any change). */
export const IDEA_NEXT: Record<IdeaStatus, IdeaStatus[]> = {
  raw: ["discussing", "planned", "parked"],
  discussing: ["planned", "parked", "rejected"],
  planned: ["testing", "parked"],
  testing: ["validated", "rejected"],
  validated: [],
  rejected: ["discussing"],
  parked: ["discussing"],
};

export type Effort = "s" | "m" | "l";
export type Risk = "low" | "medium" | "high";
export const EFFORT_LABELS: Record<Effort, string> = { s: "Small", m: "Medium", l: "Large" };
export const RISK_LABELS: Record<Risk, string> = { low: "Low", medium: "Medium", high: "High" };
export type IdeaSource = "web" | "meeting" | "agent" | "brainstorm";

export type IdeaRef = { id: string; number: number; title: string; status: IdeaStatus; score: number };

export type Idea = EntityBase & {
  number: number;
  title: string;
  body: string;
  motivation: string;
  hypothesis: string;
  expected_outcome: string;
  effort: Effort | null;
  risk: Risk | null;
  status: IdeaStatus;
  owner_user_id: string | null;
  owner: UserRef | null;
  tags: string[];
  score: number;
  up: number;
  down: number;
  my_vote: -1 | 0 | 1;
  parent_idea_id: string | null;
  parent: IdeaRef | null;
  source: IdeaSource;
  source_meeting_id: string | null;
  sub_idea_count: number;
  comment_count: number;
  evidence_count: number;
};

export type EvidenceItem = {
  link_id: string;
  rel: "evidence" | "relates";
  direction: "out" | "in";
  note: string;
  entity: EntityInfo;
  /** evidence links: the stance (explicit, else from the result's outcome) */
  stance?: "supports" | "opposes" | "informs" | null;
  stance_explicit?: boolean;
  /** an agent made the link and no person confirmed it yet */
  unconfirmed?: boolean;
};
export type SourceNote = { board_id: string; board_title: string; note_id: string; text: string; votes: number };
export type IdeaDetail = Idea & { sub_ideas: IdeaRef[]; evidence: EvidenceItem[]; source_notes: SourceNote[] };

export type IdeaInput = {
  title: string;
  body?: string;
  motivation?: string;
  hypothesis?: string;
  expected_outcome?: string;
  effort?: Effort | null;
  risk?: Risk | null;
  status?: IdeaStatus;
  owner_user_id?: string | null;
  tags?: string[];
  parent?: string | null;
};
export type IdeaPatch = Partial<IdeaInput>;

export type IdeaSort = "score" | "new" | "old" | "status" | "updated" | "title";
export type IdeaFilters = { status?: string; tag?: string; owner?: string; parent?: string; source?: string; q?: string; sort?: IdeaSort; limit?: number; offset?: number };

export type IdeaTestInput = {
  kind: "task" | "run";
  title?: string;
  body?: string;
  priority?: "low" | "normal" | "high";
  stage?: Stage | null;
  assignee_user_id?: string | null;
  group?: string;
  move_to_testing?: boolean;
};
export type IdeaTestResult = { idea: Idea; created: EntityInfo };

// ---------------------------------------------------------------- ideas: hooks

const ideasKey = (slug: string) => ["project", slug, "ideas"] as const;

export function useIdeas(slug: string, filters: IdeaFilters) {
  return useQuery({
    queryKey: [...ideasKey(slug), "list", filters],
    queryFn: () => api.get<Page<Idea>>(`/projects/${slug}/ideas`, { limit: 200, ...filters }),
    enabled: !!slug,
    placeholderData: keepPreviousData,
  });
}

export function useIdea(slug: string, key: string | undefined) {
  return useQuery({
    queryKey: [...ideasKey(slug), "one", key ?? ""],
    queryFn: () => api.get<IdeaDetail>(`/projects/${slug}/ideas/${key}`),
    enabled: !!slug && !!key,
    retry: (n, err) => n < 2 && !(err && typeof err === "object" && "status" in err && (err as { status: number }).status === 404),
  });
}

function useInvalidateIdeas(slug: string) {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: ideasKey(slug) });
    qc.invalidateQueries({ queryKey: ["project", slug, "links"] });
    qc.invalidateQueries({ queryKey: ["project", slug, "events"] });
  };
}

export function useCreateIdea(slug: string) {
  const done = useInvalidateIdeas(slug);
  return useMutation({
    mutationFn: (body: IdeaInput) => api.post<Idea>(`/projects/${slug}/ideas`, body),
    onSuccess: done,
  });
}

export function useUpdateIdea(slug: string, key: string) {
  const qc = useQueryClient();
  const done = useInvalidateIdeas(slug);
  return useMutation({
    mutationFn: (patch: IdeaPatch) => api.patch<IdeaDetail>(`/projects/${slug}/ideas/${key}`, patch),
    onSuccess: (data) => {
      qc.setQueryData([...ideasKey(slug), "one", key], data);
      done();
    },
  });
}

export function useDeleteIdea(slug: string) {
  const done = useInvalidateIdeas(slug);
  return useMutation({
    mutationFn: (key: string) => api.del(`/projects/${slug}/ideas/${key}`),
    onSuccess: done,
  });
}

/** Up/down vote. Updates lists and the idea page at once (optimistic), then refetches. */
export function useVoteIdea(slug: string) {
  const qc = useQueryClient();
  const done = useInvalidateIdeas(slug);
  return useMutation({
    mutationFn: ({ number, value }: { number: number; value: -1 | 0 | 1 }) =>
      api.post<Idea>(`/projects/${slug}/ideas/${number}/vote`, { value }),
    onMutate: ({ number, value }) => {
      const patch = <T extends Idea>(i: T): T => {
        if (i.number !== number) return i;
        const score = i.score - i.my_vote + value;
        const up = i.up - (i.my_vote === 1 ? 1 : 0) + (value === 1 ? 1 : 0);
        const down = i.down - (i.my_vote === -1 ? 1 : 0) + (value === -1 ? 1 : 0);
        return { ...i, my_vote: value, score, up, down };
      };
      qc.setQueriesData<Page<Idea>>({ queryKey: [...ideasKey(slug), "list"] }, (old) => (old ? { ...old, items: old.items.map(patch) } : old));
      qc.setQueriesData<IdeaDetail>({ queryKey: [...ideasKey(slug), "one"] }, (old) => (old ? patch(old) : old));
    },
    onSettled: done,
  });
}

export function useTestIdea(slug: string, key: string) {
  const done = useInvalidateIdeas(slug);
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: IdeaTestInput) => api.post<IdeaTestResult>(`/projects/${slug}/ideas/${key}/test`, body),
    onSuccess: () => {
      done();
      qc.invalidateQueries({ queryKey: ["project", slug, "tasks"] });
      qc.invalidateQueries({ queryKey: ["project", slug, "runs"] });
    },
  });
}

export function useAddEvidence(slug: string, key: string) {
  const qc = useQueryClient();
  const done = useInvalidateIdeas(slug);
  return useMutation({
    mutationFn: (body: { ref: string; rel?: "evidence" | "relates"; note?: string }) =>
      api.post<IdeaDetail>(`/projects/${slug}/ideas/${key}/evidence`, body),
    onSuccess: (data) => {
      qc.setQueryData([...ideasKey(slug), "one", key], data);
      done();
    },
  });
}
