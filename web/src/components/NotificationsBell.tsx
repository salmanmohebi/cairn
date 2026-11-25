/**
 * Bell in the top bar with the unread count and a dropdown (module J owns this file).
 * Props: none. API: GET /api/notifications, /api/notifications/unread_count, POST .../read.
 * The count is polled every 30 seconds (and on window focus). Rendered only for logged-in users.
 */
import clsx from "clsx";
import { Bell, CheckCheck, Inbox } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import type { Notification } from "@/api/core";
import { REASON_LABELS, useMarkRead, useNotifications, useUnreadCount } from "@/api/talk";
import { ActorBadge } from "./ActorBadge";
import { Spinner } from "./Spinner";
import { TimeAgo } from "./TimeAgo";

/** 0.2.0: the run group of a folded "run" item (GET /notifications `group`, src/cairn/notify.py):
 * failed runs of one group are ONE item that updates, and says "sweep finished" at the end. */
export type RunGroupAlert = {
  name: string;
  text: string; // "12 failed: OOM 9, killed 3" | "sweep finished: 48 done, 12 failed (…)"
  finished: boolean;
  runs: number;
  done: number;
  failed: number;
  lost: number;
  running: number;
  reasons: { reason: string; count: number }[];
};

/** The run group of a notification (null for every other item). */
export function runGroupOf(n: Notification): RunGroupAlert | null {
  return (n as Notification & { group?: RunGroupAlert | null }).group ?? null;
}

/** The reason word of a folded run item: "runs in lr-sweep". */
export function runGroupWord(g: RunGroupAlert): string {
  return `runs in ${g.name}`;
}

/** One notification row (used by the bell and the Inbox page). */
export function NotificationRow({ n, onOpen, compact }: { n: Notification; onOpen: (n: Notification) => void; compact?: boolean }) {
  const unread = !n.read_at;
  const group = runGroupOf(n);
  return (
    <button
      type="button"
      onClick={() => onOpen(n)}
      className={clsx("flex w-full items-start gap-2.5 rounded-md text-left hover:bg-subtle", compact ? "px-2 py-2" : "px-3 py-2.5")}
    >
      <span className={clsx("mt-1.5 h-2 w-2 shrink-0 rounded-full", unread ? "bg-accent" : "bg-transparent")} aria-hidden />
      {unread && <span className="sr-only">Unread: </span>}
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-center gap-x-1.5 text-xs text-muted">
          <ActorBadge actor={n.event.actor} size="sm" />
          <span>·</span>
          <span>{group ? runGroupWord(group) : (REASON_LABELS[n.reason] ?? n.reason)}</span>
        </span>
        <span className={clsx("mt-0.5 block text-sm", unread ? "font-medium text-fg" : "text-fg/80", compact && "line-clamp-2")}>{group ? group.text : n.event.summary}</span>
        <span className="mt-0.5 flex items-center gap-1.5 text-xs text-muted">
          <span className="truncate">{n.project_slug}</span>
          <span>·</span>
          <TimeAgo date={n.created_at} />
        </span>
      </span>
    </button>
  );
}

/** Mark read (if needed) and go to the thing the notification is about. */
export function useOpenNotification() {
  const navigate = useNavigate();
  const mark = useMarkRead();
  return (n: Notification) => {
    if (!n.read_at) mark.mutate([n.id]);
    navigate(n.url);
  };
}

export function NotificationsBell() {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const { data: unread } = useUnreadCount();
  const list = useNotifications({ limit: 8 }, open);
  const markAll = useMarkRead();
  const openOne = useOpenNotification();
  const count = unread?.count ?? 0;

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="relative rounded-md p-2 text-muted hover:bg-subtle hover:text-fg"
        aria-label={count ? `Notifications, ${count} unread` : "Notifications"}
        aria-haspopup="dialog"
        aria-expanded={open}
      >
        <Bell size={18} />
        {count > 0 && (
          <span className="absolute top-1 right-1 flex h-4 min-w-4 items-center justify-center rounded-full bg-accent px-1 text-meta font-semibold text-accent-fg tabular-nums">
            {count > 99 ? "99+" : count}
          </span>
        )}
      </button>
      {open && (
        <div
          role="dialog"
          aria-label="Notifications"
          className="fixed inset-x-2 top-14 z-40 rounded-lg border border-line bg-surface shadow-lg sm:absolute sm:inset-x-auto sm:top-auto sm:right-0 sm:mt-1.5 sm:w-96"
        >
          <div className="flex items-center justify-between border-b border-line px-3 py-2">
            <h2 className="text-sm font-semibold">Notifications</h2>
            {count > 0 && (
              <button type="button" onClick={() => markAll.mutate(null)} className="inline-flex items-center gap-1 text-xs text-muted hover:text-fg" disabled={markAll.isPending}>
                <CheckCheck size={14} /> Mark all read
              </button>
            )}
          </div>
          <div className="max-h-[60vh] overflow-y-auto p-1">
            {list.isLoading && (
              <div className="flex justify-center py-6">
                <Spinner />
              </div>
            )}
            {list.error && <p className="px-3 py-4 text-sm text-danger">Could not load notifications.</p>}
            {list.data && list.data.items.length === 0 && (
              <div className="flex flex-col items-center gap-2 px-3 py-8 text-center text-sm text-muted">
                <Inbox size={22} aria-hidden />
                <p>Nothing new. Follow projects, questions or results to hear about them here.</p>
              </div>
            )}
            {list.data?.items.map((n) => (
              <NotificationRow
                key={n.id}
                n={n}
                compact
                onOpen={(x) => {
                  setOpen(false);
                  openOne(x);
                }}
              />
            ))}
          </div>
          <Link to="/inbox" onClick={() => setOpen(false)} className="block border-t border-line px-3 py-2 text-center text-sm font-medium text-accent hover:bg-subtle">
            Open inbox
          </Link>
        </div>
      )}
    </div>
  );
}
