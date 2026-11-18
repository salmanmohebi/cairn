/** Inbox: your notifications (mentions, replies, assignments, things you follow). Module J. */
import { CheckCheck, Inbox } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useMe, useProjects } from "@/api/core";
import type { Notification } from "@/api/core";
import { useMarkRead, useNotifications, useUnreadCount } from "@/api/talk";
import { Button, ButtonLink } from "@/components/Button";
import { Card } from "@/components/Card";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBox } from "@/components/ErrorBox";
import { NotificationRow, useOpenNotification } from "@/components/NotificationsBell";
import { PageHeader } from "@/components/PageHeader";
import { Select } from "@/components/Select";
import { PageSpinner } from "@/components/Spinner";
import { Tabs } from "@/components/Tabs";
import { formatDate } from "@/components/TimeAgo";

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
                    <NotificationRow key={n.id} n={n} onOpen={open} />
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
