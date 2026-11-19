/**
 * "Discussions about this" for the side column of every entity page (module J owns this file).
 * Props: { projectSlug, targetType, targetId }. Rendered by EntityPageShell.
 * Lists threads with this target and offers "Start a discussion" about it (not to guests).
 */
import { MessagesSquare, Plus } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { useEntity, useIsGuest } from "@/api/core";
import { useThreads } from "@/api/talk";
import { Spinner } from "@/components/Spinner";
import { TimeAgo } from "@/components/TimeAgo";
import { NewThreadModal, ThreadStatusBadge, useTalkPerms } from "./shared";

export type DiscussionsAboutProps = { projectSlug: string; targetType: string; targetId: string };

export function DiscussionsAbout({ projectSlug, targetType, targetId }: DiscussionsAboutProps) {
  const perms = useTalkPerms(projectSlug);
  // guests only see threads they were given; they do not start a new discussion about an item
  const isGuest = useIsGuest(projectSlug);
  const canStart = perms.canTalk && !isGuest;
  const [open, setOpen] = useState(false);
  const enabled = !!targetId && targetType !== "thread" && targetType !== "post";
  const { data, isLoading, error } = useThreads(projectSlug, { target_type: targetType, target_id: targetId, limit: 10 }, enabled);
  const { data: info } = useEntity(projectSlug, targetType, open ? targetId : "");
  if (!enabled) return null;
  const items = data?.items ?? [];
  if (!isLoading && !error && items.length === 0 && !canStart) return null;

  return (
    <section aria-label="Discussions about this" className="space-y-2">
      <h3 className="flex items-center justify-between text-xs font-semibold uppercase tracking-wide text-muted">
        <span className="inline-flex items-center gap-1.5">
          <MessagesSquare size={13} aria-hidden /> Discussions
        </span>
        {data && data.total > 0 && <span className="font-normal normal-case">{data.total}</span>}
      </h3>
      {isLoading && <Spinner size={14} />}
      {error && <p className="text-xs text-danger">Could not load discussions.</p>}
      {items.length > 0 && (
        <ul className="space-y-1.5">
          {items.map((t) => (
            <li key={t.id}>
              <Link to={`/p/${projectSlug}/discussions/${t.number}`} className="group block rounded-md px-2 py-1.5 hover:bg-subtle">
                <span className="line-clamp-2 text-sm font-medium text-fg group-hover:text-accent">{t.title}</span>
                <span className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-muted">
                  <ThreadStatusBadge status={t.status} />
                  <span>
                    {t.reply_count} {t.reply_count === 1 ? "reply" : "replies"}
                  </span>
                  <span>·</span>
                  <TimeAgo date={t.last_activity_at} />
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
      {data && data.total > items.length && (
        <Link to={`/p/${projectSlug}/discussions`} className="block px-2 text-xs text-accent hover:underline">
          See all discussions
        </Link>
      )}
      {canStart && (
        <button type="button" onClick={() => setOpen(true)} className="inline-flex items-center gap-1.5 px-2 text-sm font-medium text-accent hover:underline">
          <Plus size={14} /> Start a discussion
        </button>
      )}
      <NewThreadModal slug={projectSlug} open={open} onClose={() => setOpen(false)} target={{ type: targetType, id: targetId, title: info?.title }} />
    </section>
  );
}
