/**
 * Home in Cairn Lite (layout/lite.ts): one calm page, no side column.
 * 1. "For you": your tasks, mentions and checks, only when there are some (Basecamp: you first).
 * 2. "Where we stand": the Status summary and the few key items (data now, best results, open
 *    questions), from GET /status (the same data as the Status page and the agents).
 * 3. "What changed": the 8 latest items of the Lite sections, no status chips (the verb says it).
 */
import clsx from "clsx";
import { ArrowUp, ChevronDown } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router";
import { useProject, useProjectSlug } from "@/api/core";
import { useStatus, useStatusText, type StatusItem } from "@/api/status";
import { useFeed, useFeedLive, type FeedItem } from "@/api/talk";
import { ActorBadge, Button, ErrorBox, FollowButton, Markdown, PageHeader, PageSpinner, Textarea, TimeAgo } from "@/components";
import { useCollapsed } from "@/components/collapse";
import { LiteEmpty, LiteLink, LiteSection, plainText } from "@/layout/LiteParts";
import { FEED_META } from "./FeedCard";
import { markHomeSeen, useHomeSummary, type HomeItem } from "./homeSummary";

export default function LiteHome() {
  const slug = useProjectSlug();
  const { data: project } = useProject(slug);
  const member = !!project?.my_role && project.my_role !== "guest";
  const summary = useHomeSummary(slug);
  const summaryLoaded = summary.data !== undefined;
  const isMember = !!summary.data?.member;
  useEffect(() => {
    if (summaryLoaded && isMember) void markHomeSeen(slug);
  }, [slug, summaryLoaded, isMember]);

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader title={project?.name ?? "Home"} description={project?.description || undefined} actions={<FollowButton projectSlug={slug} />} />
      {project?.start_here && <StartHere slug={slug} text={project.start_here} />}
      {summary.data && summary.data.needs_you.total > 0 && <ForYou slug={slug} needs={summary.data.needs_you} />}
      {member && <WhereWeStand slug={slug} />}
      <WhatChanged slug={slug} />
    </div>
  );
}

// ---------------------------------------------------------------- start here

/** Open (on every screen size) until the person closes it once; remembered per browser. */
function StartHere({ slug, text }: { slug: string; text: string }) {
  const [closed, setClosed] = useCollapsed("cairn-start-here-closed", false);
  return (
    <details
      open={!closed}
      onToggle={(e) => {
        const open = (e.currentTarget as HTMLDetailsElement).open;
        if (open === closed) setClosed(!open);
      }}
      className="group mb-8 rounded-card bg-subtle/60 px-4 py-3">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-2 text-sm font-medium text-fg [&::-webkit-details-marker]:hidden">
        Start here
        <ChevronDown size={16} className="text-muted transition-transform group-open:rotate-180" aria-hidden />
      </summary>
      <div className="mt-2">
        <Markdown projectSlug={slug} compact>
          {text}
        </Markdown>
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
  if (isLoading) return <PageSpinner />;
  // the status is a member page; if it fails, Home still shows the feed
  if (error || !st) return null;
  const summary = st.summary?.trim() ?? "";
  const blocks: { title: string; items: StatusItem[]; empty: string; to: string; label: string }[] = [
    { title: "Data now", items: st.data.items, empty: "No datasets in use yet.", to: `/p/${slug}/datasets`, label: "All data" },
    { title: "Best results", items: st.results.items, empty: "No results yet.", to: `/p/${slug}/experiments`, label: "Experiments" },
    { title: "Open questions", items: st.questions.items, empty: "No open questions.", to: `/p/${slug}/ideas?show=questions`, label: "All questions" },
  ];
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
            <h3 className="mb-1.5 text-meta font-semibold tracking-wide text-muted uppercase">{b.title}</h3>
            {b.items.length === 0 ? (
              <p className="text-sm text-muted">{b.empty}</p>
            ) : (
              <ul className="space-y-2">
                {b.items.slice(0, 3).map((it) => (
                  <li key={`${it.type}:${it.id}`} className="min-w-0">
                    <Link to={it.url} className="line-clamp-2 text-sm font-medium text-fg hover:text-accent">
                      {it.title}
                    </Link>
                    {it.line && <p className="truncate text-meta text-muted">{plainText(it.line)}</p>}
                  </li>
                ))}
              </ul>
            )}
            <LiteLink to={b.to} className="mt-2 text-meta">
              {b.label}
            </LiteLink>
          </div>
        ))}
      </div>
    </LiteSection>
  );
}

// ---------------------------------------------------------------- for you

function ForYou({ slug, needs }: { slug: string; needs: { tasks: HomeItem[]; mentions: HomeItem[]; checks: HomeItem[]; issues: HomeItem[]; total: number } }) {
  const items = [
    ...needs.checks.map((i) => ({ ...i, kind: "Check" })),
    ...needs.mentions.map((i) => ({ ...i, kind: "Mention" })),
    ...needs.tasks.map((i) => ({ ...i, kind: "Task" })),
    ...needs.issues.map((i) => ({ ...i, kind: "Issue" })),
  ].slice(0, 5);
  if (items.length === 0) return null;
  return (
    <LiteSection id="for-you" title="For you" count={needs.total} link={{ to: "/inbox", label: "Inbox" }}>
      <ul className="space-y-1.5">
        {items.map((i) => (
          <li key={`${i.kind}:${i.id}`} className="flex min-w-0 items-baseline gap-2 text-sm">
            <span className="w-16 shrink-0 text-meta text-muted">{i.kind}</span>
            <Link to={i.url.startsWith("/") ? i.url : `/p/${slug}/${i.url}`} className="min-w-0 truncate text-fg hover:text-accent">
              {i.title}
            </Link>
          </li>
        ))}
      </ul>
    </LiteSection>
  );
}

// ---------------------------------------------------------------- what changed

/** The feed types of the 8 Lite sections (steps, paper suggestions and brainstorms are Full only). */
const LITE_FEED = new Set(["idea", "finding", "thread", "decision", "issue"]);
const FEED_ROWS = 8;

function WhatChanged({ slug }: { slug: string }) {
  const feed = useFeed(slug, {});
  const { newCount, showNew } = useFeedLive(slug, {});
  const items = (feed.data?.pages.flatMap((p) => p.items) ?? []).filter((i) => LITE_FEED.has(i.type) && !i.group).slice(0, FEED_ROWS);
  return (
    <LiteSection id="what-changed" title="What changed">
      {feed.isLoading ? (
        <PageSpinner />
      ) : feed.error ? (
        <ErrorBox error={feed.error} />
      ) : items.length === 0 ? (
        <LiteEmpty>Nothing yet. New ideas, results, decisions and notes show up here.</LiteEmpty>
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
              <FeedRow key={item.key} item={item} />
            ))}
          </ul>
        </>
      )}
    </LiteSection>
  );
}

/** One feed item as one row: icon, title, who and when, status. */
function FeedRow({ item }: { item: FeedItem }) {
  const meta = FEED_META[item.type];
  const group = item.group && item.group.count > 1 ? item.group : null;
  const title = group ? `${group.count} steps: ${group.steps.map((s) => s.title).slice(0, 2).join(", ")}${group.count > 2 ? ", …" : ""}` : item.title;
  return (
    <li className="group relative flex items-start gap-3 py-2.5 hover:bg-subtle/50 sm:px-2">
      <meta.icon size={15} className="mt-0.5 shrink-0 text-muted" aria-hidden />
      <div className="min-w-0 flex-1">
        <Link to={group ? group.url : item.url} className={clsx("line-clamp-2 text-sm font-medium text-fg after:absolute after:inset-0 after:content-[''] group-hover:text-accent")}>
          {title}
        </Link>
        <p className="mt-0.5 flex flex-wrap items-center gap-x-1.5 text-meta text-muted">
          <ActorBadge actor={item.actor} size="sm" showAvatar={false} />
          <span>{group ? "logged steps" : meta.verb}</span>
          <span aria-hidden>·</span>
          <TimeAgo date={item.created_at} />
        </p>
      </div>
    </li>
  );
}
