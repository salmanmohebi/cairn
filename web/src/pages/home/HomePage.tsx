/**
 * Home: one calm page, the same in Lite and Full.
 * 1. "Get started": a short checklist while a new project is set up (editors; can be hidden).
 * 2. "Start here": the project's welcome text (editors can write and edit it here).
 * 3. "Your first week": a new member's short list that ticks itself off (can be hidden).
 * 4. "For you": what waits for you (agent proposals with Accept / Decline), your checks,
 *    mentions, failed runs, tasks and issues, and at most 3 tidy-up items. Only when there are some.
 * 5. "Doing now": people and agents and what they work on right now. Hidden when empty.
 * 6. "Where we stand": the summary and the chain data -> runs -> results (data now, the best
 *    run of each group, results with where they come from), and the open questions as one link,
 *    from GET /status (the same data the agents get).
 * 7. "Loose ends": small gaps in the record from fixed rules (a result without evidence, an
 *    untested idea, ...), max 5 rows, one action each and Ignore; one closed line when empty.
 *    "Where we stand" also says, in one line, when an item may be wrong because something it
 *    rests on has a problem (GET /suspect).
 * 8. "What changed": "Since Tue: 2 results, 1 decision, …" with the items that touch your work
 *    first and "Mark all seen"; otherwise the latest ideas, results, questions, decisions and
 *    issues, with a link to the full log ("All activity").
 */
import clsx from "clsx";
import { AlertTriangle, ArrowUp, Bug, Check, ChevronDown, Circle, Lightbulb, MessagesSquare, Scale, Sparkles, type LucideIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useProject, useProjectSlug, useUpdateProject, type Project } from "@/api/core";
import { useStatus, useStatusText, type StatusItem } from "@/api/status";
import { useFeed, useFeedLive, type FeedItem, type FeedType } from "@/api/talk";
import { ActorBadge, Button, ErrorBox, Markdown, PageHeader, PageSpinner, Textarea, TimeAgo } from "@/components";
import { formatDate } from "@/components/TimeAgo";
import { useCollapsed } from "@/components/collapse";
import { LiteEmpty, LiteLink, LiteSection, plainText } from "@/layout/LiteParts";
import { NewHereCard } from "@/pages/agents/NewHereCard";
import { openNewItem } from "@/layout/newItem";
import { TrustChip, useTrust } from "@/components/TrustChip";
import { DoingNowSection } from "./DoingNow";
import { LooseEndsSection } from "./LooseEnds";
import { useSuspect } from "./looseEndsApi";
import { markHomeSeen, useFirstWeekTick, useHomeSummary, useMarkAllSeen, useSetChecklist, useTickFirstWeek, type Checklist, type ChecklistItem, type FirstWeek, type HomeSummary, type SinceVisit, type TidyItem } from "./homeSummary";
import { WaitingRows } from "./WaitingList";

export default function HomePage() {
  const slug = useProjectSlug();
  const { data: project } = useProject(slug);
  const member = !!project?.my_role && project.my_role !== "guest";
  const summary = useHomeSummary(slug);
  const summaryLoaded = summary.data !== undefined;
  const isMember = !!summary.data?.member;
  useEffect(() => {
    if (summaryLoaded && isMember) void markHomeSeen(slug);
  }, [slug, summaryLoaded, isMember]);
  // "Write the Start here" (Get started) opens the editor of the Start here box
  // (also opened by the link /p/<slug>?edit=start-here)
  const [params] = useSearchParams();
  const [editStart, setEditStart] = useState(() => params.get("edit") === "start-here");

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader title={project?.name ?? "Home"} description={project?.description || undefined} />
      {summary.data?.checklist.show && <GetStarted slug={slug} checklist={summary.data.checklist} onStartHere={() => setEditStart(true)} />}
      {project && summaryLoaded && (project.start_here || (editStart && project.can_write)) && (
        <StartHere project={project} editing={editStart && project.can_write} setEditing={setEditStart} firstVisit={!summary.data?.last_seen_at} />
      )}
      <NewHereCard slug={slug} />
      {summary.data?.first_week?.show && <FirstWeekList slug={slug} week={summary.data.first_week} />}
      {summary.data && <ForYou slug={slug} summary={summary.data} />}
      <DoingNowSection data={summary.data?.doing_now} />
      {member && <WhereWeStand slug={slug} />}
      {member && <LooseEndsSection slug={slug} canWrite={!!project?.can_write} />}
      <WhatChanged slug={slug} since={summary.data?.since ?? null} />
    </div>
  );
}

// ---------------------------------------------------------------- get started

/** What each checklist step does here (the server's own link is the fallback). */
function stepAction(slug: string, item: ChecklistItem, onStartHere: () => void): { to?: string; run?: () => void } {
  switch (item.key) {
    case "start_here":
      return { run: onStartHere };
    case "invite":
      return { to: `/p/${slug}/settings/sharing` };
    case "agent":
      return { to: `/agents/connect?project=${slug}` };
    case "dataset":
      return { run: () => openNewItem("dataset") };
    case "result":
      return { run: () => openNewItem("result") };
    default:
      return { to: item.url };
  }
}

function GetStarted({ slug, checklist, onStartHere }: { slug: string; checklist: Checklist; onStartHere: () => void }) {
  const hide = useSetChecklist(slug);
  return (
    <LiteSection
      id="get-started"
      title="Get started"
      action={
        checklist.can_dismiss && (
          <button type="button" onClick={() => hide.mutate(true)} disabled={hide.isPending} className="text-sm text-muted hover:text-accent" title="Hide this list for everyone in the project">
            Hide
          </button>
        )
      }
    >
      <p className="mb-2 text-meta text-muted">
        {checklist.done} of {checklist.total} done
      </p>
      <ul className="divide-y divide-line border-y border-line">
        {checklist.items.map((it) => {
          const a = stepAction(slug, it, onStartHere);
          const inner = (
            <>
              {it.done ? <Check size={15} className="shrink-0 text-ok" aria-hidden /> : <Circle size={15} className="shrink-0 text-muted" aria-hidden />}
              <span className={clsx(it.done && "text-muted line-through decoration-line-strong")}>{it.label}</span>
              <span className="sr-only">{it.done ? "(done)" : "(to do)"}</span>
            </>
          );
          const cls = "flex w-full items-center gap-2.5 py-2.5 text-left text-sm text-fg hover:text-accent sm:px-2";
          return (
            <li key={it.key}>
              {a.run ? (
                <button type="button" onClick={a.run} className={cls}>
                  {inner}
                </button>
              ) : (
                <Link to={a.to ?? it.url} className={cls}>
                  {inner}
                </Link>
              )}
            </li>
          );
        })}
      </ul>
      <ErrorBox error={hide.error} className="mt-2" />
    </LiteSection>
  );
}

// ---------------------------------------------------------------- start here

/** Open on the person's first visit of the project, closed after that (the text stays one
 * click away; opening or closing it is remembered per browser). Editors can edit the text. */
function StartHere({ project, editing, setEditing, firstVisit }: { project: Project; editing: boolean; setEditing: (v: boolean) => void; firstVisit: boolean }) {
  const [closed, setClosed] = useCollapsed(`cairn-start-here-closed:${project.slug}`, !firstVisit);
  const update = useUpdateProject(project.slug);
  // a new member who sees the text open has read "Start here" (first-week list)
  useFirstWeekTick(project.slug, !closed && !editing ? "start_here" : null);
  const text = project.start_here ?? "";
  const [draft, setDraft] = useState(text);
  useEffect(() => {
    if (editing) setDraft(text);
    // only when the editor opens
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editing]);
  useEffect(() => {
    if (editing) document.getElementById("start-here")?.scrollIntoView({ block: "nearest" });
  }, [editing]);

  if (editing) {
    return (
      <form
        id="start-here"
        className="mb-8 space-y-2 rounded-card bg-subtle/60 px-4 py-3"
        onSubmit={(e) => {
          e.preventDefault();
          update.mutate({ start_here: draft }, { onSuccess: () => setEditing(false) });
        }}
      >
        <Textarea
          label="Start here"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          rows={6}
          autoFocus
          hint="What a new teammate (or agent) should read first: the goal, where things are, who to ask. Markdown."
        />
        <ErrorBox error={update.error} />
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={() => setEditing(false)}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" loading={update.isPending}>
            Save
          </Button>
        </div>
      </form>
    );
  }
  return (
    <details
      id="start-here"
      open={!closed}
      onToggle={(e) => {
        const open = (e.currentTarget as HTMLDetailsElement).open;
        if (open === closed) setClosed(!open);
      }}
      className="group mb-8 rounded-card bg-subtle/60 px-4 py-3"
    >
      <summary className="flex cursor-pointer list-none items-center justify-between gap-2 text-sm font-medium text-fg [&::-webkit-details-marker]:hidden">
        Start here
        <ChevronDown size={16} className="text-muted transition-transform group-open:rotate-180" aria-hidden />
      </summary>
      <div className="mt-2">
        <Markdown projectSlug={project.slug} compact>
          {text}
        </Markdown>
        {project.can_write && (
          <button type="button" onClick={() => setEditing(true)} className="mt-2 text-sm text-muted hover:text-accent">
            Edit
          </button>
        )}
      </div>
    </details>
  );
}

// ---------------------------------------------------------------- where we stand

function WhereWeStand({ slug }: { slug: string }) {
  const { data: st, isLoading, error } = useStatus(slug);
  const save = useStatusText(slug);
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState("");
  // the one trust chip of each result shown (one request)
  const chips = useTrust(slug, (st?.results.items ?? []).slice(0, 3).filter((it) => it.type === "finding").map((it) => `${it.type}:${it.id}`));
  // why a shown item may be wrong: a problem upstream (open issue, retracted result, changed data)
  // (data and results only: the runs between them share the cause, so it is said once)
  const suspect = useSuspect(slug, st ? [...st.data.items, ...st.results.items].slice(0, 40).map((it) => `${it.type}:${it.id}`) : []);
  if (isLoading) return <PageSpinner />;
  // a member page; if it fails, Home still shows what changed
  if (error || !st) return null;
  const summary = st.summary?.trim() ?? "";
  // the chain data -> runs -> results: what we use, the best run of each group, what it showed
  const runs: StatusItem[] = st.models.groups
    .filter((g) => g.best)
    .map((g) => {
      const best = g.best!;
      const m = g.metrics.find((x) => x.name === g.metric) ?? g.metrics[0];
      const value = m && m.best !== null ? `${m.name} ${fmtNum(m.best)}` : "";
      const line = [value, g.runs > 1 ? `${g.runs} runs in ${g.group}` : ""].filter(Boolean).join(" · ");
      return { ...best, line };
    });
  const blocks: { title: string; items: StatusItem[]; empty: string; to: string; label: string }[] = [
    { title: "Data now", items: st.data.items, empty: "No datasets in use yet.", to: `/p/${slug}/datasets`, label: "All data" },
    { title: "Key runs", items: runs.length ? runs : st.models.pinned, empty: "No runs yet.", to: `/p/${slug}/runs`, label: "All runs" },
    { title: "Results", items: st.results.items, empty: "No checked results yet.", to: `/p/${slug}/experiments`, label: "Experiments" },
  ];
  const questions = st.questions.items.length + (st.questions.more ?? 0);
  return (
    <LiteSection
      id="where-we-stand"
      title="Where we stand"
      action={
        st.can_edit &&
        !editing && (
          <button
            type="button"
            onClick={() => {
              setText(summary);
              setEditing(true);
            }}
            className="text-sm text-muted hover:text-accent"
          >
            {summary ? "Edit summary" : "Write a summary"}
          </button>
        )
      }
    >
      {editing ? (
        <form
          className="space-y-2"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate({ section: "summary", text }, { onSuccess: () => setEditing(false) });
          }}
        >
          <Textarea label="Summary" value={text} onChange={(e) => setText(e.target.value)} rows={4} autoFocus hint="A few sentences: where the project is now and what comes next. Saved in status.md." />
          <ErrorBox error={save.error} />
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setEditing(false)}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" loading={save.isPending}>
              Save
            </Button>
          </div>
        </form>
      ) : summary ? (
        <div className="text-fg">
          <Markdown projectSlug={slug} compact>
            {summary}
          </Markdown>
          {st.summary_updated && (
            <p className="mt-1 text-meta text-muted">
              Updated <TimeAgo date={st.summary_updated} />
              {st.stale && " · a lot changed since then"}
            </p>
          )}
        </div>
      ) : (
        <p className="text-sm text-muted">{st.goal ? plainText(st.goal) : "No summary yet."}</p>
      )}
      <div className="mt-6 grid gap-6 sm:grid-cols-3">
        {blocks.map((b) => (
          <div key={b.title} className="min-w-0">
            <h3 className="mb-1.5 text-sm font-semibold text-muted">{b.title}</h3>
            {b.items.length === 0 ? (
              <p className="text-sm text-muted">{b.empty}</p>
            ) : (
              <ul className="space-y-2">
                {b.items.slice(0, 3).map((it) => {
                  const from = it.type === "finding" ? evidenceLine(it) : "";
                  const outcome = it.extra?.outcome as string | undefined;
                  return (
                    <li key={`${it.type}:${it.id}`} className="min-w-0">
                      <Link to={it.url} className="line-clamp-2 text-sm font-medium text-fg hover:text-accent">
                        {noNumber(it.title)}
                      </Link>
                      {/* results: where it comes from (the chain), not the body text */}
                      {it.type === "finding" ? from && <p className="truncate text-meta text-muted">{from}</p> : it.line && <p className="truncate text-meta text-muted">{plainText(it.line)}</p>}
                      <p className="flex flex-wrap items-center gap-x-1.5 text-meta text-muted">
                        {outcome && outcome !== "positive" && <span>{outcome === "negative" ? "Did not work" : "Inconclusive"} ·</span>}
                        {chips[`${it.type}:${it.id}`] && <TrustChip trust={chips[`${it.type}:${it.id}`]} short className="mt-0.5" />}
                      </p>
                      {suspect[`${it.type}:${it.id}`] && chips[`${it.type}:${it.id}`]?.state !== "needs_check" && (
                        <p className="mt-0.5 flex items-start gap-1 text-meta text-muted" title={suspect[`${it.type}:${it.id}`]}>
                          <AlertTriangle size={12} className="mt-0.5 shrink-0 text-warn" aria-hidden />
                          <span className="line-clamp-2">
                            <span className="text-fg">Needs a new check:</span> {suspect[`${it.type}:${it.id}`].charAt(0).toLowerCase() + suspect[`${it.type}:${it.id}`].slice(1)}
                          </span>
                        </p>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
            <LiteLink to={b.to} className="mt-2 text-meta">
              {b.label}
            </LiteLink>
          </div>
        ))}
      </div>
      {questions > 0 && (
        <p className="mt-4 text-sm text-muted">
          <LiteLink to={`/p/${slug}/ideas?show=questions`}>{questions === 1 ? "1 open question" : `${questions} open questions`}</LiteLink>
        </p>
      )}
    </LiteSection>
  );
}

/** "from unet-cloudmask on Training tiles": the evidence of a result, in one quiet line. */
function evidenceLine(it: StatusItem): string {
  const ev = (it.extra?.evidence as { type: string; title: string }[] | undefined) ?? [];
  const runs = ev.filter((e) => e.type === "run").map((e) => e.title);
  const data = ev.filter((e) => e.type === "dataset" || e.type === "pointer").map((e) => e.title);
  const parts: string[] = [];
  if (runs.length) parts.push(`from ${runs.slice(0, 2).join(", ")}${runs.length > 2 ? ` +${runs.length - 2}` : ""}`);
  if (data.length) parts.push(`on ${data.slice(0, 2).join(", ")}`);
  return parts.join(" ");
}

/** A metric value with 3 significant digits (0.1763 -> 0.176, 12.34 -> 12.3). */
function fmtNum(v: number): string {
  if (!Number.isFinite(v)) return String(v);
  if (Number.isInteger(v)) return String(v);
  return String(Number(v.toPrecision(3)));
}

// ---------------------------------------------------------------- your first week

/** A new member's first-week list (P1): ticks itself off; the person can hide it. */
function FirstWeekList({ slug, week }: { slug: string; week: FirstWeek }) {
  const tick = useTickFirstWeek(slug);
  return (
    <LiteSection
      id="first-week"
      title="Your first week"
      action={
        <button type="button" onClick={() => tick.mutate("dismissed")} disabled={tick.isPending} className="text-sm text-muted hover:text-accent">
          Hide
        </button>
      }
    >
      <p className="mb-2 text-meta text-muted">
        {week.done} of {week.total} done · the list ticks itself off
      </p>
      <ul className="divide-y divide-line border-y border-line">
        {week.items.map((it) => (
          <li key={it.key}>
            <Link to={it.url} className="flex w-full items-center gap-2.5 py-2.5 text-left text-sm text-fg hover:text-accent sm:px-2">
              {it.done ? <Check size={15} className="shrink-0 text-ok" aria-hidden /> : <Circle size={15} className="shrink-0 text-muted" aria-hidden />}
              <span className={clsx(it.done && "text-muted line-through decoration-line-strong")}>{it.label}</span>
              <span className="sr-only">{it.done ? "(done)" : "(to do)"}</span>
            </Link>
          </li>
        ))}
      </ul>
      <ErrorBox error={tick.error} className="mt-2" />
    </LiteSection>
  );
}

// ---------------------------------------------------------------- for you

/** At most 3 proposals on Home, so Doing now and Where we stand stay near the top (the rest:
 * "All N", the Inbox "To approve"). */
const WAITING_ON_HOME = 3;

/** What needs me: proposals waiting for me (max 5), my checks, mentions, run alerts, tasks and
 * issues (max 5), and at most 3 tidy-up items. Hidden when all are empty. */
function ForYou({ slug, summary }: { slug: string; summary: HomeSummary }) {
  const needs = summary.needs_you;
  const waiting = summary.waiting ?? { items: [], total: 0 };
  const tidy = summary.tidy_up ?? [];
  const items = [
    ...needs.checks.map((i) => ({ ...i, kind: "Check" })),
    ...needs.mentions.map((i) => ({ ...i, kind: "Mention" })),
    // a run alert can be a failure, a lost run, a reproduction or a finished sweep: the server
    // says which ("Run failed" only for items from an older server)
    ...(needs.runs ?? []).map((i) => ({ ...i, kind: i.label || "Run failed" })),
    ...needs.tasks.map((i) => ({ ...i, kind: "Task" })),
    ...needs.issues.map((i) => ({ ...i, kind: "Issue" })),
  ].slice(0, 5);
  if (items.length === 0 && waiting.total === 0 && tidy.length === 0) return null;
  return (
    <LiteSection id="for-you" title="For you" count={needs.total + waiting.total || undefined} link={{ to: "/inbox", label: "Inbox" }}>
      {waiting.total > 0 && (
        <div className="mb-5">
          <h3 className="mb-1 flex items-baseline justify-between gap-2 text-sm font-semibold text-muted">
            <span>To approve</span>
            {waiting.total > Math.min(waiting.items.length, WAITING_ON_HOME) && (
              <Link to={`/inbox?tab=approve&project=${slug}`} className="text-sm font-normal text-muted hover:text-accent">
                All {waiting.total}
              </Link>
            )}
          </h3>
          <WaitingRows items={waiting.items.slice(0, WAITING_ON_HOME)} />
        </div>
      )}
      {items.length > 0 && (
        <div>
          {waiting.total > 0 && <h3 className="mb-1 text-sm font-semibold text-muted">Your items</h3>}
          <ul className="divide-y divide-line border-y border-line">
            {items.map((i) => (
              <li key={`${i.kind}:${i.id}`} className="group relative flex min-w-0 items-baseline gap-2 py-2 text-sm hover:bg-subtle/50 sm:px-2">
                <span className="w-20 shrink-0 text-meta text-muted">{i.kind}</span>
                <Link to={i.url.startsWith("/") ? i.url : `/p/${slug}/${i.url}`} className="min-w-0 flex-1 truncate text-fg after:absolute after:inset-0 after:content-[''] group-hover:text-accent">
                  {i.title}
                </Link>
                <span className="shrink-0 text-meta text-muted">{i.ts ? <TimeAgo date={i.ts} /> : i.meta && i.meta !== "todo" && i.meta !== "doing" ? i.meta : null}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {tidy.length > 0 && <TidyUp items={tidy} />}
    </LiteSection>
  );
}

/** At most 3 small tidy-up items for my own things (P3). */
function TidyUp({ items }: { items: TidyItem[] }) {
  return (
    <div className="mt-5">
      <h3 className="mb-1 text-sm font-semibold text-muted">Tidy up</h3>
      <ul className="space-y-1.5">
        {items.map((i) => (
          <li key={i.ref} className="min-w-0 text-sm">
            <Link to={i.url} className="text-fg hover:text-accent">
              {i.title}
            </Link>
            <span className="text-meta text-muted"> · {i.line}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

// ---------------------------------------------------------------- what changed

/** The kinds of item shown in "What changed" (steps are in Experiments › Recent steps and the Log). */
const CHANGED: Partial<Record<FeedType, { icon: LucideIcon; verb: string }>> = {
  idea: { icon: Lightbulb, verb: "proposed an idea" },
  finding: { icon: Sparkles, verb: "shared a result" },
  thread: { icon: MessagesSquare, verb: "asked a question" },
  decision: { icon: Scale, verb: "recorded a decision" },
  issue: { icon: Bug, verb: "reported an issue" },
};
const CHANGED_TYPES = { types: Object.keys(CHANGED).join(",") };
const ROWS = 8;

/** "Since Tue", "Since 10:32" (today) or "Since 3 Nov". */
function sinceLabel(iso: string): string {
  const d = new Date(iso);
  const now = new Date();
  if (d.toDateString() === now.toDateString()) return `Since ${formatDate(d, "HH:mm")}`;
  if (now.getTime() - d.getTime() < 6 * 24 * 3600 * 1000) return `Since ${formatDate(d, "EEE")}`;
  return `Since ${formatDate(d, "d MMM")}`;
}

const SINCE_ICONS: Record<string, LucideIcon> = { result: Sparkles, decision: Scale, issue: Bug, idea: Lightbulb, question: MessagesSquare };

/** "Since your last visit" (P2): one line, then the new items (what touches my work first). */
function SinceYourLastVisit({ slug, since }: { slug: string; since: SinceVisit }) {
  const markAll = useMarkAllSeen(slug);
  return (
    <div className="mb-3">
      <div className="mb-2 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <p className="text-sm text-fg">
          <span className="font-medium">{sinceLabel(since.since!)}:</span> {since.summary}
        </p>
        <button type="button" onClick={() => markAll.mutate()} disabled={markAll.isPending} className="text-sm text-muted hover:text-accent">
          Mark all seen
        </button>
      </div>
      <ul className="divide-y divide-line border-y border-line">
        {since.items.map((it) => {
          const Icon = SINCE_ICONS[it.kind] ?? Sparkles;
          return (
            <li key={it.url} className="group relative flex items-start gap-3 py-2.5 hover:bg-subtle/50 sm:px-2">
              <Icon size={15} className="mt-0.5 shrink-0 text-muted" aria-hidden />
              <div className="min-w-0 flex-1">
                <Link to={it.url} className="line-clamp-2 text-sm font-medium text-fg after:absolute after:inset-0 after:content-[''] group-hover:text-accent">
                  {noNumber(it.title)}
                </Link>
                <p className="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-meta text-muted">
                  <ActorBadge actor={it.by} size="sm" showAvatar={false} />
                  <span aria-hidden>·</span>
                  <TimeAgo date={it.at} />
                  {it.why && (
                    <>
                      <span aria-hidden>·</span>
                      <span className="font-medium text-fg">{it.why}</span>
                    </>
                  )}
                </p>
              </div>
            </li>
          );
        })}
      </ul>
      <ErrorBox error={markAll.error} className="mt-2" />
    </div>
  );
}

function WhatChanged({ slug, since }: { slug: string; since: SinceVisit | null }) {
  const feed = useFeed(slug, CHANGED_TYPES);
  const { newCount, showNew } = useFeedLive(slug, CHANGED_TYPES);
  const items = (feed.data?.pages.flatMap((p) => p.items) ?? []).filter((i) => CHANGED[i.type] && !i.group).slice(0, ROWS);
  const showSince = !!since?.since && (since.items?.length ?? 0) > 0;
  return (
    <LiteSection id="what-changed" title="What changed" link={{ to: `/p/${slug}/timeline`, label: "All activity" }}>
      {showSince ? (
        <SinceYourLastVisit slug={slug} since={since!} />
      ) : feed.isLoading ? (
        <PageSpinner />
      ) : feed.error ? (
        <ErrorBox error={feed.error} />
      ) : items.length === 0 ? (
        <LiteEmpty>Nothing yet. New ideas, results, questions, decisions and issues show up here.</LiteEmpty>
      ) : (
        <>
          {newCount > 0 && (
            <div className="mb-2">
              <button type="button" onClick={() => void showNew()} className="inline-flex items-center gap-1 text-sm font-medium text-accent hover:underline">
                <ArrowUp size={14} aria-hidden />
                {newCount === 1 ? "1 new item" : `${newCount} new items`}
              </button>
            </div>
          )}
          <ul className="divide-y divide-line border-y border-line">
            {items.map((item) => (
              <ChangeRow key={item.key} item={item} />
            ))}
          </ul>
        </>
      )}
    </LiteSection>
  );
}

/** One item as one row: icon, title, who and when. */
function ChangeRow({ item }: { item: FeedItem }) {
  const meta = CHANGED[item.type]!;
  return (
    <li className="group relative flex items-start gap-3 py-2.5 hover:bg-subtle/50 sm:px-2">
      <meta.icon size={15} className="mt-0.5 shrink-0 text-muted" aria-hidden />
      <div className="min-w-0 flex-1">
        <Link to={item.url} className="line-clamp-2 text-sm font-medium text-fg after:absolute after:inset-0 after:content-[''] group-hover:text-accent">
          {noNumber(item.title)}
        </Link>
        <p className="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-meta text-muted">
          <ActorBadge actor={item.actor} size="sm" showAvatar={false} />
          <span>{meta.verb}</span>
          <span aria-hidden>·</span>
          <TimeAgo date={item.created_at} />
        </p>
      </div>
    </li>
  );
}

/** "#3 Why does…" -> "Why does…": ideas, tasks, issues and questions all have numbers, so a bare
 * "#3" in a mixed list says little (the icon or the section says what it is). */
function noNumber(title: string): string {
  return title.replace(/^#\d+\s+/, "");
}
