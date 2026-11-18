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

export type EvidenceItem = { link_id: string; rel: "evidence" | "relates"; direction: "out" | "in"; note: string; entity: EntityInfo };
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

export type IdeaStats = { by_status: Record<IdeaStatus, number>; total: number; tags: { tag: string; count: number }[] };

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

export function useIdeaStats(slug: string) {
  return useQuery({
    queryKey: [...ideasKey(slug), "stats"],
    queryFn: () => api.get<IdeaStats>(`/projects/${slug}/ideas/stats`),
    enabled: !!slug,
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

// ---------------------------------------------------------------- boards: types

export const BOARD_STATUSES = ["open", "voting", "closed"] as const;
export type BoardStatus = (typeof BOARD_STATUSES)[number];
export const BOARD_STATUS_LABELS: Record<BoardStatus, string> = { open: "Open for notes", voting: "Voting", closed: "Closed" };

export const NOTE_COLORS = ["yellow", "blue", "green", "pink", "purple", "orange", "gray"] as const;
export type NoteColor = (typeof NOTE_COLORS)[number];

export type Board = EntityBase & {
  title: string;
  prompt: string;
  status: BoardStatus;
  votes_per_person: number;
  closes_at: string | null;
  note_count: number;
  cluster_count: number;
  vote_count: number;
  promoted_count: number;
  last_activity_at: string | null;
};

export type BoardNote = EntityBase & {
  board_id: string;
  text: string;
  color: NoteColor;
  x: number;
  y: number;
  cluster: string;
  votes: number;
  voters: number;
  my_votes: number;
  promoted_idea_id: string | null;
  promoted_idea: IdeaRef | null;
};

export type Cluster = { name: string; note_count: number; votes: number; promoted_idea: IdeaRef | null };

export type BoardDetail = Board & {
  notes: BoardNote[];
  clusters: Cluster[];
  my_votes_used: number;
  my_votes_left: number;
  cursor: number;
};

export type BoardChanges = { cursor: number; changed: boolean; board: Board | null; notes: BoardNote[]; deleted: string[]; full: boolean };

export type BoardInput = { title: string; prompt?: string; status?: BoardStatus; votes_per_person?: number; closes_at?: string | null };
export type NoteInput = { text: string; color?: NoteColor; cluster?: string; x?: number; y?: number };
export type NotePatch = Partial<NoteInput>;

// ---------------------------------------------------------------- boards: hooks

const boardsKey = (slug: string) => ["project", slug, "boards"] as const;
export const boardKey = (slug: string, id: string) => [...boardsKey(slug), "one", id] as const;

export function useBoards(slug: string, params: { status?: string; q?: string } = {}) {
  return useQuery({
    queryKey: [...boardsKey(slug), "list", params],
    queryFn: () => api.get<Page<Board>>(`/projects/${slug}/boards`, { limit: 200, ...params }),
    enabled: !!slug,
    placeholderData: keepPreviousData,
  });
}

export function useBoard(slug: string, id: string | undefined) {
  return useQuery({
    queryKey: boardKey(slug, id ?? ""),
    queryFn: () => api.get<BoardDetail>(`/projects/${slug}/boards/${id}`),
    enabled: !!slug && !!id,
    retry: (n, err) => n < 2 && !(err && typeof err === "object" && "status" in err && (err as { status: number }).status === 404),
  });
}

export function fetchBoardChanges(slug: string, id: string, after: number, signal?: AbortSignal) {
  return api.get<BoardChanges>(`/projects/${slug}/boards/${id}/changes`, { after }, signal);
}

export function useCreateBoard(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: BoardInput) => api.post<Board>(`/projects/${slug}/boards`, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: boardsKey(slug) }),
  });
}

export function useDeleteBoard(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => api.del(`/projects/${slug}/boards/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: boardsKey(slug) }),
  });
}

/** Board writes that return the whole board put it straight into the cache. */
export function useBoardMutations(slug: string, id: string) {
  const qc = useQueryClient();
  const base = `/projects/${slug}/boards/${id}`;
  const key = boardKey(slug, id);
  const setBoard = (data: BoardDetail) => qc.setQueryData(key, data);
  const refetch = () => qc.invalidateQueries({ queryKey: key });
  const lists = () => qc.invalidateQueries({ queryKey: [...boardsKey(slug), "list"] });

  /** Put one changed note into the cached board (no refetch needed). */
  const upsertNote = (note: BoardNote) =>
    qc.setQueryData<BoardDetail>(key, (old) => {
      if (!old) return old;
      const has = old.notes.some((n) => n.id === note.id);
      const notes = has ? old.notes.map((n) => (n.id === note.id ? note : n)) : [...old.notes, note];
      return { ...old, notes, note_count: notes.length };
    });

  return {
    update: useMutation({
      mutationFn: (patch: Partial<BoardInput>) => api.patch<BoardDetail>(base, patch),
      onSuccess: (d) => {
        setBoard(d);
        lists();
      },
    }),
    addNote: useMutation({
      mutationFn: (body: NoteInput) => api.post<BoardNote>(`${base}/notes`, body),
      onSuccess: (n) => {
        upsertNote(n);
        refetch();
      },
    }),
    updateNote: useMutation({
      mutationFn: ({ noteId, patch }: { noteId: string; patch: NotePatch }) => api.patch<BoardNote>(`${base}/notes/${noteId}`, patch),
      onMutate: ({ noteId, patch }) =>
        qc.setQueryData<BoardDetail>(key, (old) => (old ? { ...old, notes: old.notes.map((n) => (n.id === noteId ? { ...n, ...patch } : n)) } : old)),
      onSuccess: (n, vars) => {
        upsertNote(n);
        if (vars.patch.cluster !== undefined) refetch();
      },
      onError: refetch,
    }),
    deleteNote: useMutation({
      mutationFn: (noteId: string) => api.del(`${base}/notes/${noteId}`),
      onMutate: (noteId) =>
        qc.setQueryData<BoardDetail>(key, (old) => (old ? { ...old, notes: old.notes.filter((n) => n.id !== noteId) } : old)),
      onSettled: refetch,
    }),
    vote: useMutation({
      mutationFn: ({ noteId, delta }: { noteId: string; delta: 1 | -1 }) => api.post<BoardDetail>(`${base}/notes/${noteId}/vote`, { delta }),
      onSuccess: setBoard,
      onError: refetch,
    }),
    arrange: useMutation({
      mutationFn: () => api.post<{ moved: number; cursor: number }>(`${base}/arrange`),
      onSuccess: refetch,
    }),
    promote: useMutation({
      mutationFn: (body: { note_id?: string; cluster?: string; title?: string }) =>
        api.post<{ idea: Idea; note_ids: string[] }>(`${base}/promote`, body),
      onSuccess: () => {
        refetch();
        qc.invalidateQueries({ queryKey: ideasKey(slug) });
      },
    }),
  };
}
