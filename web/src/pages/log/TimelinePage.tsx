import clsx from "clsx";
import { addDays, addMonths, format, parseISO } from "date-fns";
import { Bot, CircleX, Clock, Footprints, Plus, Terminal, Users, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { errorMessage } from "@/api/client";
import { ENTITY_LABELS, STAGES, useCanWrite, useMembers, useProjectSlug, type ActorRef, type EntityType, type Stage } from "@/api/core";
import { fetchTimeline, useLifecycle, useTimeline, type Lifecycle, type TimelineDay, type TimelineItem } from "@/api/log";
import { ActorBadge, Avatar, Button, EmptyState, ErrorBox, PageHeader, PageSpinner, StageBadge, StatusBadge, actorName, formatDate } from "@/components";
import { groupReactions, isReactionKind } from "./reactionGroups";
import { FilterSelect, LogStepModal, formatDuration } from "./shared";

// ---------------------------------------------------------------- filters

const KIND_GROUPS: { value: string; label: string; kinds: string }[] = [
  { value: "", label: "Everything", kinds: "" },
  { value: "steps", label: "Steps", kinds: "step" },
  { value: "runs", label: "Runs", kinds: "run." },
  { value: "results", label: "Results", kinds: "finding." },
  { value: "data", label: "Data", kinds: "dataset.,pointer.,location.,annotation." },
  { value: "issues", label: "Issues", kinds: "issue." },
  { value: "ideas", label: "Ideas & brainstorm", kinds: "idea.,board.,note." },
  { value: "talk", label: "Discussions & comments", kinds: "thread.,post.,comment." },
  { value: "work", label: "Tasks, decisions, docs", kinds: "task.,decision.,meeting.,doc." },
  { value: "papers", label: "Papers", kinds: "paper.,suggestion.,radar." },
  { value: "links", label: "Links", kinds: "link." },
];

function useFilters() {
  const [params, setParams] = useSearchParams();
  const get = (k: string) => params.get(k) ?? "";
  const set = (patch: Record<string, string>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(patch)) {
      if (v) next.set(k, v);
      else next.delete(k);
    }
    setParams(next, { replace: true });
  };
  return { get, set, params };
}

// ---------------------------------------------------------------- timeline items

function ActorIcon({ actor }: { actor: ActorRef }) {
  if (actor.agent)
    return (
      <span className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-violet-soft text-violet" title={actorName(actor)}>
        <Bot size={15} />
      </span>
    );
  return <Avatar name={actor.user?.name ?? "?"} size={28} className="shrink-0" />;
}

function StepCard({ slug, item }: { slug: string; item: TimelineItem }) {
  const s = item.step!;
  return (
    <div className="min-w-0 flex-1 rounded-lg border border-line bg-surface px-3 py-2 shadow-xs">
      <div className="flex flex-wrap items-center gap-1.5">
        <Footprints size={13} className="text-muted" aria-hidden />
        <Link to={`/p/${slug}/steps/${s.id}`} className="min-w-0 font-medium break-words text-fg hover:text-accent">
          {s.title}
        </Link>
        {s.status !== "done" && <StatusBadge status={s.status} />}
        {s.source !== "web" && <span className="text-xs text-muted">via {s.source}</span>}
      </div>
      {s.why && <p className="mt-1 line-clamp-2 text-sm text-muted">{s.why}</p>}
      {s.command && (
        <div className="mt-1.5 flex items-center gap-1.5 overflow-hidden rounded bg-subtle px-2 py-1 font-mono text-xs text-fg">
          <Terminal size={11} className="shrink-0 text-muted" />
          <span className="truncate">{s.command}</span>
        </div>
      )}
      <div className="mt-1.5 flex flex-wrap items-center gap-x-2 text-xs text-muted">
        <ActorBadge actor={item.actor} size="sm" showAvatar={false} />
        {s.duration_s !== null && <span>· took {formatDuration(s.duration_s)}</span>}
        {s.exit_code !== null && s.exit_code !== 0 && <span className="text-danger">· exit {s.exit_code}</span>}
      </div>
    </div>
  );
}

function EventRow({ item }: { item: TimelineItem }) {
  return (
    <div className="min-w-0 flex-1 py-1 text-sm">
      <span className="font-medium text-fg">{actorName(item.actor)}</span>{" "}
      <span className="text-muted">{lowerFirst(item.summary)}</span>
      {item.entity && (
        <>
          {" "}
          <Link to={item.entity.url} className="text-accent underline decoration-1 underline-offset-2" title={`${ENTITY_LABELS[item.entity.type as EntityType] ?? item.entity.type}: ${item.entity.title}`}>
            open
          </Link>
        </>
      )}
    </div>
  );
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

/** Merge pages: the same UTC day can be split across two pages. */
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

/** Reactions hidden, or shown grouped per item ("Tom and 2 others reacted to …"). */
function visibleItems(items: TimelineItem[], includeReactions: boolean): TimelineItem[] {
  if (!includeReactions) return items.filter((it) => !isReactionKind(it.kind));
  return groupReactions(
    items,
    (it) => ({
      kind: it.kind,
      actor: it.actor,
      summary: it.summary,
      entityKey: `${it.event?.entity_type ?? ""}:${it.event?.entity_id ?? ""}`,
      entityTitle: it.entity?.title ?? "",
    }),
    (it, summary) => ({ ...it, summary }),
  );
}

function TimelineList({ slug, query, includeReactions }: { slug: string; query: Record<string, string>; includeReactions: boolean }) {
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
        .map((d) => ({ ...d, items: visibleItems(d.items, includeReactions) }))
        .filter((d) => d.items.length > 0),
    [data, older, includeReactions],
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
    return (
      <EmptyState icon={<Clock />} title="Nothing here yet">
        {Object.entries(query).some(([k, v]) => k !== "utc_offset_min" && v) ? "No items match these filters." : "Steps, runs, results and every other change will show up here, day by day."}
      </EmptyState>
    );
  return (
    <div className={clsx(isFetching && "opacity-80")}>
      <ol className="space-y-6">
        {days.map((d) => (
          <li key={d.date}>
            <h2 className="sticky top-14 z-[5] -mx-1 mb-2 bg-bg/95 px-1 py-1 text-sm font-semibold text-fg backdrop-blur">
              {dayLabel(d.date)} <span className="font-normal text-muted">· {d.items.length}</span>
            </h2>
            <ol className="relative space-y-2 border-l border-line pl-4 sm:ml-12 sm:pl-5">
              {d.items.map((item, i) => (
                <li key={`${item.kind}-${item.event?.id ?? item.step?.id ?? i}`} className="relative flex items-start gap-2.5">
                  <time dateTime={item.ts} className="absolute top-1.5 -left-[4.5rem] hidden w-12 text-right text-xs text-muted tabular-nums sm:block">
                    {format(new Date(item.ts), "HH:mm")}
                  </time>
                  <span className="absolute top-2.5 -left-[1.3rem] h-2 w-2 rounded-full border border-surface bg-line-strong sm:-left-[1.55rem]" aria-hidden />
                  <ActorIcon actor={item.actor} />
                  {item.step ? <StepCard slug={slug} item={item} /> : <EventRow item={item} />}
                  {item.stage && <StageBadge stage={item.stage} className="mt-1 hidden shrink-0 sm:inline-flex" />}
                </li>
              ))}
            </ol>
          </li>
        ))}
      </ol>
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

// ---------------------------------------------------------------- lifecycle swimlanes

function bucketEnd(start: string, bucket: Lifecycle["bucket"]): string {
  const d = parseISO(start);
  const end = bucket === "day" ? addDays(d, 1) : bucket === "week" ? addDays(d, 7) : addMonths(d, 1);
  return format(end, "yyyy-MM-dd");
}

function bucketLabel(start: string, bucket: Lifecycle["bucket"]): string {
  const d = parseISO(start);
  return bucket === "month" ? format(d, "MMM yy") : format(d, "d MMM");
}

function Swimlanes({ slug, onPick }: { slug: string; onPick: (stage: Stage, since?: string, until?: string) => void }) {
  const [bucket, setBucket] = useState<Lifecycle["bucket"]>("week");
  const [who, setWho] = useState("");
  const { data, isLoading, error } = useLifecycle(slug, { bucket, actor_kind: who });
  if (isLoading) return <PageSpinner />;
  if (error) return <ErrorBox error={error} />;
  if (!data) return null;
  const max = Math.max(1, ...data.lanes.flatMap((l) => l.counts));
  const active = data.lanes.filter((l) => l.steps + l.events > 0);
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end gap-2">
        <FilterSelect
          width="sm:w-32"
          aria-label="Time bucket"
          value={bucket}
          onChange={(e) => setBucket(e.target.value as Lifecycle["bucket"])}
          options={[
            { value: "day", label: "By day" },
            { value: "week", label: "By week" },
            { value: "month", label: "By month" },
          ]}
        />
        <FilterSelect
          width="sm:w-52"
          aria-label="People or agents"
          value={who}
          onChange={(e) => setWho(e.target.value)}
          options={[
            { value: "", label: "People and agents" },
            { value: "user", label: "People only" },
            { value: "agent", label: "Agents only" },
          ]}
        />
        <p className="text-xs text-muted">Each row is a stage of the project, from data to release. Darker cells mean more work. Click a cell to see it in the timeline.</p>
      </div>

      {/* flow of stages */}
      <ol className="flex snap-x gap-2 overflow-x-auto pb-2">
        {data.lanes.map((l) => {
          const empty = l.steps + l.events === 0;
          return (
            <li key={l.stage} className={clsx("w-44 shrink-0 snap-start rounded-lg border p-3", empty ? "border-dashed border-line bg-transparent" : "border-line bg-surface shadow-xs")}>
              <button type="button" onClick={() => onPick(l.stage)} className="flex w-full items-center justify-between gap-2 text-left">
                <StageBadge stage={l.stage} />
                <span className="text-xs text-muted">{l.steps} step{l.steps === 1 ? "" : "s"}</span>
              </button>
              {empty ? (
                <p className="mt-2 text-xs text-muted">Nothing yet.</p>
              ) : (
                <>
                  <div className="mt-2 flex gap-2 text-xs">
                    {l.done > 0 && <span className="text-ok">{l.done} done</span>}
                    {l.running > 0 && <span className="text-warn">{l.running} running</span>}
                    {l.failed > 0 && <span className="text-danger">{l.failed} failed</span>}
                    {l.events > 0 && <span className="text-muted">{l.events} other</span>}
                  </div>
                  {l.last && <p className="mt-1 text-xs text-muted">last {formatDate(l.last)}</p>}
                  <ul className="mt-2 space-y-1">
                    {l.recent.slice(0, 3).map((s) => (
                      <li key={s.id} className="truncate text-xs">
                        <Link to={`/p/${slug}/steps/${s.id}`} className="text-fg hover:text-accent" title={s.title}>
                          {s.title}
                        </Link>
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </li>
          );
        })}
      </ol>

      {active.length === 0 ? (
        <EmptyState icon={<Footprints />} title="No stage activity yet">
          Log steps with a stage (data, train, eval, write, …) to see the project move through its lifecycle.
        </EmptyState>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-line bg-surface">
          <table className="text-xs">
            <thead>
              <tr>
                <th className="sticky left-0 z-[1] bg-surface px-3 py-2 text-left font-medium text-muted">Stage</th>
                {data.buckets.map((b) => (
                  <th key={b} className="min-w-9 px-0.5 py-2 text-center font-normal whitespace-nowrap text-muted">
                    <span className="inline-block origin-bottom-left">{bucketLabel(b, data.bucket)}</span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {data.lanes.map((l) => (
                <tr key={l.stage} className="border-t border-line">
                  <th scope="row" className="sticky left-0 z-[1] bg-surface px-3 py-1.5 text-left font-normal">
                    <StageBadge stage={l.stage} />
                  </th>
                  {l.counts.map((c, i) => {
                    const pct = c ? 15 + Math.round((c / max) * 75) : 0;
                    return (
                      <td key={i} className="px-0.5 py-1">
                        <button
                          type="button"
                          disabled={!c}
                          onClick={() => onPick(l.stage, data.buckets[i], bucketEnd(data.buckets[i], data.bucket))}
                          title={`${l.stage}, ${bucketLabel(data.buckets[i], data.bucket)}: ${c} item${c === 1 ? "" : "s"}`}
                          className={clsx("block h-7 w-full min-w-8 rounded text-meta tabular-nums", c ? clsx("cursor-pointer hover:ring-2 hover:ring-accent", pct >= 55 ? "font-medium text-accent-fg" : "text-fg") : "bg-subtle/60 text-transparent")}
                          style={c ? { background: `color-mix(in oklab, var(--c-accent) ${pct}%, transparent)` } : undefined}
                        >
                          {c || ""}
                        </button>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- page

export default function TimelinePage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const members = useMembers(slug);
  const { get, set } = useFilters();
  const view = get("view") || "timeline";
  const [logging, setLogging] = useState(false);
  const stage = get("stage");
  const kindGroup = get("kind");
  const who = get("who"); // "" | user | agent
  const actor = get("actor");
  const since = get("since");
  const until = get("until");
  const q = get("q");
  // reactions are noise in a log: off unless asked for (PLAN B1)
  const includeReactions = get("reactions") === "1";
  // "What did not work": only failed or abandoned step cards (GET /timeline?step_status=).
  const notWorked = get("steps") === "failed";
  const query = {
    step_status: notWorked ? "failed,abandoned" : "",
    stage,
    kind: KIND_GROUPS.find((k) => k.value === kindGroup)?.kinds ?? "",
    actor_kind: who,
    actor,
    since,
    until,
    q,
    utc_offset_min: String(-new Date().getTimezoneOffset()),
  };
  const anyFilter = !!(stage || kindGroup || who || actor || since || until || q || notWorked);

  const actorOptions = [
    { value: "", label: "Anyone" },
    ...(members.data ?? []).map((m) => ({ value: m.user.id, label: m.user.name })),
  ];

  return (
    <div>
      <PageHeader
        title={view === "lifecycle" ? "Stages" : "Log"}
        description={
          view === "lifecycle"
            ? "How much happened in each stage of the project, week by week. Click a cell to see that part of the log."
            : "Everything that happened in this project, day by day: steps, runs, results, data, ideas and talk, by people and agents."
        }
        actions={
          <>
            <Button
              icon={<CircleX size={15} />}
              aria-pressed={notWorked}
              className={clsx(notWorked && "border-danger/50 bg-danger-soft text-danger")}
              title="Show only steps that failed or were abandoned: check them before you try the same thing"
              onClick={() => set({ steps: notWorked ? "" : "failed", view: "" })}
            >
              What did not work
            </Button>
            {canWrite && (
              <Button variant="primary" icon={<Plus size={15} />} onClick={() => setLogging(true)}>
                Log a step
              </Button>
            )}
          </>
        }
      />
      {view === "lifecycle" ? (
        <Swimlanes slug={slug} onPick={(s, from, to) => set({ view: "", stage: s, since: from ?? "", until: to ?? "" })} />
      ) : (
        <>
          <div className="mb-4 flex flex-wrap items-end gap-2">
            <FilterSelect width="sm:w-32" aria-label="Stage" value={stage} onChange={(e) => set({ stage: e.target.value })} options={[{ value: "", label: "All stages" }, ...STAGES.map((s) => ({ value: s, label: s }))]} />
            <FilterSelect width="sm:w-48" aria-label="Kind" value={kindGroup} onChange={(e) => set({ kind: e.target.value })} options={KIND_GROUPS.map(({ value, label }) => ({ value, label }))} />
            <div className="flex rounded-md border border-line bg-surface p-0.5" role="group" aria-label="People or agents">
              {[
                { v: "", label: "All", icon: null },
                { v: "user", label: "People", icon: <Users size={13} /> },
                { v: "agent", label: "Agents", icon: <Bot size={13} /> },
              ].map((o) => (
                <button key={o.v} type="button" aria-pressed={who === o.v} onClick={() => set({ who: o.v })} className={clsx("inline-flex items-center gap-1 rounded px-2 py-1 text-xs", who === o.v ? "bg-subtle font-medium text-fg" : "text-muted hover:text-fg")}>
                  {o.icon}
                  {o.label}
                </button>
              ))}
            </div>
            <FilterSelect width="sm:w-40" aria-label="Person" value={actor} onChange={(e) => set({ actor: e.target.value })} options={actorOptions} />
            <input
              type="search"
              defaultValue={q}
              onKeyDown={(e) => e.key === "Enter" && set({ q: (e.target as HTMLInputElement).value.trim() })}
              onBlur={(e) => e.target.value.trim() !== q && set({ q: e.target.value.trim() })}
              placeholder="Search…"
              aria-label="Search the timeline"
              className="h-9 min-w-32 flex-1 rounded-md border border-line bg-surface px-3 text-sm text-fg outline-none placeholder:text-muted focus:border-accent"
            />
            <label className="inline-flex h-9 items-center gap-1.5 text-xs text-muted">
              <input type="checkbox" checked={includeReactions} onChange={(e) => set({ reactions: e.target.checked ? "1" : "" })} className="accent-[var(--c-accent)]" />
              Include reactions
            </label>
          </div>
          {anyFilter && (
            <div className="mb-4 flex flex-wrap items-center gap-2 text-xs text-muted">
              {notWorked && (
                <span className="inline-flex items-center gap-1 rounded-full bg-danger-soft px-2 py-0.5 text-danger">
                  Only failed or abandoned steps
                  <Link to={`/p/${slug}/steps?status=failed,abandoned${stage ? `&stage=${stage}` : ""}`} className="underline">
                    as a list
                  </Link>
                  <button type="button" onClick={() => set({ steps: "" })} aria-label="Show everything again">
                    <X size={11} />
                  </button>
                </span>
              )}
              {(since || until) && (
                <span className="inline-flex items-center gap-1 rounded-full bg-accent-soft px-2 py-0.5 text-accent">
                  {since && formatDate(since)} – {until && formatDate(addDays(parseISO(until), -1))}
                  <button type="button" onClick={() => set({ since: "", until: "" })} aria-label="Clear dates">
                    <X size={11} />
                  </button>
                </span>
              )}
              <button type="button" onClick={() => set({ stage: "", kind: "", who: "", actor: "", since: "", until: "", q: "", steps: "" })} className="text-accent hover:underline">
                Clear all filters
              </button>
            </div>
          )}
          <TimelineList slug={slug} query={query} includeReactions={includeReactions} />
        </>
      )}
      <LogStepModal projectSlug={slug} open={logging} onClose={() => setLogging(false)} defaults={{ stage: (stage || undefined) as Stage | undefined }} />
    </div>
  );
}
