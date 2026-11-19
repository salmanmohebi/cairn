/** Inbox: your notifications (mentions, replies, assignments, things you follow). Module J. */
import clsx from "clsx";
import { CheckCheck, Inbox } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useMe, useProjects } from "@/api/core";
import type { Notification } from "@/api/core";
import { REASON_LABELS, useMarkRead, useNotifications, useUnreadCount } from "@/api/talk";
import { Button, ButtonLink } from "@/components/Button";
import { Card } from "@/components/Card";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBox } from "@/components/ErrorBox";
import { useOpenNotification } from "@/components/NotificationsBell";
import { ActorBadge } from "@/components/ActorBadge";
import { TypeLabel } from "@/components/Badge";
import { typeLabel } from "@/components/EntityLink";
import { PageHeader } from "@/components/PageHeader";
import { Select } from "@/components/Select";
import { PageSpinner } from "@/components/Spinner";
import { Tabs } from "@/components/Tabs";
import { formatDate, TimeAgo } from "@/components/TimeAgo";

const PAGE = 30;

function dayLabel(iso: string): string {
  const d = new Date(iso);
  const today = new Date();
  const yesterday = new Date();
  yesterday.setDate(today.getDate() - 1);
  if (d.toDateString() === today.toDateString()) return "Today";
  if (d.toDateString() === yesterday.toDateString()) return "Yesterday";
  return formatDate(d, "EEEE d MMM yyyy");
}

/** One notification: who, why, what (with the item type as people call it), project name and time. */
function InboxRow({ n, onOpen, projectName }: { n: Notification; onOpen: (n: Notification) => void; projectName: string }) {
  const unread = !n.read_at;
  return (
    <button type="button" onClick={() => onOpen(n)} className="flex w-full items-start gap-2.5 rounded-control px-3 py-2.5 text-left hover:bg-subtle" data-inbox-row>
      <span className={clsx("mt-1.5 h-2 w-2 shrink-0 rounded-full", unread ? "bg-accent" : "bg-transparent")} aria-hidden />
      {unread && <span className="sr-only">Unread: </span>}
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-center gap-x-1.5 text-meta text-muted">
          <ActorBadge actor={n.event.actor} size="sm" />
          <span aria-hidden>·</span>
          <span>{REASON_LABELS[n.reason] ?? n.reason}</span>
        </span>
        <span className={clsx("mt-0.5 block text-sm", unread ? "font-medium text-fg" : "text-fg/80")}>{n.event.summary}</span>
        <span className="mt-0.5 flex min-w-0 items-center gap-1.5 text-meta text-muted">
          {n.event.entity_type && n.event.entity_type !== "project" && (
            <>
              <TypeLabel>{typeLabel(n.event.entity_type)}</TypeLabel>
              <span aria-hidden>·</span>
            </>
          )}
          <span className="truncate">{projectName}</span>
          <span aria-hidden>·</span>
          <TimeAgo date={n.created_at} className="shrink-0" />
        </span>
      </span>
    </button>
  );
}

export default function InboxPage() {
  const { data: me, isLoading: meLoading } = useMe();
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") ?? "unread";
  const project = params.get("project") ?? "";
  const [limit, setLimit] = useState(PAGE);
  useEffect(() => setLimit(PAGE), [tab, project]);
  const loggedIn = !!me?.user;
  const { data, isLoading, error, isFetching } = useNotifications({ unread: tab === "unread", project: project || undefined, limit }, loggedIn);
  const { data: unread } = useUnreadCount(loggedIn);
  const { data: projects } = useProjects("mine");
  const markAll = useMarkRead();
  const open = useOpenNotification();
  // the inbox shows the project name, not its short name (B4)
  const projectNames = useMemo(() => new Map((projects?.items ?? []).map((p) => [p.slug, p.name])), [projects]);

  const set = (key: string, value: string, empty: string) => {
    const next = new URLSearchParams(params);
    if (value === empty) next.delete(key);
    else next.set(key, value);
    setParams(next, { replace: true });
  };

  const groups = useMemo(() => {
    const out: { day: string; items: Notification[] }[] = [];
    for (const n of data?.items ?? []) {
      const day = dayLabel(n.created_at);
      const last = out[out.length - 1];
      if (last && last.day === day) last.items.push(n);
      else out.push({ day, items: [n] });
    }
    return out;
  }, [data]);

  if (meLoading) return <PageSpinner />;
  if (!loggedIn)
    return (
      <EmptyState icon={<Inbox />} title="Log in to see your inbox" action={<ButtonLink to="/login" variant="primary">Log in</ButtonLink>}>
        Your inbox shows mentions, replies and news about things you follow.
      </EmptyState>
    );

  const unreadCount = unread?.count ?? 0;
  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader
        title="Inbox"
        description="Mentions, replies, assignments and news about things you follow."
        actions={
          unreadCount > 0 && (
            <Button icon={<CheckCheck size={15} />} onClick={() => markAll.mutate(null)} loading={markAll.isPending}>
              Mark all read
            </Button>
          )
        }
      />
      <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <Tabs
          tabs={[
            { id: "unread", label: "Unread", count: unreadCount },
            { id: "all", label: "All" },
          ]}
          value={tab}
          onChange={(id) => set("tab", id, "unread")}
          className="flex-1"
        />
        <Select
          aria-label="Project"
          value={project}
          onChange={(e) => set("project", e.target.value, "")}
          placeholder="All projects"
          options={(projects?.items ?? []).map((p) => ({ value: p.slug, label: p.name }))}
          className="sm:w-56"
        />
      </div>
      <ErrorBox error={error ?? markAll.error} className="mb-4" />
      {isLoading ? (
        <PageSpinner />
      ) : !data || data.items.length === 0 ? (
        <EmptyState
          icon={<Inbox />}
          title={tab === "unread" ? "You are all caught up" : "No notifications yet"}
          action={
            tab === "unread" ? (
              <Button onClick={() => set("tab", "all", "unread")}>Show all</Button>
            ) : (
              <ButtonLink to="/">Go to your projects</ButtonLink>
            )
          }
        >
          {tab === "unread"
            ? "Nothing new. Read notifications are under All."
            : "Follow a project, a result or a discussion, or wait for someone to @mention you."}
        </EmptyState>
      ) : (
        <div className="space-y-5">
          {groups.map((g) => (
            <section key={g.day}>
              <h2 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-muted">{g.day}</h2>
              <Card flush>
                <div className="divide-y divide-line p-1">
                  {g.items.map((n) => (
                    <InboxRow key={n.id} n={n} onOpen={open} projectName={projectNames.get(n.project_slug) ?? n.project_slug} />
                  ))}
                </div>
              </Card>
            </section>
          ))}
          {data.total > data.items.length && (
            <div className="text-center">
              <Button size="sm" onClick={() => setLimit((l) => l + PAGE)} loading={isFetching}>
                Show more
              </Button>
            </div>
          )}
          <p className="text-center text-xs text-muted">
            Manage what you follow in{" "}
            <Link to="/settings" className="text-accent hover:underline">
              settings
            </Link>
            .
          </p>
        </div>
      )}
    </div>
  );
}
