import { useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { Activity as ActivityIcon, Bot, Pause, Play, Users } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router";
import { ENTITY_LABELS, useProjectSlug, type ActorRef, type EntityType } from "@/api/core";
import { useActivity, useActivityStream, type ActiveActor, type ActivityItem, type StreamState } from "@/api/log";
import { Avatar, Badge, Button, Card, EmptyState, ErrorBox, PageHeader, PageSpinner, StageBadge, TimeAgo, actorName } from "@/components";
import { groupReactions, isReactionKind } from "./reactionGroups";

const MAX_ITEMS = 300;

function actorKey(a: ActorRef): string {
  return `${a.user?.id ?? ""}|${a.agent?.id ?? ""}`;
}

function ActorIcon({ actor, size = 32 }: { actor: ActorRef; size?: number }) {
  if (actor.agent)
    return (
      <span className="inline-flex shrink-0 items-center justify-center rounded-full bg-violet-soft text-violet" style={{ width: size, height: size }} title={actorName(actor)}>
        <Bot size={size * 0.5} />
      </span>
    );
  return <Avatar name={actor.user?.name ?? "?"} size={size} className="shrink-0" />;
}

function LiveDot({ state }: { state: StreamState }) {
  const label = { connecting: "Connecting…", live: "Live", reconnecting: "Reconnecting…", off: "Paused" }[state];
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-2.5 py-1 text-xs text-fg" aria-live="polite">
      <span className="relative flex h-2 w-2">
        {state === "live" && <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-ok opacity-60" />}
        <span className={clsx("relative inline-flex h-2 w-2 rounded-full", state === "live" ? "bg-ok" : state === "off" ? "bg-line-strong" : "bg-warn")} />
      </span>
      {label}
    </span>
  );
}

function verb(kind: string): string {
  const [, v] = kind.split(".");
  return (v ?? kind).replace(/_/g, " ");
}

function FeedItem({ item, fresh }: { item: ActivityItem; fresh: boolean }) {
  const e = item.event;
  const type = (item.entity?.type ?? e.entity_type) as EntityType;
  return (
    <li className={clsx("flex items-start gap-3 px-4 py-3 transition-colors duration-1000", fresh ? "bg-accent-soft" : "bg-transparent")}>
      <ActorIcon actor={e.actor} />
      <div className="min-w-0 flex-1">
        <p className="text-sm text-fg">
          <span className="font-medium">{actorName(e.actor)}</span> <span className="text-muted">{e.summary.charAt(0).toLowerCase() + e.summary.slice(1)}</span>
        </p>
        <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted">
          <TimeAgo date={e.ts} />
          <Badge>{ENTITY_LABELS[type] ?? e.entity_type} · {verb(e.kind)}</Badge>
          {e.stage && <StageBadge stage={e.stage} />}
          {item.entity && (
            <Link to={item.entity.url} className="max-w-full truncate text-accent hover:underline">
              {item.entity.title}
            </Link>
          )}
        </div>
      </div>
    </li>
  );
}

function ActiveNow({ active }: { active: ActiveActor[] }) {
  const people = active.filter((a) => !a.actor.agent);
  const agents = active.filter((a) => a.actor.agent);
  const group = (title: string, icon: React.ReactNode, list: ActiveActor[]) => (
    <div>
      <h3 className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-muted">
        {icon} {title} <span className="font-normal">{list.length}</span>
      </h3>
      {list.length === 0 ? (
        <p className="text-sm text-muted">Nobody right now.</p>
      ) : (
        <ul className="space-y-3">
          {list.map((a) => (
            <li key={actorKey(a.actor)} className="flex items-start gap-2.5">
              <ActorIcon actor={a.actor} size={28} />
              <div className="min-w-0">
                <div className="truncate text-sm font-medium text-fg">{actorName(a.actor)}</div>
                <div className="truncate text-xs text-muted" title={a.last_summary}>
                  {a.last_summary}
                </div>
                <div className="text-xs text-muted">
                  <TimeAgo date={a.last_ts} /> · {a.count} action{a.count === 1 ? "" : "s"}
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
  return (
    <Card title="Active in the last 30 minutes">
      <div className="space-y-5">
        {group("People", <Users size={12} />, people)}
        {group("Agents", <Bot size={12} />, agents)}
      </div>
    </Card>
  );
}

export default function ActivityPage() {
  const slug = useProjectSlug();
  const qc = useQueryClient();
  const [who, setWho] = useState<"" | "user" | "agent">("");
  const [paused, setPaused] = useState(false);
  // reactions are off unless asked for, and grouped per item when on (PLAN B1)
  const [withReactions, setWithReactions] = useState(false);
  const { data, isLoading, error } = useActivity(slug);
  const [startSeq, setStartSeq] = useState<number | null>(null);
  const [live, setLive] = useState<ActivityItem[]>([]);
  const [fresh, setFresh] = useState<Set<string>>(new Set());

  // the stream starts after the first page we loaded, once
  useEffect(() => {
    if (data && startSeq === null) setStartSeq(data.last_seq);
  }, [data, startSeq]);
  useEffect(() => {
    setStartSeq(null);
    setLive([]);
  }, [slug]);

  const onEvent = useCallback(
    (item: ActivityItem) => {
      setLive((cur) => (cur.some((x) => x.event.id === item.event.id) ? cur : [item, ...cur].slice(0, MAX_ITEMS)));
      setFresh((s) => new Set(s).add(item.event.id));
      window.setTimeout(
        () =>
          setFresh((s) => {
            const n = new Set(s);
            n.delete(item.event.id);
            return n;
          }),
        2500,
      );
      // other pages of this project now have new data
      qc.invalidateQueries({ queryKey: ["project", slug, "log", "timeline"] });
    },
    [qc, slug],
  );
  const state = useActivityStream(slug, startSeq, onEvent, !paused);

  const items = useMemo(() => {
    const seen = new Set<string>();
    const all: ActivityItem[] = [];
    for (const it of [...live, ...(data?.items ?? [])]) {
      if (seen.has(it.event.id)) continue;
      seen.add(it.event.id);
      all.push(it);
    }
    all.sort((a, b) => b.event.seq - a.event.seq);
    const mine = all.filter((i) => (who === "agent" ? !!i.event.actor.agent : who === "user" ? !i.event.actor.agent : true));
    if (!withReactions) return mine.filter((i) => !isReactionKind(i.event.kind));
    return groupReactions(
      mine,
      (i) => ({
        kind: i.event.kind,
        actor: i.event.actor,
        summary: i.event.summary,
        entityKey: `${i.event.entity_type}:${i.event.entity_id}`,
        entityTitle: i.entity?.title ?? "",
      }),
      (i, summary) => ({ ...i, event: { ...i.event, summary } }),
    );
  }, [live, data, who, withReactions]);

  const active = useMemo(() => {
    const map = new Map<string, ActiveActor>();
    for (const a of data?.active ?? []) map.set(actorKey(a.actor), { ...a });
    const since = Date.now() - 30 * 60_000;
    for (const it of [...live].reverse()) {
      const e = it.event;
      if (!e.actor.user && !e.actor.agent) continue;
      if (new Date(e.ts).getTime() < since) continue;
      const k = actorKey(e.actor);
      const cur = map.get(k);
      map.set(k, { actor: e.actor, last_ts: e.ts, last_summary: e.summary, count: (cur?.count ?? 0) + 1 });
    }
    return [...map.values()].sort((a, b) => b.last_ts.localeCompare(a.last_ts));
  }, [data, live]);

  return (
    <div>
      <PageHeader
        title="Live"
        description="What people and agents are doing in this project right now."
        badges={<LiveDot state={paused ? "off" : state} />}
        actions={
          <Button icon={paused ? <Play size={14} /> : <Pause size={14} />} onClick={() => setPaused(!paused)}>
            {paused ? "Resume" : "Pause"}
          </Button>
        }
      />
      <ErrorBox error={error} />
      {isLoading ? (
        <PageSpinner />
      ) : (
        <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_18rem]">
          <div className="min-w-0">
            <div className="mb-3 flex rounded-md border border-line bg-surface p-0.5 sm:inline-flex" role="group" aria-label="Show">
              {(
                [
                  ["", "Everyone", null],
                  ["user", "People", <Users key="u" size={13} />],
                  ["agent", "Agents", <Bot key="a" size={13} />],
                ] as const
              ).map(([v, label, icon]) => (
                <button key={v} type="button" aria-pressed={who === v} onClick={() => setWho(v)} className={clsx("inline-flex flex-1 items-center justify-center gap-1 rounded px-3 py-1 text-xs sm:flex-none", who === v ? "bg-subtle font-medium text-fg" : "text-muted hover:text-fg")}>
                  {icon}
                  {label}
                </button>
              ))}
            </div>
            <label className="mb-3 ml-0 inline-flex items-center gap-1.5 text-xs text-muted sm:ml-3">
              <input type="checkbox" checked={withReactions} onChange={(e) => setWithReactions(e.target.checked)} className="accent-[var(--c-accent)]" />
              Include reactions
            </label>
            {items.length === 0 ? (
              <EmptyState icon={<ActivityIcon />} title="Quiet for now">
                New steps, results, comments and changes appear here the moment they happen, from people and from agents.
              </EmptyState>
            ) : (
              <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
                {items.map((it) => (
                  <FeedItem key={it.event.id} item={it} fresh={fresh.has(it.event.id)} />
                ))}
              </ul>
            )}
            {items.length > 0 && (
              <p className="mt-3 text-center text-xs text-muted">
                Older activity is in the <Link to={`/p/${slug}/timeline`} className="text-accent hover:underline">log</Link>.
              </p>
            )}
          </div>
          <aside className="min-w-0">
            <ActiveNow active={active} />
          </aside>
        </div>
      )}
    </div>
  );
}
