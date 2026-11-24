/**
 * Pro round, lane 3: the Inbox you can empty (M7), Waiting for you (D1), personal e-mail (M6),
 * Doing now and record health (P3). Backend: src/cairn/api/social.py and src/cairn/api/home.py.
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import { qk, type ActorRef, type Notification, type Page } from "./core";

// ---------------------------------------------------------------- inbox

export type InboxView = "needs" | "other" | "saved" | "done" | "snoozed";

export type InboxItem = Omit<Notification, "reason"> & {
  reason: Notification["reason"] | "run";
  done_at: string | null;
  snooze_until: string | null;
  saved_at: string | null;
  needs_you: boolean;
};

export type InboxCounts = { needs: number; other: number; saved: number; to_approve: number };

export function useInbox(params: { view: InboxView; project?: string; limit?: number }, enabled = true) {
  return useQuery({
    queryKey: [...qk.notifications, "inbox", params],
    queryFn: () => api.get<Page<InboxItem>>("/notifications", { ...params }),
    enabled,
    placeholderData: keepPreviousData,
  });
}

export function useInboxCounts(project?: string, enabled = true) {
  return useQuery({
    queryKey: [...qk.notifications, "counts", project ?? ""],
    queryFn: () => api.get<InboxCounts>("/notifications/counts", { project }),
    enabled,
    refetchInterval: 60_000,
    refetchIntervalInBackground: false,
  });
}

export type SnoozePreset = "later_today" | "tomorrow" | "next_week";

/** Done / Snooze / Save / Read on one row. Each call refreshes the Inbox lists and counts. */
export function useInboxActions() {
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: qk.notifications });
  const done = useMutation({
    mutationFn: ({ id, done }: { id: string; done: boolean }) => api.post<InboxItem>(`/notifications/${id}/done`, { done }),
    onSettled: refresh,
  });
  const snooze = useMutation({
    mutationFn: ({ id, preset, until }: { id: string; preset?: SnoozePreset; until?: string | null }) =>
      api.post<InboxItem>(`/notifications/${id}/snooze`, preset ? { preset } : { until: until ?? null }),
    onSettled: refresh,
  });
  const save = useMutation({
    mutationFn: ({ id, saved }: { id: string; saved: boolean }) => api.post<InboxItem>(`/notifications/${id}/save`, { saved }),
    onSettled: refresh,
  });
  return { done, snooze, save };
}

// ---------------------------------------------------------------- waiting for you (D1)

export type WaitingItem = {
  kind: "decision" | "edit" | "paper" | "result" | "answer" | "github";
  kind_label: string;
  ref: string;
  title: string;
  line: string;
  url: string;
  project: string;
  by: ActorRef;
  at: string | null;
  actions: { key: string; label: string }[];
};

export function useWaitingAll(project?: string, enabled = true) {
  return useQuery({
    queryKey: [...qk.notifications, "waiting", project ?? ""],
    queryFn: () => api.get<{ items: WaitingItem[]; total: number }>("/waiting", { project }),
    enabled,
  });
}

/** Accept / decline (share / discard) one waiting item. Refreshes Home and the Inbox. */
export function useWaitingAct() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ item, action }: { item: WaitingItem; action: string }) =>
      api.post<{ ok: boolean; message: string }>(`/projects/${item.project}/waiting/act`, { ref: item.ref, action }),
    onSettled: (_d, _e, { item }) => {
      void qc.invalidateQueries({ queryKey: qk.notifications });
      void qc.invalidateQueries({ queryKey: ["project", item.project] });
    },
  });
}

// ---------------------------------------------------------------- e-mail (M6)

export type EmailMode = "off" | "daily" | "now";
export type EmailPrefs = { mode: EmailMode; is_default: boolean; available: boolean };

export function useEmailPrefs(enabled = true) {
  return useQuery({ queryKey: ["email-prefs"], queryFn: () => api.get<EmailPrefs>("/notifications/email"), enabled, staleTime: 60_000 });
}

export function useSetEmailPrefs() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (mode: EmailMode) => api.put<EmailPrefs>("/notifications/email", { mode }),
    onSuccess: (data) => qc.setQueryData(["email-prefs"], data),
  });
}

// ---------------------------------------------------------------- record health (P3)

export type Gap = { key: string; label: string; hint: string; fix: string; kind: "missing" | "warn"; count: number | null };
export type ItemHealth = { ref: string; type: string; id: string; title: string; url: string; gaps: Gap[] };

/** Types that have built-in rules (others never have gaps, so the call is skipped). */
export const HEALTH_TYPES = new Set(["finding", "run", "dataset", "decision", "meeting"]);

export function useItemHealth(slug: string, type: string, id: string) {
  const enabled = !!slug && !!id && HEALTH_TYPES.has(type);
  return useQuery({
    queryKey: ["project", slug, "missing", type, id],
    queryFn: () => api.get<ItemHealth>(`/projects/${slug}/missing`, { ref: `${type}:${id}` }),
    enabled,
    staleTime: 15_000,
    retry: false,
  });
}

// ---------------------------------------------------------------- example project (P1)

export function useCreateExampleProject() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api.post<{ slug: string; name: string; url: string }>("/example-project"),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["projects"] }),
  });
}
