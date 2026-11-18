/**
 * Module D (tasks): typed API calls and React Query hooks for tasks and decisions.
 */
import { useMutation, useQuery, useQueryClient, type QueryKey } from "@tanstack/react-query";
import { api, type QueryParams } from "./client";
import type { ActorRef, AgentRef, EntityBase, Page, Stage, UserRef } from "./core";

// ---------------------------------------------------------------- types

export const TASK_STATUSES = ["backlog", "todo", "doing", "review", "done"] as const;
export type TaskStatus = (typeof TASK_STATUSES)[number];
export const TASK_STATUS_LABELS: Record<TaskStatus, string> = {
  backlog: "Backlog",
  todo: "To do",
  doing: "Doing",
  review: "Review",
  done: "Done",
};

export const PRIORITIES = ["high", "normal", "low"] as const;
export type Priority = (typeof PRIORITIES)[number];

export type MeetingRef = { id: string; title: string; date: string | null };

export type Task = EntityBase & {
  number: number;
  title: string;
  body: string;
  status: TaskStatus;
  priority: Priority;
  stage: Stage | null;
  due_date: string | null;
  position: number;
  labels: string[];
  assignee: ActorRef | null;
  assignee_user_id: string | null;
  assignee_agent_id: string | null;
  source_meeting_id: string | null;
  source_meeting: MeetingRef | null;
  comment_count: number;
};

export type TaskInput = {
  title: string;
  body?: string;
  status?: TaskStatus;
  priority?: Priority;
  stage?: Stage | null;
  due_date?: string | null;
  labels?: string[];
  assignee_user_id?: string | null;
  assignee_agent_id?: string | null;
  source_meeting_id?: string | null;
  position?: number | null;
};
export type TaskPatch = Partial<TaskInput>;

export type TaskFilters = {
  status?: string;
  priority?: string;
  stage?: string;
  /** user id, agent id, "me" or "none" */
  assignee?: string;
  assignee_kind?: "user" | "agent";
  label?: string;
  source_meeting?: string;
  due?: "overdue" | "week" | "any" | "none";
  q?: string;
  sort?: "board" | "number" | "-number" | "updated" | "due" | "priority";
  limit?: number;
  offset?: number;
};

export type AssigneeAgent = AgentRef & { owner: UserRef };
export type Assignees = { users: UserRef[]; agents: AssigneeAgent[] };
export type TaskStats = { by_status: Record<TaskStatus, number>; open: number; overdue: number; mine: number };

export const DECISION_STATUSES = ["proposed", "accepted", "superseded", "rejected"] as const;
export type DecisionStatus = (typeof DECISION_STATUSES)[number];

export type DecisionRef = { id: string; number: number; title: string; status: DecisionStatus; decided_on: string | null };

export type Decision = EntityBase & {
  number: number;
  title: string;
  context: string;
  decision: string;
  alternatives: string;
  status: DecisionStatus;
  decided_on: string | null;
  source_meeting_id: string | null;
  source_meeting: MeetingRef | null;
  superseded_by_id: string | null;
  superseded_by: DecisionRef | null;
  supersedes: DecisionRef[];
  comment_count: number;
};
export type DecisionDetail = Decision & { chain: DecisionRef[] };

export type DecisionInput = {
  title: string;
  context?: string;
  decision?: string;
  alternatives?: string;
  status?: DecisionStatus;
  decided_on?: string | null;
  source_meeting_id?: string | null;
  /** number or id of an older decision this one replaces */
  supersedes?: string | null;
};
export type DecisionPatch = Partial<Omit<DecisionInput, "supersedes">>;

export type DecisionFilters = { status?: string; q?: string; source_meeting?: string; sort?: "number" | "-number" | "decided" | "updated"; limit?: number; offset?: number };

// ---------------------------------------------------------------- keys

export const taskKeys = {
  all: (slug: string) => ["project", slug, "tasks"] as const,
  list: (slug: string, f: TaskFilters) => ["project", slug, "tasks", "list", f] as const,
  one: (slug: string, key: string) => ["project", slug, "tasks", "one", key] as const,
  assignees: (slug: string) => ["project", slug, "tasks", "assignees"] as const,
  stats: (slug: string) => ["project", slug, "tasks", "stats"] as const,
};
export const decisionKeys = {
  all: (slug: string) => ["project", slug, "decisions"] as const,
  list: (slug: string, f: DecisionFilters) => ["project", slug, "decisions", "list", f] as const,
  one: (slug: string, key: string) => ["project", slug, "decisions", "one", key] as const,
};

function invalidateTaskSide(qc: ReturnType<typeof useQueryClient>, slug: string) {
  qc.invalidateQueries({ queryKey: taskKeys.all(slug) });
  qc.invalidateQueries({ queryKey: ["project", slug, "events"] });
  qc.invalidateQueries({ queryKey: ["project", slug, "entity", "task"] });
}

/** Put a fresh task into every cached list and the single-task cache. */
function putTask(qc: ReturnType<typeof useQueryClient>, slug: string, task: Task) {
  qc.setQueryData(taskKeys.one(slug, String(task.number)), task);
  qc.setQueryData(taskKeys.one(slug, task.id), task);
}

// ---------------------------------------------------------------- task hooks

export function useTasks(slug: string, filters: TaskFilters) {
  return useQuery({
    queryKey: taskKeys.list(slug, filters),
    queryFn: () => api.get<Page<Task>>(`/projects/${slug}/tasks`, filters as QueryParams),
    enabled: !!slug,
    placeholderData: (prev) => prev,
  });
}

export function useTask(slug: string, key: string | undefined) {
  return useQuery({
    queryKey: taskKeys.one(slug, key ?? ""),
    queryFn: () => api.get<Task>(`/projects/${slug}/tasks/${key}`),
    enabled: !!slug && !!key,
  });
}

export function useAssignees(slug: string) {
  return useQuery({
    queryKey: taskKeys.assignees(slug),
    queryFn: () => api.get<Assignees>(`/projects/${slug}/tasks/assignees`),
    enabled: !!slug,
    staleTime: 60_000,
  });
}

export function useTaskStats(slug: string) {
  return useQuery({
    queryKey: taskKeys.stats(slug),
    queryFn: () => api.get<TaskStats>(`/projects/${slug}/tasks/stats`),
    enabled: !!slug,
  });
}

export function useCreateTask(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: TaskInput) => api.post<Task>(`/projects/${slug}/tasks`, body),
    onSuccess: (task) => {
      putTask(qc, slug, task);
      invalidateTaskSide(qc, slug);
    },
  });
}

export function useUpdateTask(slug: string, key: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (patch: TaskPatch) => api.patch<Task>(`/projects/${slug}/tasks/${key}`, patch),
    onSuccess: (task) => {
      putTask(qc, slug, task);
      invalidateTaskSide(qc, slug);
    },
  });
}

export function useDeleteTask(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (key: string) => api.del(`/projects/${slug}/tasks/${key}`),
    onSuccess: () => invalidateTaskSide(qc, slug),
  });
}

export function useClaimTask(slug: string, key: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { agent_id?: string | null; start?: boolean }) => api.post<Task>(`/projects/${slug}/tasks/${key}/claim`, body),
    onSuccess: (task) => {
      putTask(qc, slug, task);
      invalidateTaskSide(qc, slug);
    },
  });
}

export type MoveInput = { id: string; status: TaskStatus; position: number };

/**
 * Move a task on the board with an optimistic update: every cached task list is changed at once,
 * and restored if the server says no.
 */
export function useMoveTask(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, status, position }: MoveInput) => api.post<Task>(`/projects/${slug}/tasks/${id}/move`, { status, position }),
    onMutate: async ({ id, status, position }) => {
      const prefix = ["project", slug, "tasks", "list"];
      await qc.cancelQueries({ queryKey: prefix });
      const snapshot = qc.getQueriesData<Page<Task>>({ queryKey: prefix });
      for (const [key, data] of snapshot) {
        if (!data) continue;
        qc.setQueryData<Page<Task>>(key, {
          ...data,
          items: data.items.map((t) => (t.id === id ? { ...t, status, position } : t)),
        });
      }
      return { snapshot };
    },
    onError: (_err, _vars, ctx) => {
      for (const [key, data] of (ctx?.snapshot ?? []) as [QueryKey, Page<Task> | undefined][]) qc.setQueryData(key, data);
    },
    onSuccess: (task) => putTask(qc, slug, task),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: taskKeys.all(slug) });
      qc.invalidateQueries({ queryKey: ["project", slug, "events"] });
    },
  });
}

// ---------------------------------------------------------------- decision hooks

function invalidateDecisionSide(qc: ReturnType<typeof useQueryClient>, slug: string) {
  qc.invalidateQueries({ queryKey: decisionKeys.all(slug) });
  qc.invalidateQueries({ queryKey: ["project", slug, "events"] });
  qc.invalidateQueries({ queryKey: ["project", slug, "entity", "decision"] });
  qc.invalidateQueries({ queryKey: ["project", slug, "links"] });
}

export function useDecisions(slug: string, filters: DecisionFilters) {
  return useQuery({
    queryKey: decisionKeys.list(slug, filters),
    queryFn: () => api.get<Page<Decision>>(`/projects/${slug}/decisions`, filters as QueryParams),
    enabled: !!slug,
    placeholderData: (prev) => prev,
  });
}

export function useDecision(slug: string, key: string | undefined) {
  return useQuery({
    queryKey: decisionKeys.one(slug, key ?? ""),
    queryFn: () => api.get<DecisionDetail>(`/projects/${slug}/decisions/${key}`),
    enabled: !!slug && !!key,
  });
}

export function useCreateDecision(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: DecisionInput) => api.post<DecisionDetail>(`/projects/${slug}/decisions`, body),
    onSuccess: () => invalidateDecisionSide(qc, slug),
  });
}

export function useUpdateDecision(slug: string, key: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (patch: DecisionPatch) => api.patch<DecisionDetail>(`/projects/${slug}/decisions/${key}`, patch),
    onSuccess: (d) => {
      qc.setQueryData(decisionKeys.one(slug, String(d.number)), d);
      invalidateDecisionSide(qc, slug);
    },
  });
}

export function useSupersedeDecision(slug: string, key: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (by: string) => api.post<DecisionDetail>(`/projects/${slug}/decisions/${key}/supersede`, { by }),
    onSuccess: () => invalidateDecisionSide(qc, slug),
  });
}

export function useDeleteDecision(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (key: string) => api.del(`/projects/${slug}/decisions/${key}`),
    onSuccess: () => invalidateDecisionSide(qc, slug),
  });
}
