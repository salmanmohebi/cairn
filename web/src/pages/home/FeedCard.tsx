/** One card in the home feed. Module J. */
import clsx from "clsx";
import { BookOpen, Bug, Footprints, Lightbulb, MessageSquare, MessagesSquare, Scale, Sparkles, StickyNote, type LucideIcon } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import type { FeedItem, FeedType } from "@/api/talk";
import { CATEGORY_LABELS, useQuickReply, type ThreadCategory } from "@/api/talk";
import { ActorBadge } from "@/components/ActorBadge";
import { AttachmentThumb } from "@/components/AttachmentUploader";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { ErrorBox } from "@/components/ErrorBox";
import { FixedIssueBadge, IssueBadge } from "@/components/IssueWarning";
import { MentionTextarea } from "@/components/MentionTextarea";
import { Reactions } from "@/components/Reactions";
import { StageBadge } from "@/components/StageBadge";
import { StatusBadge } from "@/components/StatusBadge";
import { formatDate, TimeAgo } from "@/components/TimeAgo";

export const FEED_META: Record<FeedType, { icon: LucideIcon; label: string; verb: string; tone: string }> = {
  idea: { icon: Lightbulb, label: "Ideas", verb: "proposed an idea", tone: "bg-warn-soft text-warn" },
  finding: { icon: Sparkles, label: "Results", verb: "shared a result", tone: "bg-ok-soft text-ok" },
  thread: { icon: MessagesSquare, label: "Discussions", verb: "started a discussion", tone: "bg-info-soft text-info" },
  decision: { icon: Scale, label: "Decisions", verb: "recorded a decision", tone: "bg-violet-soft text-violet" },
  issue: { icon: Bug, label: "Issues", verb: "reported an issue", tone: "bg-danger-soft text-danger" },
  step: { icon: Footprints, label: "Steps", verb: "logged a step", tone: "bg-subtle text-muted" },
  suggestion: { icon: BookOpen, label: "Papers", verb: "suggested a paper", tone: "bg-accent-soft text-accent" },
  board: { icon: StickyNote, label: "Brainstorms", verb: "opened a brainstorm", tone: "bg-warn-soft text-warn" },
};

/**
 * Routine steps (from agents and the CLI) of one actor on one day, as one card. It has no
 * reactions or replies: `item.id` is only the newest step of the group.
 */
function StepGroupCard({ item }: { item: FeedItem }) {
  const meta = FEED_META.step;
  const group = item.group!;
  const more = group.count - group.steps.length;
  return (
    <article className="group relative rounded-lg border border-line bg-surface shadow-xs transition-colors hover:border-line-strong">
      <div className="flex gap-3 p-4">
        <span className={clsx("hidden h-9 w-9 shrink-0 items-center justify-center rounded-full sm:inline-flex", meta.tone)} aria-hidden>
          <meta.icon size={17} />
        </span>
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs text-muted">
            <span className={clsx("inline-flex rounded-full p-1 sm:hidden", meta.tone)} aria-hidden>
              <meta.icon size={11} />
            </span>
            <ActorBadge actor={item.actor} size="sm" />
            {/* the whole card opens the list of these steps */}
            <Link to={group.url} className="after:absolute after:inset-0 after:rounded-lg after:content-[''] group-hover:text-accent">
              logged {group.count} {group.count === 1 ? "step" : "steps"}
            </Link>
            <span>·</span>
            <span title={`${formatDate(group.first_ts, "d MMM yyyy HH:mm")} to ${formatDate(group.last_ts, "d MMM yyyy HH:mm")}`}>{formatDate(new Date(`${group.day}T00:00:00`))}</span>
            {item.stage && <StageBadge stage={item.stage} />}
            <span className="relative z-10 inline-flex gap-1.5">
              <IssueBadge hits={item.open_issues} />
              <FixedIssueBadge hits={item.fixed_issues} />
            </span>
          </p>
          <ul className="mt-3 space-y-1">
            {group.steps.map((st) => (
              <li key={st.id} className="flex min-w-0 items-center gap-2 text-sm">
                <Footprints size={12} className="shrink-0 text-muted" aria-hidden />
                <Link to={st.url} className="relative z-10 min-w-0 flex-1 truncate text-fg hover:text-accent hover:underline">
                  {st.title}
                </Link>
                {st.status && st.status !== "done" && <StatusBadge status={st.status} />}
              </li>
            ))}
          </ul>
          {more > 0 && <p className="mt-2 text-xs text-muted">and {more} more</p>}
        </div>
      </div>
    </article>
  );
}

export function FeedCard({ slug, item, canTalk }: { slug: string; item: FeedItem; canTalk: boolean }) {
  if (item.group && item.group.count > 1) return <StepGroupCard item={item} />;
  return <SingleFeedCard slug={slug} item={item} canTalk={canTalk} />;
}

function SingleFeedCard({ slug, item, canTalk }: { slug: string; item: FeedItem; canTalk: boolean }) {
  const meta = FEED_META[item.type];
  const [replying, setReplying] = useState(false);
  const [body, setBody] = useState("");
  const [sent, setSent] = useState(false);
  const reply = useQuickReply(slug);
  const isThread = item.type === "thread";
  const send = () => {
    if (!body.trim()) return;
    reply.mutate(
      { item, body },
      {
        onSuccess: () => {
          setBody("");
          setReplying(false);
          setSent(true);
        },
      },
    );
  };
  const extraFigures = item.figure_count - item.figures.length;

  return (
    // The whole card opens the item: the title link stretches over the card ("after:inset-0").
    // Buttons and links inside sit above it (relative z-10), so nothing is nested in a link.
    <article className="group relative rounded-lg border border-line bg-surface shadow-xs transition-colors hover:border-line-strong">
      <div className="flex gap-3 p-4">
        <span className={clsx("hidden h-9 w-9 shrink-0 items-center justify-center rounded-full sm:inline-flex", meta.tone)} aria-hidden>
          <meta.icon size={17} />
        </span>
        <div className="min-w-0 flex-1 space-y-3">
          <div>
          <p className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs text-muted">
            <span className={clsx("inline-flex rounded-full p-1 sm:hidden", meta.tone)} aria-hidden>
              <meta.icon size={11} />
            </span>
            {item.type === "suggestion" && item.category === "radar" && !item.actor?.user ? (
              <>
                <span className="font-medium text-fg">Literature radar</span>
                <span>found a paper</span>
              </>
            ) : (
              <>
                <ActorBadge actor={item.actor} size="sm" />
                <span>{meta.verb}</span>
              </>
            )}
            <span>·</span>
            <TimeAgo date={item.created_at} />
          </p>
          <h3 className="mt-1 text-base leading-snug font-semibold">
            <Link to={item.url} className="text-fg after:absolute after:inset-0 after:rounded-lg after:content-[''] group-hover:text-accent">
              {item.title}
            </Link>
          </h3>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
            {isThread && item.category && <Badge>{CATEGORY_LABELS[item.category as ThreadCategory] ?? item.category}</Badge>}
            {!isThread && item.category && item.type === "issue" && <Badge>{item.category.replace(/_/g, " ")}</Badge>}
            {item.status && <StatusBadge status={item.status} />}
            {item.stage && <StageBadge stage={item.stage} />}
            {item.badges.map((b) => (
              <Badge key={b} tone={b === "pinned" ? "accent" : b === "high" || b === "critical" ? "danger" : "neutral"} className="max-w-56 truncate">
                {b}
              </Badge>
            ))}
            {item.type === "idea" && item.score !== null && item.score !== 0 && <Badge tone="accent">{item.score > 0 ? `+${item.score}` : item.score} votes</Badge>}
            <span className="relative z-10 inline-flex gap-1.5">
              <IssueBadge hits={item.open_issues} />
              <FixedIssueBadge hits={item.fixed_issues} />
            </span>
          </div>
          {item.snippet && <p className="mt-2 line-clamp-3 text-sm text-fg/80">{item.snippet}</p>}
          </div>

          {item.figures.length > 0 && (
            <div className={clsx("grid gap-2", item.figures.length === 1 ? "grid-cols-1" : "grid-cols-2")}>
              {item.figures.map((f, i) => (
                <figure key={f.id} className="relative min-w-0">
                  <AttachmentThumb
                    att={f}
                    className={clsx("relative z-10 max-h-[280px] w-full", item.figures.length === 1 ? "aspect-[16/9] [&>img]:object-contain" : "aspect-[4/3]")}
                  />
                  {f.caption && item.figures.length === 1 && <figcaption className="mt-1 text-xs text-muted">{f.caption}</figcaption>}
                  {i === item.figures.length - 1 && extraFigures > 0 && (
                    <span className="pointer-events-none absolute right-1.5 bottom-1.5 z-10 rounded bg-black/60 px-1.5 py-0.5 text-xs text-white">+{extraFigures} more</span>
                  )}
                </figure>
              ))}
            </div>
          )}
          {item.figures.length === 0 && item.figure_count > 0 && (
            <p className="text-xs text-muted">
              {item.figure_count} {item.figure_count === 1 ? "file" : "files"} attached
            </p>
          )}

          {isThread && item.last_post && (
            <p className="flex items-center gap-1.5 text-xs text-muted">
              Last reply by <ActorBadge actor={item.last_post.actor} size="sm" showAvatar={false} /> <TimeAgo date={item.ts} />
            </p>
          )}

          {/* one quiet row: reactions, the reply count (hidden at 0), Reply on hover */}
          <div className="relative z-10 flex min-h-7 flex-wrap items-center gap-2 focus-within:z-20 hover:z-20">
            <Reactions projectSlug={slug} targetType={item.type} targetId={item.id} initial={item.reactions} compact />
            {item.comment_count > 0 && (
              <span className="inline-flex items-center gap-1 text-xs text-muted">
                <MessageSquare size={13} aria-hidden />
                <span className="tabular-nums">{item.comment_count}</span> {isThread ? (item.comment_count === 1 ? "reply" : "replies") : item.comment_count === 1 ? "comment" : "comments"}
              </span>
            )}
            <span className="flex-1" />
            {canTalk && !replying && (
              <Button
                size="sm"
                variant="ghost"
                className="opacity-100 transition-opacity focus-visible:opacity-100 sm:opacity-0 sm:group-focus-within:opacity-100 sm:group-hover:opacity-100"
                onClick={() => setReplying(true)}
              >
                {isThread ? "Reply" : "Comment"}
              </Button>
            )}
          </div>
          {sent && !replying && (
            <p className="relative z-10 text-xs text-ok">
              Sent.{" "}
              <Link to={item.url} className="underline">
                See it
              </Link>
            </p>
          )}
          {replying && (
            <form
              className="relative z-10 space-y-2"
              onSubmit={(e) => {
                e.preventDefault();
                send();
              }}
            >
              <MentionTextarea
                projectSlug={slug}
                value={body}
                onChange={(e) => setBody(e.target.value)}
                rows={2}
                autoFocus
                placeholder={isThread ? "Write a reply…" : "Write a comment…"}
                aria-label={isThread ? "Reply" : "Comment"}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                    e.preventDefault();
                    send();
                  } else if (e.key === "Escape") setReplying(false);
                }}
              />
              <ErrorBox error={reply.error} />
              <div className="flex justify-end gap-2">
                <Button size="sm" variant="ghost" onClick={() => setReplying(false)}>
                  Cancel
                </Button>
                <Button size="sm" type="submit" variant="primary" loading={reply.isPending} disabled={!body.trim()}>
                  Send
                </Button>
              </div>
            </form>
          )}
        </div>
      </div>
    </article>
  );
}
