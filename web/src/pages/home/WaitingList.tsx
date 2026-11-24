/**
 * "Waiting for you" (D1): agent proposals that need a person, with inline Accept / Decline
 * (Share / Discard for draft results) and the title as the "Open" link. Used by Home ("For you")
 * and by the Inbox ("To approve"). The action goes through the item's normal write path
 * (POST /projects/{slug}/waiting/act); agents cannot act.
 */
import { useState } from "react";
import { Link } from "react-router";
import { useWaitingAct, type WaitingItem } from "@/api/inbox";
import { ActorBadge, Button, ErrorBox, TimeAgo } from "@/components";
import { showUndoToast } from "@/components/UndoToast";

export function WaitingRows({ items, showProject }: { items: WaitingItem[]; showProject?: (slug: string) => string | undefined }) {
  return (
    <ul className="divide-y divide-line border-y border-line">
      {items.map((it) => (
        <WaitingRow key={it.ref} item={it} project={showProject?.(it.project)} />
      ))}
    </ul>
  );
}

function WaitingRow({ item, project }: { item: WaitingItem; project?: string }) {
  const act = useWaitingAct();
  const [busy, setBusy] = useState<string | null>(null);
  const run = (action: string) => {
    setBusy(action);
    act.mutate(
      { item, action },
      {
        onSuccess: (r) => showUndoToast({ message: r.message }),
        onSettled: () => setBusy(null),
      },
    );
  };
  return (
    <li data-row className="flex flex-col gap-2 py-2.5 sm:flex-row sm:items-start sm:gap-3 sm:px-2">
      <div className="min-w-0 flex-1">
        <p className="flex flex-wrap items-center gap-x-1.5 text-meta text-muted">
          <span className="font-medium text-fg">{item.kind_label}</span>
          <span aria-hidden>·</span>
          <ActorBadge actor={item.by} size="sm" showAvatar={false} />
          {item.at && (
            <>
              <span aria-hidden>·</span>
              <TimeAgo date={item.at} />
            </>
          )}
          {project && (
            <>
              <span aria-hidden>·</span>
              <span className="truncate">{project}</span>
            </>
          )}
        </p>
        <Link to={item.url} className="mt-0.5 block text-sm font-medium break-words text-fg hover:text-accent">
          {item.title}
        </Link>
        {item.line && <p className="mt-0.5 line-clamp-2 text-sm text-muted">{item.line}</p>}
        <ErrorBox error={act.error} className="mt-2" />
      </div>
      <div className="flex shrink-0 items-center gap-1.5">
        {item.actions.map((a, i) => (
          <Button key={a.key} size="sm" variant={i === 0 ? "secondary" : "ghost"} onClick={() => run(a.key)} loading={busy === a.key} disabled={busy !== null && busy !== a.key} aria-label={`${a.label}: ${item.title}`}>
            {a.label}
          </Button>
        ))}
        {item.kind === "github" && (
          <Link to={item.url} className="rounded-control px-2 py-1 text-sm text-accent hover:underline">
            Open
          </Link>
        )}
      </div>
    </li>
  );
}
