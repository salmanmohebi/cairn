/**
 * Module J (discussions, feed, notifications): typed API calls and React Query hooks.
 * Backend: cairn/api/threads.py, cairn/api/feed.py and core cairn/api/social.py.
 */
import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient, type InfiniteData } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api } from "./client";
import { useLiveTick } from "./live";
import { qk, type ActorRef, type EntityBase, type EntityInfo, type IssueHit, type Notification, type Page, type ReactionCount } from "./core";

// ---------------------------------------------------------------- types

export const THREAD_CATEGORIES = ["question", "proposal", "result", "announcement", "general", "review"] as const;
export type ThreadCategory = (typeof THREAD_CATEGORIES)[number];
export const THREAD_STATUSES = ["open", "answered", "resolved", "closed"] as const;
export type ThreadStatus = (typeof THREAD_STATUSES)[number];

export const CATEGORY_LABELS: Record<ThreadCategory, string> = {
  question: "Question",
  proposal: "Proposal",
  result: "Result",
  announcement: "Announcement",
  general: "General",
  review: "Review",
};

export type Post = EntityBase & {
  thread_id: string;
  parent_post_id: string | null;
  body: string;
  edited_at: string | null;
  is_answer: boolean;
  is_first: boolean;
};

export type Thread = EntityBase & {
  number: number;
  title: string;
  category: ThreadCategory;
  status: ThreadStatus;
  pinned: boolean;
  resolution: string;
  resolved_decision_id: string | null;
  resolved_decision: EntityInfo | null;
  target_type: string | null;
  target_id: string | null;
  target: EntityInfo | null;
  last_activity_at: string;
  url: string;
  excerpt: string;
  reply_count: number;
  participants: ActorRef[];
  last_post_by: ActorRef | null;
  answer_post_id: string | null;
};
export type ThreadDetail = Thread & { posts: Post[] };
export type ThreadList = Page<Thread> & { categories: Record<string, number>; statuses: Record<string, number> };

export type ThreadInput = {
  title: string;
  body: string;
  category: ThreadCategory;
  pinned?: boolean;
  target_type?: string | null;
  target_id?: string | null;
};

export const FEED_TYPES = ["idea", "finding", "thread", "decision", "issue", "step", "suggestion", "board"] as const;
export type FeedType = (typeof FEED_TYPES)[number];

export type FeedFigure = { id: string; filename: string; content_type: string; caption: string; url: string };
export type FeedItem = {
  key: string;
  type: FeedType;
  id: string;
  ts: string;
  created_at: string;
  actor: ActorRef;
  title: string;
  snippet: string;
  url: string;
  status: string | null;
  number: number | null;
  stage: string | null;
  category: string | null;
  badges: string[];
  score: number | null;
  comment_count: number;
  reactions: ReactionCount[];
  figures: FeedFigure[];
  figure_count: number;
  last_post: { actor: ActorRef; ts: string } | null;
  /** Results and steps: open issues that may affect them. */
  open_issues?: IssueHit[];
  /** Results and steps made before an issue that affects them was fixed: they may need a re-run. */
  fixed_issues?: IssueHit[];
  /** Set when the card is a group of routine steps of one actor on one day. */
  group?: FeedStepGroup | null;
};
export type FeedStepRef = { id: string; title: string; url: string; status: string | null };
export type FeedStepGroup = { count: number; day: string; first_ts: string; last_ts: string; steps: FeedStepRef[]; url: string };
export type FeedPage = { items: FeedItem[]; next_cursor: string | null };

// ---------------------------------------------------------------- keys

export const talkKeys = {
  threads: (slug: string) => ["project", slug, "threads"] as const,
  threadList: (slug: string, params: Record<string, unknown>) => ["project", slug, "threads", "list", params] as const,
  thread: (slug: string, key: string | number) => ["project", slug, "threads", "one", String(key)] as const,
  feed: (slug: string, params: Record<string, unknown>) => ["project", slug, "feed", params] as const,
  unread: ["notifications", "unread"] as const,
};

// ---------------------------------------------------------------- threads

export type ThreadListParams = {
  category?: string;
  status?: string;
  q?: string;
  target_type?: string;
  target_id?: string;
  limit?: number;
  offset?: number;
};

export function useThreads(slug: string, params: ThreadListParams, enabled = true) {
  return useQuery({
    queryKey: talkKeys.threadList(slug, params),
    queryFn: () => api.get<ThreadList>(`/projects/${slug}/threads`, params),
    enabled: !!slug && enabled,
    placeholderData: keepPreviousData,
  });
}

export function useThread(slug: string, key: string | number | undefined) {
  return useQuery({
    queryKey: talkKeys.thread(slug, key ?? ""),
    queryFn: () => api.get<ThreadDetail>(`/projects/${slug}/threads/${key}`),
    enabled: !!slug && key !== undefined && key !== "",
    retry: false,
    refetchOnWindowFocus: true,
  });
}

/** Invalidate everything that shows discussions (lists, the thread, the feed). */
function useTalkInvalidate(slug: string) {
  const qc = useQueryClient();
  return () => {
    qc.invalidateQueries({ queryKey: talkKeys.threads(slug) });
    qc.invalidateQueries({ queryKey: ["project", slug, "feed"] });
  };
}

export function useCreateThread(slug: string) {
  const invalidate = useTalkInvalidate(slug);
  return useMutation({
    mutationFn: (body: ThreadInput) => api.post<ThreadDetail>(`/projects/${slug}/threads`, body),
    onSuccess: invalidate,
  });
}

/** All writes on one thread. Each returns the updated thread (or a post) and refreshes caches. */
export function useThreadActions(slug: string, number: number) {
  const qc = useQueryClient();
  const invalidate = useTalkInvalidate(slug);
  const base = `/projects/${slug}/threads/${number}`;
  const setThread = (t: ThreadDetail) => {
    qc.setQueryData(talkKeys.thread(slug, number), t);
    invalidate();
  };
  const refresh = () => {
    qc.invalidateQueries({ queryKey: talkKeys.thread(slug, number) });
    invalidate();
  };
  return {
    update: useMutation({
      mutationFn: (body: Partial<Pick<Thread, "title" | "category" | "status" | "pinned">>) => api.patch<ThreadDetail>(base, body),
      onSuccess: setThread,
    }),
    reply: useMutation({
      mutationFn: (body: { body: string; parent_post_id?: string | null }) => api.post<Post>(`${base}/posts`, body),
      onSuccess: refresh,
    }),
    editPost: useMutation({
      mutationFn: ({ id, body }: { id: string; body: string }) => api.patch<Post>(`${base}/posts/${id}`, { body }),
      onSuccess: refresh,
    }),
    deletePost: useMutation({
      mutationFn: (id: string) => api.del(`${base}/posts/${id}`),
      onSuccess: refresh,
    }),
    markAnswer: useMutation({
      mutationFn: (postId: string) => api.post<ThreadDetail>(`${base}/answer/${postId}`),
      onSuccess: setThread,
    }),
    unmarkAnswer: useMutation({
      mutationFn: () => api.del<ThreadDetail>(`${base}/answer`),
      onSuccess: setThread,
    }),
    resolve: useMutation({
      mutationFn: (body: { resolution: string; status: "resolved" | "closed" }) => api.post<ThreadDetail>(`${base}/resolve`, body),
      onSuccess: setThread,
    }),
    reopen: useMutation({
      mutationFn: () => api.post<ThreadDetail>(`${base}/reopen`),
      onSuccess: setThread,
    }),
    toDecision: useMutation({
      mutationFn: (body: { title?: string; decision?: string; status?: "proposed" | "accepted" }) =>
        api.post<{ thread: Thread; decision: EntityInfo }>(`${base}/to-decision`, body),
      onSuccess: () => {
        refresh();
        qc.invalidateQueries({ queryKey: ["project", slug, "decisions"] });
        qc.invalidateQueries({ queryKey: ["project", slug, "tasks"] });
        qc.invalidateQueries({ queryKey: ["project", slug, "links"] });
      },
    }),
    remove: useMutation({
      mutationFn: () => api.del(base),
      onSuccess: invalidate,
    }),
  };
}

// ---------------------------------------------------------------- feed

export type FeedParams = { types?: string; actor_kind?: string };
const FEED_PAGE = 20;

export function useFeed(slug: string, params: FeedParams) {
  return useInfiniteQuery({
    queryKey: talkKeys.feed(slug, params),
    queryFn: ({ pageParam }) => api.get<FeedPage>(`/projects/${slug}/feed`, { ...params, cursor: pageParam, limit: FEED_PAGE }),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    enabled: !!slug,
  });
}

/**
 * Keep an open feed fresh without moving it under the reader.
 * On each live tick (see api/live.ts) it loads the newest page and:
 *  - updates cards that are already shown (reply counts, reactions, status) in place;
 *  - counts cards that are new. When the reader is at the top (or the feed is empty) they are
 *    shown right away; otherwise the page shows "N new" and `showNew()` brings them in.
 */
export function useFeedLive(slug: string, params: FeedParams) {
  const qc = useQueryClient();
  const tick = useLiveTick(slug);
  const key = talkKeys.feed(slug, params);
  const keyStr = JSON.stringify(key);
  const [newCount, setNewCount] = useState(0);

  // filters changed: the feed reloads, nothing is "new"
  useEffect(() => setNewCount(0), [keyStr]);

  useEffect(() => {
    if (!tick || !slug) return;
    let cancelled = false;
    const t = window.setTimeout(async () => {
      const cur = qc.getQueryData<InfiniteData<FeedPage>>(key);
      if (!cur) return;
      let fresh: FeedPage;
      try {
        fresh = await api.get<FeedPage>(`/projects/${slug}/feed`, { ...params, limit: FEED_PAGE });
      } catch {
        return; // try again on the next tick
      }
      if (cancelled) return;
      const shown = new Set(cur.pages.flatMap((p) => p.items.map((i) => i.key)));
      const added = fresh.items.filter((i) => !shown.has(i.key)).length;
      const atTop = typeof window === "undefined" || window.scrollY < 120;
      if (added > 0 && (shown.size === 0 || atTop)) {
        setNewCount(0);
        void qc.invalidateQueries({ queryKey: key });
        return;
      }
      const byKey = new Map(fresh.items.map((i) => [i.key, i]));
      qc.setQueryData<InfiniteData<FeedPage>>(key, (old) =>
        old ? { ...old, pages: old.pages.map((p) => ({ ...p, items: p.items.map((i) => byKey.get(i.key) ?? i) })) } : old,
      );
      setNewCount(added);
    }, 300);
    return () => {
      cancelled = true;
      window.clearTimeout(t);
    };
    // re-check on each tick only; key and params are read as of that tick
  }, [tick]);

  const showNew = () => {
    setNewCount(0);
    window.scrollTo({ top: 0, behavior: "smooth" });
    return qc.invalidateQueries({ queryKey: key });
  };
  return { newCount, showNew };
}

/** Share a result: creates a finding (module B results API) with evidence links. */
export function useShareResult(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { title: string; body: string; status: string; evidence: string[] }) =>
      api.post<{ id: string; title: string }>(`/projects/${slug}/findings`, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["project", slug, "feed"] });
      qc.invalidateQueries({ queryKey: ["project", slug, "log"] });
    },
  });
}

/** Quick "new idea" (module I ideas API). */
export function useQuickIdea(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { title: string; body: string }) => api.post<{ id: string; number: number; title: string }>(`/projects/${slug}/ideas`, body),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["project", slug, "feed"] });
      qc.invalidateQueries({ queryKey: ["project", slug, "ideas"] });
    },
  });
}

/** Quick reply from a feed card: a post for discussions, a comment for everything else. */
export function useQuickReply(slug: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ item, body }: { item: FeedItem; body: string }) =>
      item.type === "thread"
        ? api.post(`/projects/${slug}/threads/${item.number ?? item.id}/posts`, { body })
        : api.post(`/projects/${slug}/comments`, { target_type: item.type, target_id: item.id, body }),
    onSuccess: (_d, { item }) => {
      qc.invalidateQueries({ queryKey: ["project", slug, "feed"] });
      qc.invalidateQueries({ queryKey: ["project", slug, "comments"] });
      if (item.type === "thread") qc.invalidateQueries({ queryKey: talkKeys.threads(slug) });
    },
  });
}

// ---------------------------------------------------------------- notifications

export function useUnreadCount(enabled = true) {
  return useQuery({
    queryKey: talkKeys.unread,
    queryFn: () => api.get<{ count: number }>("/notifications/unread_count"),
    enabled,
    refetchInterval: 30_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });
}

export function useNotifications(params: { unread?: boolean; project?: string; limit?: number; offset?: number }, enabled = true) {
  return useQuery({
    queryKey: [...qk.notifications, "list", params],
    queryFn: () => api.get<Page<Notification>>("/notifications", { ...params, unread: params.unread ? true : undefined }),
    enabled,
    placeholderData: keepPreviousData,
  });
}

export function useMarkRead() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (ids: string[] | null) => api.post<{ marked: number }>("/notifications/read", { ids }),
    onSuccess: () => qc.invalidateQueries({ queryKey: qk.notifications }),
  });
}

export const REASON_LABELS: Record<Notification["reason"], string> = {
  mention: "mentioned you",
  follow: "you follow this",
  assigned: "assigned to you",
  reply: "replied to you",
  review_requested: "review requested",
};
