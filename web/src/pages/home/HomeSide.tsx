/**
 * The right column of Home (PLAN C1): first-run checklist, "Needs you", "Since your last visit",
 * Start here and active discussions. Also the "New here?" banner and the big actions of an
 * empty Home. Data: ./homeSummary.ts (GET /home-summary).
 */
import clsx from "clsx";
import { Bot, Check, ChevronDown, Circle, Lightbulb, Pencil, Sparkles, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { useThreads } from "@/api/talk";
import { Card } from "@/components/Card";
import { Markdown } from "@/components/Markdown";
import { Spinner } from "@/components/Spinner";
import { TimeAgo } from "@/components/TimeAgo";
import { ThreadStatusBadge } from "@/pages/talk/shared";
import { SINCE_LABELS, SINCE_LINKS, useSetChecklist, type Checklist, type HomeItem, type NeedsYou, type SinceVisit } from "./homeSummary";

export const START_HERE_ID = "home-start-here";

// ---------------------------------------------------------------- checklist

export function ChecklistCard({ slug, checklist }: { slug: string; checklist: Checklist }) {
  const set = useSetChecklist(slug);
  if (!checklist.show) return null;
  const pct = Math.round((checklist.done / Math.max(1, checklist.total)) * 100);
  return (
    <Card
      title="Get the project going"
      actions={
        checklist.can_dismiss && (
          <button
            type="button"
            onClick={() => set.mutate(true)}
            disabled={set.isPending}
            className="rounded p-0.5 text-muted hover:bg-subtle hover:text-fg"
            aria-label="Hide this checklist for everyone"
            title="Hide this checklist for everyone"
          >
            <X size={15} aria-hidden />
          </button>
        )
      }
    >
      <p className="text-xs text-muted">
        {checklist.done} of {checklist.total} done
      </p>
      <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-subtle" role="progressbar" aria-valuemin={0} aria-valuemax={checklist.total} aria-valuenow={checklist.done} aria-label="Checklist progress">
        <div className="h-full rounded-full bg-accent" style={{ width: `${pct}%` }} />
      </div>
      <ul className="mt-3 space-y-1">
        {checklist.items.map((it) => (
          <li key={it.key}>
            <Link
              to={it.url}
              className={clsx("flex items-center gap-2 rounded-md px-1.5 py-1.5 text-sm hover:bg-subtle", it.done ? "text-muted" : "text-fg")}
            >
              {it.done ? <Check size={15} className="shrink-0 text-ok" aria-hidden /> : <Circle size={15} className="shrink-0 text-muted" aria-hidden />}
              <span className={clsx(it.done && "line-through decoration-line-strong")}>{it.label}</span>
              <span className="sr-only">{it.done ? "(done)" : "(to do)"}</span>
            </Link>
          </li>
        ))}
      </ul>
    </Card>
  );
}

// ---------------------------------------------------------------- needs you

function ItemList({ items, total, more }: { items: HomeItem[]; total: number; more?: string }) {
  return (
    <>
      {items.map((it) => (
        <li key={it.id}>
          <Link to={it.url} className="block rounded-md px-1.5 py-1 hover:bg-subtle">
            <span className="line-clamp-2 text-sm text-fg">{it.title}</span>
            {(it.meta || it.ts) && (
              <span className={clsx("block text-xs", it.meta === "overdue" ? "text-danger" : "text-muted")}>
                {it.meta && it.meta !== "mention" && it.meta !== "review_requested" ? it.meta : null}
                {it.ts && !it.meta.startsWith("running") && <TimeAgo date={it.ts} />}
              </span>
            )}
          </Link>
        </li>
      ))}
      {total > items.length && more && (
        <li>
          <Link to={more} className="block px-1.5 py-1 text-xs text-accent hover:underline">
            and {total - items.length} more
          </Link>
        </li>
      )}
    </>
  );
}

export function NeedsYouCard({ slug, needs }: { slug: string; needs: NeedsYou }) {
  if (needs.total === 0) return null;
  const groups: { title: string; items: HomeItem[]; total: number; more?: string }[] = [
    { title: "Results to check", items: needs.checks, total: needs.checks_total, more: "/inbox" },
    { title: "Mentions", items: needs.mentions, total: needs.mentions_total, more: "/inbox" },
    { title: "Your tasks", items: needs.tasks, total: needs.tasks_total, more: `/p/${slug}/tasks` },
    { title: "Issues for you", items: needs.issues, total: needs.issues_total, more: `/p/${slug}/issues` },
    { title: "Your agents: steps still running", items: needs.stale_steps, total: needs.stale_total, more: `/p/${slug}/steps?status=running` },
  ].filter((g) => g.total > 0);
  return (
    <Card title={`Needs you · ${needs.total}`}>
      <div className="space-y-3">
        {groups.map((g) => (
          <section key={g.title} aria-label={g.title}>
            <h4 className="mb-1 px-1.5 text-xs font-semibold text-muted">
              {g.title} <span className="font-normal tabular-nums">{g.total}</span>
            </h4>
            <ul className="space-y-0.5">
              <ItemList items={g.items} total={g.total} more={g.more} />
            </ul>
            {g.items === needs.stale_steps && <p className="mt-1 px-1.5 text-xs text-muted">Finish them, or mark them abandoned.</p>}
          </section>
        ))}
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------- since your last visit

export function SinceCard({ slug, since }: { slug: string; since: SinceVisit }) {
  if (since.first_visit || !since.since) return null;
  const rows = SINCE_LABELS.filter(([k]) => (since.counts[k] ?? 0) > 0);
  return (
    <Card title="Since your last visit">
      <p className="mb-2 text-xs text-muted">
        Last visit <TimeAgo date={since.since} />
      </p>
      {since.total === 0 ? (
        <p className="text-sm text-muted">Nothing new from others.</p>
      ) : (
        <>
          <ul className="space-y-0.5">
            {rows.map(([k, one, many]) => {
              const n = since.counts[k] ?? 0;
              return (
                <li key={k}>
                  <Link to={`/p/${slug}/${SINCE_LINKS[k] ?? ""}`} className="flex items-baseline gap-2 rounded-md px-1.5 py-1 text-sm text-fg hover:bg-subtle">
                    <span className="w-6 text-right font-semibold tabular-nums">{n}</span>
                    <span>{n === 1 ? one : many}</span>
                  </Link>
                </li>
              );
            })}
          </ul>
          <p className="mt-2 text-xs text-muted">
            {since.total} {since.total === 1 ? "change" : "changes"} in all
            {since.by_agents > 0 && ` · ${since.by_agents} by agents`}.{" "}
            <Link to={`/p/${slug}/timeline?since=${since.since.slice(0, 10)}`} className="text-accent underline-offset-2 hover:underline">
              See the log
            </Link>
          </p>
        </>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------- start here

/** Start here: open on the first visit, folded later (a click opens it). */
export function StartHereCard({ slug, text, defaultOpen, canEdit }: { slug: string; text: string; defaultOpen: boolean; canEdit: boolean }) {
  const [open, setOpen] = useState(defaultOpen || text.length < 300);
  return (
    <div id={START_HERE_ID} className="scroll-mt-20">
      <Card
        title="Start here"
        actions={
          <>
            {canEdit && (
              <Link to={`/p/${slug}/overview?edit=start-here`} className="rounded p-0.5 text-muted hover:bg-subtle hover:text-fg" aria-label="Edit Start here" title="Edit Start here">
                <Pencil size={14} aria-hidden />
              </Link>
            )}
            <button
              type="button"
              onClick={() => setOpen((o) => !o)}
              className="rounded p-0.5 text-muted hover:bg-subtle hover:text-fg"
              aria-expanded={open}
              aria-controls={`${START_HERE_ID}-body`}
              aria-label={open ? "Fold Start here" : "Open Start here"}
            >
              <ChevronDown size={16} className={clsx("transition-transform", open && "rotate-180")} aria-hidden />
            </button>
          </>
        }
      >
        <div id={`${START_HERE_ID}-body`} className={clsx(!open && "max-h-24 overflow-hidden [mask-image:linear-gradient(to_bottom,black_40%,transparent)]")}>
          <Markdown projectSlug={slug} compact>
            {text}
          </Markdown>
        </div>
        {!open && (
          <button type="button" onClick={() => setOpen(true)} className="mt-1 text-xs text-accent hover:underline">
            Read all
          </button>
        )}
      </Card>
    </div>
  );
}

/** Open Start here and scroll to it (used by the "New here?" banner). */
export function openStartHere() {
  const el = document.getElementById(START_HERE_ID);
  if (!el) return;
  const btn = el.querySelector<HTMLButtonElement>("button[aria-expanded=false]");
  btn?.click();
  el.scrollIntoView({ behavior: "smooth", block: "start" });
}

// ---------------------------------------------------------------- discussions

export function ActiveDiscussions({ slug }: { slug: string }) {
  const { data, isLoading } = useThreads(slug, { status: "open,answered", limit: 6 });
  return (
    <Card
      title="Active discussions"
      actions={
        <Link to={`/p/${slug}/discussions`} className="text-xs text-accent hover:underline">
          All
        </Link>
      }
      flush
    >
      {isLoading ? (
        <div className="p-4">
          <Spinner size={14} />
        </div>
      ) : !data || data.items.length === 0 ? (
        <p className="p-4 text-sm text-muted">No open discussions.</p>
      ) : (
        <ul className="divide-y divide-line">
          {data.items.map((t) => (
            <li key={t.id}>
              <Link to={`/p/${slug}/discussions/${t.number}`} className="block px-4 py-2.5 hover:bg-subtle">
                <span className="line-clamp-2 text-sm font-medium text-fg">{t.title}</span>
                <span className="mt-1 flex items-center gap-1.5 text-xs text-muted">
                  <ThreadStatusBadge status={t.status} />
                  <span>{t.reply_count} replies</span>
                  <span>·</span>
                  <TimeAgo date={t.last_activity_at} />
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------- banner and empty Home

export function NewMemberBanner({ hasStartHere }: { hasStartHere: boolean }) {
  const [hidden, setHidden] = useState(false);
  if (hidden) return null;
  return (
    <div className="flex items-center gap-3 rounded-lg border border-accent/30 bg-accent-soft px-4 py-3 text-sm text-fg" role="status">
      <span className="min-w-0 flex-1">
        <span className="font-medium">New here?</span>{" "}
        {hasStartHere ? (
          <>
            Read{" "}
            <button type="button" onClick={openStartHere} className="font-medium text-accent underline underline-offset-2">
              Start here
            </button>{" "}
            (2 min) to see what the project is about.
          </>
        ) : (
          <>Look at the Story and the latest results to see where the project stands.</>
        )}
      </span>
      <button type="button" onClick={() => setHidden(true)} className="shrink-0 rounded p-0.5 text-muted hover:bg-surface hover:text-fg" aria-label="Hide this message">
        <X size={15} aria-hidden />
      </button>
    </div>
  );
}

/** Empty Home: three big first actions instead of an empty feed. */
export function EmptyHomeActions({ slug, canEdit, canTalk }: { slug: string; canEdit: boolean; canTalk: boolean }) {
  const actions = [
    canEdit && { icon: Sparkles, title: "Share a result", text: "A finding with a figure, so the team sees it.", to: `/p/${slug}?compose=result` },
    canEdit && { icon: Lightbulb, title: "Write down an idea", text: "Something to try. Others can vote and discuss.", to: `/p/${slug}?compose=idea` },
    canEdit
      ? { icon: Bot, title: "Connect your agent", text: "Let Claude Code or another agent log its work here.", to: `/p/${slug}/agents/connect` }
      : canTalk && { icon: Lightbulb, title: "Ask the team", text: "Start a discussion with a question.", to: `/p/${slug}?compose=thread` },
  ].filter(Boolean) as { icon: typeof Bot; title: string; text: string; to: string }[];
  if (actions.length === 0) return null;
  return (
    <section aria-label="Get started">
      <h2 className="mb-1 text-base font-semibold text-fg">Nothing here yet</h2>
      <p className="mb-3 text-sm text-muted">Start with one of these. It will show up in this feed.</p>
      <div className="grid gap-3 sm:grid-cols-3">
        {actions.map((a) => (
          <Link key={a.title} to={a.to} className="group flex flex-col gap-2 rounded-lg border border-line bg-surface p-4 shadow-xs transition-colors hover:border-accent/50">
            <span className="inline-flex h-9 w-9 items-center justify-center rounded-full bg-accent-soft text-accent">
              <a.icon size={18} aria-hidden />
            </span>
            <span className="text-sm font-semibold text-fg group-hover:text-accent">{a.title}</span>
            <span className="text-xs text-muted">{a.text}</span>
          </Link>
        ))}
      </div>
    </section>
  );
}
