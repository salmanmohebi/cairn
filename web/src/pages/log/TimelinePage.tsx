/**
 * Log (a Full Cairn row, and the "All activity" link of Home): everything that happened in the
 * project, day by day. Two filters: the time range (Today / 7 days / 30 days / All) and who did
 * it (everyone, people, agents or one person), plus a search box.
 */
import clsx from "clsx";
import { addDays, format, parseISO, startOfDay } from "date-fns";
import { Bot, Plus, Terminal } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { errorMessage } from "@/api/client";
import { ENTITY_LABELS, useCanWrite, useMembers, useProjectSlug, type ActorRef, type EntityType } from "@/api/core";
import { fetchTimeline, useTimeline, type TimelineDay, type TimelineItem } from "@/api/log";
import { Avatar, Button, ErrorBox, PageHeader, PageSpinner, Select, StatusBadge, actorName } from "@/components";
import { LiteEmpty, LiteSearch, Segmented } from "@/layout/LiteParts";
import { FullNote } from "@/pages/guide/FullNote";
import { LogStepModal, formatDuration, sourceNote } from "./shared";

type Range = "today" | "7d" | "30d" | "all";
const RANGES: { value: Range; label: string; days: number | null }[] = [
  { value: "today", label: "Today", days: 0 },
  { value: "7d", label: "7 days", days: 6 },
  { value: "30d", label: "30 days", days: 29 },
  { value: "all", label: "All", days: null },
];

/** Reactions are not shown in the Log (old projects still have their events). */
const isReaction = (kind: string) => kind.startsWith("reaction.");

export default function TimelinePage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const members = useMembers(slug);
  const [params, setParams] = useSearchParams();
  const [logging, setLogging] = useState(false);
  const set = (k: string, v: string) => {
    const next = new URLSearchParams(params);
    if (v) next.set(k, v);
    else next.delete(k);
    next.delete("view"); // the old "Stages" view is gone
    setParams(next, { replace: true });
  };
  const range = (RANGES.find((r) => r.value === params.get("range"))?.value ?? "all") as Range;
  const who = params.get("who") ?? ""; // "" | user | agent | <user id>
  const q = params.get("q") ?? "";

  const days = RANGES.find((r) => r.value === range)?.days ?? null;
  // computed once per range choice, so the query key stays the same while the page is open
  const since = useMemo(() => (days === null ? "" : startOfDay(addDays(new Date(), -days)).toISOString()), [days]);
  const query: Record<string, string> = {
    since,
    actor_kind: who === "user" || who === "agent" ? who : "",
    actor: who && who !== "user" && who !== "agent" ? who : "",
    q,
    utc_offset_min: String(-new Date().getTimezoneOffset()),
  };
  const filtered = range !== "all" || !!who || !!q;

  const whoOptions = [
    { value: "", label: "Everyone" },
    { value: "user", label: "People" },
    { value: "agent", label: "Agents" },
    ...(members.data ?? []).map((m) => ({ value: m.user.id, label: m.user.name })),
  ];

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="Log"
        description="Everything that happened in this project, day by day: steps, runs, results, data, ideas and talk, by people and agents."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={15} />} onClick={() => setLogging(true)}>
              Log a step
            </Button>
          )
        }
      />
      <FullNote />
      <div className="mb-6 flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center">
        <Segmented label="Time range" value={range} onChange={(v) => set("range", v === "all" ? "" : v)} options={RANGES.map(({ value, label }) => ({ value, label }))} />
        <Select aria-label="Who" className="h-8! text-sm sm:w-44" value={who} onChange={(e) => set("who", e.target.value)} options={whoOptions} />
        <LiteSearch value={q} onChange={(v) => set("q", v)} placeholder="Search the log" className="sm:ml-auto sm:w-56" />
      </div>
      <DayList slug={slug} query={query} filtered={filtered} />
      <LogStepModal projectSlug={slug} open={logging} onClose={() => setLogging(false)} />
    </div>
  );
}

function DayList({ slug, query, filtered }: { slug: string; query: Record<string, string>; filtered: boolean }) {
  const { data, isLoading, error, isFetching } = useTimeline(slug, query);
  const [older, setOlder] = useState<TimelineDay[][]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState<string | null>(null);
  const key = JSON.stringify(query);
  useEffect(() => {
    setOlder([]);
    setCursor(null);
    setMoreError(null);
  }, [key]);
  const next = older.length ? cursor : (data?.next_before ?? null);
  const days = useMemo(
    () =>
      mergeDays([data?.days ?? [], ...older])
        .map((d) => ({ ...d, items: foldRepeats(d.items.filter((it) => !isReaction(it.kind))) }))
        .filter((d) => d.items.length > 0),
    [data, older],
  );

  const loadMore = async () => {
    if (!next) return;
    setLoadingMore(true);
    setMoreError(null);
    try {
      const page = await fetchTimeline(slug, { ...query, before: next });
      setOlder((o) => [...o, page.days]);
      setCursor(page.next_before);
    } catch (e) {
      setMoreError(errorMessage(e));
    } finally {
      setLoadingMore(false);
    }
  };

  if (isLoading) return <PageSpinner />;
  if (error) return <ErrorBox error={error} />;
  if (days.length === 0)
    return <LiteEmpty>{filtered ? "Nothing matches these filters." : "Nothing here yet. Steps, runs, results and every other change show up here, day by day."}</LiteEmpty>;
  return (
    <div className={clsx(isFetching && "opacity-80")}>
      {days.map((d) => (
        <section key={d.date} className="mt-8 first:mt-0" aria-label={dayLabel(d.date)}>
          <h2 className="mb-2 text-section text-fg">
            {dayLabel(d.date)}
            <span className="ml-2 text-sm font-normal text-muted">{d.items.length}</span>
          </h2>
          <ul className="divide-y divide-line border-y border-line">
            {d.items.map((item, i) => (
              <li key={`${item.kind}-${item.event?.id ?? item.step?.id ?? i}`} className="flex items-start gap-3 py-2.5 sm:px-2">
                <time dateTime={item.ts} className="w-11 shrink-0 pt-0.5 text-meta text-muted tabular-nums">
                  {format(new Date(item.ts), "HH:mm")}
                </time>
                <ActorIcon actor={item.actor} />
                {item.step ? <StepLine slug={slug} item={item} /> : <EventLine slug={slug} item={item} times={item.times} />}
              </li>
            ))}
          </ul>
        </section>
      ))}
      {next && (
        <div className="mt-6 text-center">
          <Button variant="ghost" loading={loadingMore} onClick={loadMore}>
            Load older
          </Button>
        </div>
      )}
      <ErrorBox error={moreError} className="mt-3" />
    </div>
  );
}

function ActorIcon({ actor }: { actor: ActorRef }) {
  if (actor.agent)
    return (
      <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-violet-soft text-violet" title={actorName(actor)}>
        <Bot size={13} aria-hidden />
      </span>
    );
  return <Avatar name={actor.user?.name ?? "?"} size={24} className="shrink-0" />;
}

function StepLine({ slug, item }: { slug: string; item: TimelineItem }) {
  const s = item.step!;
  return (
    <div className="min-w-0 flex-1 text-sm">
      <p>
        <span className="font-medium text-fg">{actorName(item.actor)}</span> <span className="text-muted">logged a step</span>{" "}
        <Link to={`/p/${slug}/steps/${s.id}`} className="font-medium break-words text-fg hover:text-accent">
          {s.title}
        </Link>
        {s.status !== "done" && <StatusBadge status={s.status} className="ml-2 align-middle" />}
      </p>
      {s.why && <p className="mt-0.5 line-clamp-1 text-muted">{s.why}</p>}
      {s.command && (
        <p className="mt-1 flex items-center gap-1.5 overflow-hidden font-mono text-xs text-muted">
          <Terminal size={11} className="shrink-0" aria-hidden />
          <span className="truncate">{s.command}</span>
        </p>
      )}
      {(s.duration_s !== null || (s.exit_code !== null && s.exit_code !== 0) || s.source !== "web") && (
        <p className="mt-0.5 flex flex-wrap gap-x-2 text-meta text-muted">
          {sourceNote(s.source) && <span>{sourceNote(s.source)}</span>}
          {s.duration_s !== null && <span>took {formatDuration(s.duration_s)}</span>}
          {s.exit_code !== null && s.exit_code !== 0 && <span className="text-danger">exit {s.exit_code}</span>}
        </p>
      )}
    </div>
  );
}

/** One event: who, then what (the text is the link to the item, when there is one). */
function EventLine({ slug, item, times }: { slug: string; item: TimelineItem; times?: number }) {
  const text = lowerFirst(item.summary);
  // agent work sessions (D6): the wrap-up and the review open the session card
  const payload = (item.event?.payload ?? {}) as Record<string, unknown>;
  const session = item.kind.startsWith("session.") ? String(payload.session ?? payload.about ?? "") : "";
  return (
    <p className="min-w-0 flex-1 text-sm">
      <span className="font-medium text-fg">{actorName(item.actor)}</span>{" "}
      {session ? (
        <Link to={`/p/${slug}/agents?session=${session}`} className="text-muted underline decoration-line-strong underline-offset-2 hover:text-accent hover:decoration-accent">
          {text}
        </Link>
      ) : item.entity ? (
        <Link to={item.entity.url} className="text-muted underline decoration-line-strong underline-offset-2 hover:text-accent hover:decoration-accent" title={`${ENTITY_LABELS[item.entity.type as EntityType] ?? item.entity.type}: ${item.entity.title}`}>
          {text}
        </Link>
      ) : (
        <span className="text-muted">{text}</span>
      )}
      {times && times > 1 && <span className="text-muted"> ({times} times)</span>}
    </p>
  );
}

/** Fold the same change by the same person on the same item within 15 minutes into one row
 * ("edited the file status.md (3 times)"). Items are newest first. */
function foldRepeats(items: TimelineItem[]): (TimelineItem & { times?: number })[] {
  const out: (TimelineItem & { times?: number })[] = [];
  for (const it of items) {
    const last = out[out.length - 1];
    if (
      last &&
      !it.step &&
      !last.step &&
      it.kind === last.kind &&
      it.summary === last.summary &&
      actorName(it.actor) === actorName(last.actor) &&
      Math.abs(new Date(last.ts).getTime() - new Date(it.ts).getTime()) <= 15 * 60_000
    ) {
      last.times = (last.times ?? 1) + 1;
      continue;
    }
    out.push({ ...it });
  }
  return out;
}

function lowerFirst(s: string): string {
  return s ? s[0].toLowerCase() + s.slice(1) : s;
}

function dayLabel(d: string): string {
  const date = parseISO(d);
  const today = new Date();
  const iso = (x: Date) => format(x, "yyyy-MM-dd");
  if (d === iso(today)) return "Today";
  if (d === iso(addDays(today, -1))) return "Yesterday";
  return format(date, date.getFullYear() === today.getFullYear() ? "EEEE d MMMM" : "EEEE d MMMM yyyy");
}

/** Merge pages: the same day can be split across two pages. */
function mergeDays(pages: TimelineDay[][]): TimelineDay[] {
  const out: TimelineDay[] = [];
  for (const days of pages)
    for (const d of days) {
      const last = out[out.length - 1];
      if (last && last.date === d.date) last.items = [...last.items, ...d.items];
      else out.push({ date: d.date, items: [...d.items] });
    }
  return out;
}
