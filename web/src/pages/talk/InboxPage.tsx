/**
 * Inbox (M7, "an Inbox you can empty"): your notifications and what waits for you.
 *
 * Tabs: Needs you (mentions, assignments, check requests, replies, failed runs) / To approve
 * (agent proposals: Accept or Decline here, D1) / Everything else (things you follow) / Saved /
 * Done. Every row: Done (E), Snooze (H: later today, tomorrow, next week, a date), Save (S);
 * J/K move between rows (global keys, rows carry data-row). Done shows an Undo toast. A snoozed
 * row comes back unread when its time comes.
 */
import clsx from "clsx";
import { Bookmark, BookmarkCheck, Check, CheckCheck, Clock, Inbox, Undo2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useMe, useProjects } from "@/api/core";
import { useInbox, useInboxActions, useInboxCounts, useWaitingAll, type InboxItem, type InboxView, type SnoozePreset } from "@/api/inbox";
import { useMarkRead } from "@/api/talk";
import { ActorBadge } from "@/components/ActorBadge";
import { TypeLabel } from "@/components/Badge";
import { Button, ButtonLink } from "@/components/Button";
import { isTyping } from "@/components/collapse";
import { EmptyState } from "@/components/EmptyState";
import { typeLabel } from "@/components/EntityLink";
import { ErrorBox } from "@/components/ErrorBox";
import { Input } from "@/components/Input";
import { Menu } from "@/components/Menu";
import { Modal } from "@/components/Modal";
import { runGroupOf, runGroupWord, useOpenNotification } from "@/components/NotificationsBell";
import { PageHeader } from "@/components/PageHeader";
import { Select } from "@/components/Select";
import { PageSpinner } from "@/components/Spinner";
import { Tabs } from "@/components/Tabs";
import { formatDate, TimeAgo } from "@/components/TimeAgo";
import { showUndoToast } from "@/components/UndoToast";
import { WaitingRows } from "@/pages/home/WaitingList";

const PAGE = 30;
type Tab = "needs" | "approve" | "other" | "saved" | "done" | "snoozed";
const TABS: Tab[] = ["needs", "approve", "other", "saved", "done", "snoozed"];

const REASONS: Record<string, string> = {
  mention: "mentioned you",
  follow: "you follow this",
  assigned: "assigned to you",
  reply: "replied to you",
  review_requested: "asks you to check",
  run: "run failed",
};

/** The reason word of a row, from the event when the plain reason says too little: a comment on
 * your item is "commented on your item", a suggested edit is "suggested an edit", a marked
 * answer is "marked an answer". */
function reasonWord(n: InboxItem): string {
  const group = runGroupOf(n);
  if (group) return runGroupWord(group); // 0.2.0: one item per run group
  const kind = n.event.kind ?? "";
  const payload = (n.event.payload ?? {}) as Record<string, unknown>;
  if (n.reason === "reply") {
    if (kind.includes("answer")) return "marked an answer";
    if (kind === "comment.added" && (payload.suggestion || payload.kind === "suggestion")) return "suggested an edit";
    if (kind === "comment.added" && !payload.reply_to_user_id && !payload.reply_to_user_ids) return "commented on your item";
  }
  return REASONS[n.reason] ?? n.reason;
}

/** The row text for the person who reads it: a check request names the result ("asks you to
 * check" is the reason word), not "Asked <your own name> to check result …". */
function rowText(n: InboxItem): string {
  const group = runGroupOf(n);
  if (group) return group.text; // "12 failed: OOM 9, killed 3"
  const text = n.event.summary ?? "";
  if (n.reason !== "review_requested") return text;
  const m = /^Asked .+? to check (?:result)?:?\s*(.+)$/.exec(text);
  return m ? m[1].replace(/^"(.*)"$/, "$1") : text;
}

function Short({ long, short }: { long: string; short: string }) {
  return (
    <>
      <span className="hidden sm:inline">{long}</span>
      <span className="sm:hidden">{short}</span>
    </>
  );
}

const SNOOZE: { preset: SnoozePreset; label: string }[] = [
  { preset: "later_today", label: "Later today" },
  { preset: "tomorrow", label: "Tomorrow" },
  { preset: "next_week", label: "Next week" },
];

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
  const raw = params.get("tab") ?? "needs";
  const tab: Tab = (TABS as string[]).includes(raw) ? (raw as Tab) : "needs";
  const project = params.get("project") ?? "";
  const [limit, setLimit] = useState(PAGE);
  useEffect(() => setLimit(PAGE), [tab, project]);
  const loggedIn = !!me?.user;
  const view: InboxView = tab === "approve" ? "needs" : tab;
  const list = useInbox({ view, project: project || undefined, limit }, loggedIn && tab !== "approve");
  const waiting = useWaitingAll(project || undefined, loggedIn && tab === "approve");
  const counts = useInboxCounts(project || undefined, loggedIn);
  const { data: projects } = useProjects("mine");
  const markAll = useMarkRead();
  const projectNames = useMemo(() => new Map((projects?.items ?? []).map((p) => [p.slug, p.name])), [projects]);

  const set = (key: string, value: string, empty: string) => {
    const next = new URLSearchParams(params);
    if (value === empty) next.delete(key);
    else next.set(key, value);
    setParams(next, { replace: true });
  };

  const items = list.data?.items ?? [];
  const groups = useMemo(() => {
    const out: { day: string; items: InboxItem[] }[] = [];
    for (const n of items) {
      const day = tab === "needs" || tab === "other" ? dayLabel(n.created_at) : "";
      const last = out[out.length - 1];
      if (last && last.day === day) last.items.push(n);
      else out.push({ day, items: [n] });
    }
    return out;
  }, [items, tab]);

  if (meLoading) return <PageSpinner />;
  if (!loggedIn)
    return (
      <EmptyState icon={<Inbox />} title="Log in to see your inbox" action={<ButtonLink to="/login" variant="primary">Log in</ButtonLink>}>
        Your inbox shows mentions, replies and what waits for you.
      </EmptyState>
    );

  const c = counts.data;
  const unreadHere = tab === "needs" ? (c?.needs ?? 0) : tab === "other" ? (c?.other ?? 0) : 0;
  const unreadIds = items.filter((n) => !n.read_at).map((n) => n.id);
  return (
    <div className="mx-auto max-w-3xl">
      <PageHeader
        title="Inbox"
        description="What needs you, and news about things you follow."
        actions={
          unreadHere > 0 && (
            <Button icon={<CheckCheck size={15} />} onClick={() => markAll.mutate(unreadIds)} loading={markAll.isPending}>
              Mark these read
            </Button>
          )
        }
      />
      <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <Tabs
          tabs={[
            // short words on phones, so all five tabs fit without scrolling
            { id: "needs", label: <Short long="Needs you" short="You" />, count: c?.needs || undefined },
            { id: "approve", label: <Short long="To approve" short="Approve" />, count: c?.to_approve || undefined },
            { id: "other", label: "Other", count: c?.other || undefined },
            { id: "saved", label: "Saved" },
            { id: "done", label: "Done" },
          ]}
          value={tab === "snoozed" ? "needs" : tab}
          onChange={(id) => set("tab", id, "needs")}
          className="min-w-0 flex-1"
        />
        <Select
          aria-label="Project"
          value={project}
          onChange={(e) => set("project", e.target.value, "")}
          placeholder="All projects"
          options={(projects?.items ?? []).map((p) => ({ value: p.slug, label: p.name }))}
          className="sm:w-48"
        />
      </div>
      <ErrorBox error={list.error ?? waiting.error ?? markAll.error} className="mb-4" />
      {tab === "approve" ? (
        waiting.isLoading ? (
          <PageSpinner />
        ) : (waiting.data?.items.length ?? 0) === 0 ? (
          <EmptyState icon={<Inbox />} title="Nothing to approve">
            Proposed decisions, suggested edits on your text and draft results of your agents show up here.
          </EmptyState>
        ) : (
          <WaitingRows items={waiting.data!.items} showProject={(slug) => (project || projectNames.size <= 1 ? undefined : (projectNames.get(slug) ?? slug))} />
        )
      ) : list.isLoading ? (
        <PageSpinner />
      ) : items.length === 0 ? (
        <Empty tab={tab} onShow={(t) => set("tab", t, "needs")} />
      ) : (
        <InboxList groups={groups} tab={tab} projectNames={project || projectNames.size <= 1 ? new Map() : projectNames} />
      )}
      {tab !== "approve" && list.data && list.data.total > items.length && (
        <div className="mt-4 text-center">
          <Button size="sm" onClick={() => setLimit((l) => l + PAGE)} loading={list.isFetching}>
            Show more
          </Button>
        </div>
      )}
      <p className="mt-6 text-center text-meta text-muted">
        {tab === "needs" && (
          <>
            <Link to="?tab=snoozed" className="underline hover:text-accent">
              Snoozed
            </Link>
            {" · "}
          </>
        )}
        Keys: J / K move, E done, H snooze until tomorrow, S save.{" "}
        <Link to="/settings#email" className="underline hover:text-accent">
          E-mail settings
        </Link>
      </p>
    </div>
  );
}

function Empty({ tab, onShow }: { tab: Tab; onShow: (t: string) => void }) {
  const text: Record<Tab, [string, string]> = {
    needs: ["You are all caught up", "Nothing needs you. News about things you follow is under Everything else."],
    approve: ["Nothing to approve", ""],
    other: ["Nothing else", "Follow a project or an item (… menu › Follow) to get news about it here."],
    saved: ["Nothing saved", "Press S on a row (or the bookmark) to keep it here."],
    done: ["Nothing done yet", "Press E on a row (or the check mark) when you are done with it."],
    snoozed: ["Nothing snoozed", "Press H on a row to hide it until tomorrow."],
  };
  const [title, body] = text[tab];
  return (
    <EmptyState icon={<Inbox />} title={title} action={tab !== "needs" ? <Button onClick={() => onShow("needs")}>Back to Needs you</Button> : undefined}>
      {body}
    </EmptyState>
  );
}

function InboxList({ groups, tab, projectNames }: { groups: { day: string; items: InboxItem[] }[]; tab: Tab; projectNames: Map<string, string> }) {
  const open = useOpenNotification();
  const { done, snooze, save } = useInboxActions();
  const [dateFor, setDateFor] = useState<InboxItem | null>(null);
  const byId = useMemo(() => new Map(groups.flatMap((g) => g.items).map((n) => [n.id, n])), [groups]);

  const markDone = useCallback(
    (n: InboxItem) => {
      if (n.done_at) {
        done.mutate({ id: n.id, done: false });
        return;
      }
      done.mutate({ id: n.id, done: true });
      showUndoToast({ message: "Done", undo: () => done.mutateAsync({ id: n.id, done: false }) });
    },
    [done],
  );
  const snoozeTo = useCallback(
    (n: InboxItem, preset: SnoozePreset) => {
      const label = SNOOZE.find((s) => s.preset === preset)?.label.toLowerCase() ?? preset;
      snooze.mutate({ id: n.id, preset });
      showUndoToast({ message: `Snoozed until ${label}`, undo: () => snooze.mutateAsync({ id: n.id, until: null }) });
    },
    [snooze],
  );
  const toggleSave = useCallback((n: InboxItem) => save.mutate({ id: n.id, saved: !n.saved_at }), [save]);

  // E / H / S on the focused row (J / K are the global row keys)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || e.shiftKey || isTyping(e)) return;
      if (document.querySelector("[role=dialog][aria-modal=true]")) return;
      const key = e.key.toLowerCase();
      if (key !== "e" && key !== "h" && key !== "s") return;
      const row = (document.activeElement as HTMLElement | null)?.closest<HTMLElement>("[data-inbox-id]");
      const n = row ? byId.get(row.dataset.inboxId ?? "") : undefined;
      if (!n) return;
      e.preventDefault();
      e.stopPropagation();
      const next = (row?.nextElementSibling as HTMLElement | null)?.querySelector<HTMLElement>("button");
      if (key === "e") markDone(n);
      if (key === "h") snoozeTo(n, "tomorrow");
      if (key === "s") toggleSave(n);
      if (key !== "s") next?.focus();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [byId, markDone, snoozeTo, toggleSave]);

  return (
    <div className="space-y-5">
      <ErrorBox error={done.error ?? snooze.error ?? save.error} />
      {groups.map((g) => (
        <section key={g.day || "all"}>
          {g.day && <h2 className="mb-1 text-sm font-semibold text-muted">{g.day}</h2>}
          <ul className="divide-y divide-line border-y border-line">
            {g.items.map((n) => (
              <InboxRow
                key={n.id}
                n={n}
                tab={tab}
                projectName={projectNames.size === 0 ? "" : (projectNames.get(n.project_slug) ?? n.project_slug)}
                onOpen={() => open(n as never)}
                onDone={() => markDone(n)}
                onSnooze={(p) => snoozeTo(n, p)}
                onPickDate={() => setDateFor(n)}
                onSave={() => toggleSave(n)}
              />
            ))}
          </ul>
        </section>
      ))}
      {dateFor && (
        <SnoozeDate
          onClose={() => setDateFor(null)}
          onPick={(until) => {
            snooze.mutate({ id: dateFor.id, until });
            showUndoToast({ message: `Snoozed until ${formatDate(until, "d MMM, HH:mm")}`, undo: () => snooze.mutateAsync({ id: dateFor.id, until: null }) });
            setDateFor(null);
          }}
        />
      )}
    </div>
  );
}

const iconBtn = "rounded-control p-1.5 text-muted hover:bg-subtle hover:text-fg focus-visible:outline-2 focus-visible:outline-accent";

function InboxRow({
  n,
  tab,
  projectName,
  onOpen,
  onDone,
  onSnooze,
  onPickDate,
  onSave,
}: {
  n: InboxItem;
  tab: Tab;
  projectName: string;
  onOpen: () => void;
  onDone: () => void;
  onSnooze: (p: SnoozePreset) => void;
  onPickDate: () => void;
  onSave: () => void;
}) {
  const unread = !n.read_at;
  return (
    <li data-row data-inbox-id={n.id} className="group flex items-start gap-1 py-1 hover:bg-subtle/50 focus-within:bg-subtle/50 sm:px-1">
      <button type="button" onClick={onOpen} className="flex min-w-0 flex-1 items-start gap-2.5 rounded-control px-2 py-1.5 text-left">
        <span className={clsx("mt-1.5 h-2 w-2 shrink-0 rounded-full", unread ? "bg-accent" : "bg-transparent")} aria-hidden />
        {unread && <span className="sr-only">Unread: </span>}
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center gap-x-1.5 text-meta text-muted">
            <ActorBadge actor={n.event.actor} size="sm" />
            <span aria-hidden>·</span>
            <span>{reasonWord(n)}</span>
          </span>
          <span className={clsx("mt-0.5 block text-sm break-words", unread ? "font-medium text-fg" : "text-fg")}>{rowText(n)}</span>
          <span className="mt-0.5 flex min-w-0 flex-wrap items-center gap-x-1.5 text-meta text-muted">
            {n.event.entity_type && n.event.entity_type !== "project" && (
              <>
                <TypeLabel>{typeLabel(n.event.entity_type)}</TypeLabel>
                <span aria-hidden>·</span>
              </>
            )}
            {projectName && (
              <>
                <span className="truncate">{projectName}</span>
                <span aria-hidden>·</span>
              </>
            )}
            <TimeAgo date={n.created_at} className="shrink-0" />
            {tab === "snoozed" && n.snooze_until && <span>· until {formatDate(n.snooze_until, "d MMM, HH:mm")}</span>}
          </span>
        </span>
      </button>
      <div className="flex shrink-0 items-center pt-1 sm:invisible sm:group-focus-within:visible sm:group-hover:visible">
        <button type="button" className={iconBtn} onClick={onDone} aria-label={n.done_at ? "Move back to the Inbox" : "Done (E)"} title={n.done_at ? "Move back to the Inbox" : "Done (E)"}>
          {n.done_at ? <Undo2 size={16} aria-hidden /> : <Check size={16} aria-hidden />}
        </button>
        <Menu
          label="Snooze (H)"
          buttonClassName={iconBtn}
          trigger={<Clock size={16} aria-hidden />}
          items={[{ heading: "Snooze until" }, ...SNOOZE.map((s) => ({ label: s.label, onClick: () => onSnooze(s.preset) })), { label: "Pick a date…", onClick: onPickDate }]}
        />
        <button type="button" className={iconBtn} onClick={onSave} aria-label={n.saved_at ? "Remove from Saved" : "Save (S)"} aria-pressed={!!n.saved_at} title={n.saved_at ? "Remove from Saved" : "Save (S)"}>
          {n.saved_at ? <BookmarkCheck size={16} className="text-accent" aria-hidden /> : <Bookmark size={16} aria-hidden />}
        </button>
      </div>
    </li>
  );
}

function SnoozeDate({ onClose, onPick }: { onClose: () => void; onPick: (iso: string) => void }) {
  const tomorrow = new Date(Date.now() + 24 * 3600 * 1000);
  tomorrow.setHours(8, 0, 0, 0);
  const pad = (x: number) => String(x).padStart(2, "0");
  const initial = `${tomorrow.getFullYear()}-${pad(tomorrow.getMonth() + 1)}-${pad(tomorrow.getDate())}T08:00`;
  const [value, setValue] = useState(initial);
  const [error, setError] = useState("");
  return (
    <Modal open onClose={onClose} title="Snooze until">
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          const d = new Date(value);
          if (Number.isNaN(d.getTime()) || d.getTime() <= Date.now()) {
            setError("Pick a time in the future.");
            return;
          }
          onPick(d.toISOString());
        }}
      >
        <Input type="datetime-local" label="Date and time" value={value} onChange={(e) => setValue(e.target.value)} autoFocus />
        {error && <p className="text-sm text-danger">{error}</p>}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="primary">
            Snooze
          </Button>
        </div>
      </form>
    </Modal>
  );
}
