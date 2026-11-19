/**
 * Comments on any entity (module C owns this file; keep the props contract).
 * Required props: { projectSlug, targetType, targetId }.
 *
 * Threads of comments with replies, edit, delete, resolve and reopen. Any project member can
 * comment; the author or an editor can resolve or delete. Anonymous visitors of public projects
 * can read.
 *
 * Anchored mode (docs): pass `draftAnchor` (text the user selected) to show a composer for a
 * comment on that text, and `activeId` / `onActivate` to link threads with highlights in the doc.
 *
 * v2 (module N): when a DocumentView shows margin comments for the same target, comments on
 * passages are left out here (the margin shows them) and a short note says so. `anchored`
 * filters explicitly (false = only comments on the whole page). Suggested edits and comments of
 * share-link visitors ("external") are shown too.
 */
import clsx from "clsx";
import { Check, CornerDownRight, FolderGit2, MessageSquare, MoreHorizontal, Pencil, Quote, RotateCcw, Trash2 } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router";
import { errorMessage } from "@/api/client";
import { useMe, useProject } from "@/api/core";
import {
  useAddComment,
  useComments,
  useDeleteComment,
  useEditComment,
  useResolveComment,
  type Anchor,
  type Comment,
} from "@/api/docs";
import { ActorBadge } from "./ActorBadge";
import { marginKey, useHasMargin } from "./docview/marginRegistry";
import { Badge } from "./Badge";
import { Button } from "./Button";
import { ErrorBox } from "./ErrorBox";
import { Markdown } from "./Markdown";
import { MentionTextarea } from "./MentionTextarea";
import { Menu, type MenuItem } from "./Menu";
import { Modal } from "./Modal";
import { CreateGitHubIssueModal } from "./slots/GitHubIssueButton";
import { Spinner } from "./Spinner";
import { TimeAgo } from "./TimeAgo";
import { scrollBehavior } from "./motion";

export type CommentsPanelProps = {
  projectSlug: string;
  targetType: string;
  targetId: string;
  /** heading (default "Comments") */
  title?: ReactNode;
  /** anchored mode: the thread to highlight, and a callback when a thread or quote is clicked */
  activeId?: string | null;
  onActivate?: (id: string | null) => void;
  /** anchored mode: text the user selected; shows a composer for a comment on it */
  draftAnchor?: Anchor | null;
  onDraftDone?: (created?: Comment) => void;
  /** anchored comments whose text is no longer in the doc */
  orphanIds?: ReadonlySet<string>;
  /** only comments on a passage (true) or on the whole page (false); default: all, but passages
   * are left out while a DocumentView shows them in its margin */
  anchored?: boolean;
};

type V2Fields = { guest_name?: string | null; external?: boolean; suggestion?: string | null; suggestion_status?: string | null };

type Filter = "open" | "resolved" | "all";

export function CommentsPanel({ projectSlug, targetType, targetId, title = "Comments", activeId, onActivate, draftAnchor, onDraftDone, orphanIds, anchored }: CommentsPanelProps) {
  const inMargin = useHasMargin(marginKey(projectSlug, targetType, targetId));
  const only = anchored ?? (inMargin ? false : undefined);
  const { data, isLoading, error } = useComments(projectSlug, targetType, targetId);
  const { data: me } = useMe();
  const { data: project } = useProject(projectSlug);
  const location = useLocation();
  const [filter, setFilter] = useState<Filter>("open");

  const canComment = !!me?.user && !!project?.my_role && me.scopes.includes("write");
  const isEditor = project?.my_role === "owner" || project?.my_role === "editor";
  const myId = me?.user?.id ?? null;

  const { roots, replies, hidden } = useMemo(() => {
    const all = data?.items ?? [];
    const skip = new Set(all.filter((c) => !c.parent_id && only !== undefined && !!c.anchor !== only).map((c) => c.id));
    const items = all.filter((c) => !skip.has(c.id) && !(c.parent_id && skip.has(c.parent_id)));
    const roots = items.filter((c) => !c.parent_id);
    const replies = new Map<string, Comment[]>();
    for (const c of items) if (c.parent_id) replies.set(c.parent_id, [...(replies.get(c.parent_id) ?? []), c]);
    return { roots, replies, hidden: [...skip].length };
  }, [data, only]);
  const openCount = roots.filter((r) => !r.resolved).length;
  const resolvedCount = roots.length - openCount;
  const shown = roots.filter((r) => (filter === "all" ? true : filter === "open" ? !r.resolved : r.resolved));

  // Show a resolved thread when it gets focus from the doc.
  useEffect(() => {
    if (!activeId) return;
    const root = roots.find((r) => r.id === activeId);
    if (root?.resolved && filter === "open") setFilter("all");
    const el = document.getElementById(`comment-${activeId}`);
    el?.scrollIntoView({ behavior: scrollBehavior(), block: "nearest" });
  }, [activeId, roots, filter]);

  return (
    <section aria-label="Comments" className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 text-base font-semibold text-fg">
          <MessageSquare size={17} className="text-muted" aria-hidden />
          {title}
          {roots.length > 0 && <span className="rounded-full bg-subtle px-2 text-xs font-normal text-muted">{roots.length + [...replies.values()].reduce((n, r) => n + r.length, 0)}</span>}
        </h2>
        {resolvedCount > 0 && (
          <div role="group" aria-label="Filter comments" className="flex rounded-md border border-line bg-surface p-0.5 text-xs">
            {(
              [
                ["open", `Open (${openCount})`],
                ["resolved", `Resolved (${resolvedCount})`],
                ["all", "All"],
              ] as const
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                onClick={() => setFilter(id)}
                aria-pressed={filter === id}
                className={clsx("rounded px-2 py-1", filter === id ? "bg-subtle font-medium text-fg" : "text-muted hover:text-fg")}
              >
                {label}
              </button>
            ))}
          </div>
        )}
      </div>

      {inMargin && anchored === undefined && hidden > 0 && (
        <p className="text-xs text-muted">
          {hidden === 1 ? "1 comment is" : `${hidden} comments are`} on passages of the text. Click the highlighted text to read {hidden === 1 ? "it" : "them"}.
        </p>
      )}

      {draftAnchor && canComment && (
        <AnchoredComposer
          projectSlug={projectSlug}
          targetType={targetType}
          targetId={targetId}
          anchor={draftAnchor}
          onDone={(c) => {
            onDraftDone?.(c);
            if (c) onActivate?.(c.id);
          }}
        />
      )}

      {isLoading ? (
        <div className="flex items-center gap-2 py-4 text-sm text-muted">
          <Spinner size={14} /> Loading comments…
        </div>
      ) : error ? (
        <ErrorBox error={error} />
      ) : (
        <>
          {shown.length === 0 && (
            <p className="text-sm text-muted">
              {roots.length === 0 ? (hidden ? "No comments on the whole page yet." : "No comments yet.") : filter === "open" ? "All comments are resolved." : "Nothing here."}
              {roots.length === 0 && canComment && " Start the discussion below."}
            </p>
          )}
          <ul className="space-y-3">
            {shown.map((root) => (
              <Thread
                key={root.id}
                root={root}
                replies={replies.get(root.id) ?? []}
                projectSlug={projectSlug}
                targetType={targetType}
                targetId={targetId}
                canComment={canComment}
                isEditor={isEditor}
                myId={myId}
                active={activeId === root.id}
                orphan={!!orphanIds?.has(root.id)}
                onActivate={onActivate}
              />
            ))}
          </ul>
        </>
      )}

      {canComment ? (
        <Composer projectSlug={projectSlug} targetType={targetType} targetId={targetId} placeholder="Write a comment… Markdown, @mentions and [[links]] work." />
      ) : !me?.user ? (
        <p className="rounded-md border border-dashed border-line px-3 py-2.5 text-sm text-muted">
          <Link to={`/login?next=${encodeURIComponent(location.pathname + location.search)}`} className="font-medium text-accent hover:underline">
            Log in
          </Link>{" "}
          to join the discussion.
        </p>
      ) : project && !project.my_role ? (
        <p className="text-sm text-muted">Only project members can comment.</p>
      ) : null}
    </section>
  );
}

// ---------------------------------------------------------------- thread

type ThreadProps = {
  root: Comment;
  replies: Comment[];
  projectSlug: string;
  targetType: string;
  targetId: string;
  canComment: boolean;
  isEditor: boolean;
  myId: string | null;
  active: boolean;
  orphan: boolean;
  onActivate?: (id: string | null) => void;
};

function Thread({ root, replies, projectSlug, targetType, targetId, canComment, isEditor, myId, active, orphan, onActivate }: ThreadProps) {
  const [replying, setReplying] = useState(false);
  const [ghOpen, setGhOpen] = useState(false);
  const resolve = useResolveComment(projectSlug, targetType, targetId);
  const canModerate = canComment && (isEditor || root.created_by.user?.id === myId);
  return (
    <li
      id={`comment-${root.id}`}
      className={clsx(
        "scroll-mt-20 rounded-lg border bg-surface p-3 transition-shadow sm:p-4",
        active ? "border-accent ring-2 ring-accent/20" : "border-line",
        root.resolved && !active && "opacity-75",
      )}
      onClick={onActivate && root.anchor ? () => onActivate(root.id) : undefined}
    >
      {root.anchor && (
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onActivate?.(root.id);
          }}
          className="mb-2.5 flex w-full items-start gap-2 rounded-md border-l-2 border-warn bg-warn-soft/60 px-2.5 py-1.5 text-left text-sm text-fg hover:bg-warn-soft"
          title="Show in the doc"
        >
          <Quote size={13} className="mt-0.5 shrink-0 text-warn" aria-hidden />
          <span className="line-clamp-3 min-w-0 break-words italic">{root.anchor.quote}</span>
          {orphan && (
            <Badge tone="neutral" className="ml-auto shrink-0" title="The quoted text is no longer in the doc">
              Text changed
            </Badge>
          )}
        </button>
      )}
      <CommentItem
        comment={root}
        projectSlug={projectSlug}
        targetType={targetType}
        targetId={targetId}
        canComment={canComment}
        isEditor={isEditor}
        myId={myId}
        extraItems={isEditor ? [{ label: "Create a GitHub issue", icon: <FolderGit2 size={14} />, onClick: () => setGhOpen(true) }] : undefined}
      />
      {(root as Comment & V2Fields).suggestion != null && (
        <p className="mt-2 rounded-md bg-subtle/70 px-2.5 py-1.5 text-xs break-words">
          <span className="mr-1 font-medium text-muted">Suggested edit{(root as V2Fields).suggestion_status !== "open" ? ` (${(root as V2Fields).suggestion_status})` : ""}:</span>
          <del className="text-danger">{root.anchor?.quote}</del> → <ins className="text-ok no-underline">{(root as V2Fields).suggestion || "(delete)"}</ins>
        </p>
      )}
      {replies.length > 0 && (
        <ul className="mt-3 space-y-3 border-l-2 border-line pl-3 sm:ml-3">
          {replies.map((r) => (
            <li key={r.id} id={`comment-${r.id}`} className="scroll-mt-20">
              <CommentItem comment={r} projectSlug={projectSlug} targetType={targetType} targetId={targetId} canComment={canComment} isEditor={isEditor} myId={myId} />
            </li>
          ))}
        </ul>
      )}
      <div className="mt-2.5 flex flex-wrap items-center gap-1">
        {root.resolved && (
          <Badge tone="ok" icon={<Check size={12} />}>
            Resolved {root.resolved_at && <TimeAgo date={root.resolved_at} className="ml-1" />}
          </Badge>
        )}
        {canComment && !replying && (
          <Button
            size="sm"
            variant="ghost"
            icon={<CornerDownRight size={13} />}
            onClick={(e) => {
              e.stopPropagation();
              setReplying(true);
            }}
          >
            Reply
          </Button>
        )}
        {canModerate && (
          <Button
            size="sm"
            variant="ghost"
            loading={resolve.isPending}
            icon={root.resolved ? <RotateCcw size={13} /> : <Check size={13} />}
            onClick={(e) => {
              e.stopPropagation();
              resolve.mutate({ id: root.id, resolved: !root.resolved });
            }}
          >
            {root.resolved ? "Reopen" : "Resolve"}
          </Button>
        )}
        {resolve.error && <span className="text-xs text-danger">{errorMessage(resolve.error)}</span>}
      </div>
      {ghOpen && <CreateGitHubIssueModal projectSlug={projectSlug} targetType="comment" targetId={root.id} onClose={() => setGhOpen(false)} />}
      {replying && (
        <div className="mt-2" onClick={(e) => e.stopPropagation()}>
          <Composer
            projectSlug={projectSlug}
            targetType={targetType}
            targetId={targetId}
            parentId={root.id}
            autoFocus
            placeholder="Write a reply…"
            submitLabel="Reply"
            onDone={() => setReplying(false)}
            onCancel={() => setReplying(false)}
          />
        </div>
      )}
    </li>
  );
}

function CommentItem({
  comment,
  projectSlug,
  targetType,
  targetId,
  canComment,
  isEditor,
  myId,
  extraItems,
}: {
  comment: Comment;
  projectSlug: string;
  targetType: string;
  targetId: string;
  canComment: boolean;
  isEditor: boolean;
  myId: string | null;
  /** more "…" items (the first comment of a thread: "Create a GitHub issue") */
  extraItems?: MenuItem[];
}) {
  const [editing, setEditing] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [text, setText] = useState(comment.body);
  const edit = useEditComment(projectSlug, targetType, targetId);
  const del = useDeleteComment(projectSlug, targetType, targetId);
  const mine = !!myId && comment.created_by.user?.id === myId;
  const items: MenuItem[] = [];
  if (canComment && mine)
    items.push({
      label: "Edit",
      icon: <Pencil size={14} />,
      onClick: () => {
        setText(comment.body);
        setEditing(true);
      },
    });
  if (extraItems?.length) items.push(...extraItems);
  if (canComment && (mine || isEditor)) items.push({ label: "Delete", icon: <Trash2 size={14} />, danger: true, onClick: () => setConfirm(true) });

  const save = () => {
    if (!text.trim()) return;
    edit.mutate({ id: comment.id, body: text }, { onSuccess: () => setEditing(false) });
  };

  return (
    <div className="min-w-0">
      <div className="flex items-center gap-2">
        {(comment as Comment & V2Fields).external || (!comment.created_by.user && (comment as V2Fields).guest_name) ? (
          <span className="inline-flex items-center gap-1.5 text-xs">
            <span className="font-medium text-fg">{(comment as V2Fields).guest_name ?? "Visitor"}</span>
            <Badge tone="neutral">external</Badge>
          </span>
        ) : (
          <ActorBadge actor={comment.created_by} size="sm" />
        )}
        <span className="text-xs text-muted">
          <TimeAgo date={comment.created_at} />
          {comment.edited_at && <span title={`Edited ${new Date(comment.edited_at).toLocaleString()}`}> · edited</span>}
        </span>
        {items.length > 0 && !editing && (
          <Menu
            className="ml-auto"
            label="Comment actions"
            trigger={
              <span className="rounded p-1 text-muted hover:bg-subtle hover:text-fg">
                <MoreHorizontal size={15} />
              </span>
            }
            items={items}
          />
        )}
      </div>
      {editing ? (
        <div className="mt-2 space-y-2" onClick={(e) => e.stopPropagation()}>
          <MentionTextarea
            projectSlug={projectSlug}
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={3}
            autoFocus
            aria-label="Edit comment"
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) save();
              if (e.key === "Escape") setEditing(false);
            }}
          />
          {edit.error && <p className="text-xs text-danger">{errorMessage(edit.error)}</p>}
          <div className="flex justify-end gap-2">
            <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>
              Cancel
            </Button>
            <Button size="sm" variant="primary" loading={edit.isPending} disabled={!text.trim()} onClick={save}>
              Save
            </Button>
          </div>
        </div>
      ) : (
        <div className="mt-1.5 min-w-0 break-words">
          <Markdown projectSlug={projectSlug} compact>
            {comment.body}
          </Markdown>
        </div>
      )}
      <Modal
        open={confirm}
        onClose={() => setConfirm(false)}
        title="Delete this comment?"
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirm(false)}>
              Cancel
            </Button>
            <Button variant="danger" loading={del.isPending} onClick={() => del.mutate(comment.id, { onSuccess: () => setConfirm(false) })}>
              Delete
            </Button>
          </>
        }
      >
        <p className="text-sm text-muted">{!comment.parent_id && comment.reply_count > 0 ? `The ${comment.reply_count} replies will be deleted too. ` : ""}This cannot be undone.</p>
        {del.error && <ErrorBox error={del.error} className="mt-3" />}
      </Modal>
    </div>
  );
}

// ---------------------------------------------------------------- composers

function Composer({
  projectSlug,
  targetType,
  targetId,
  parentId,
  anchor,
  placeholder,
  submitLabel = "Comment",
  autoFocus,
  onDone,
  onCancel,
}: {
  projectSlug: string;
  targetType: string;
  targetId: string;
  parentId?: string;
  anchor?: Anchor | null;
  placeholder?: string;
  submitLabel?: string;
  autoFocus?: boolean;
  onDone?: (c: Comment) => void;
  onCancel?: () => void;
}) {
  const [text, setText] = useState("");
  const add = useAddComment(projectSlug, targetType, targetId);
  const ref = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (autoFocus) ref.current?.focus();
  }, [autoFocus]);
  const submit = () => {
    if (!text.trim() || add.isPending) return;
    add.mutate(
      { body: text, parent_id: parentId ?? null, anchor: anchor ?? null },
      {
        onSuccess: (c) => {
          setText("");
          onDone?.(c);
        },
      },
    );
  };
  return (
    <div className="space-y-2">
      <MentionTextarea
        ref={ref}
        projectSlug={projectSlug}
        value={text}
        onChange={(e) => setText(e.target.value)}
        rows={parentId ? 2 : 3}
        placeholder={placeholder}
        aria-label={parentId ? "Reply" : "New comment"}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
            e.preventDefault();
            submit();
          }
          if (e.key === "Escape" && onCancel) onCancel();
        }}
      />
      {add.error && <p className="text-xs text-danger">{errorMessage(add.error)}</p>}
      <div className="flex items-center justify-end gap-2">
        <span className="mr-auto hidden text-xs text-muted sm:inline">Ctrl/⌘ + Enter to send</span>
        {onCancel && (
          <Button size="sm" variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
        )}
        <Button size="sm" variant="primary" loading={add.isPending} disabled={!text.trim()} onClick={submit}>
          {submitLabel}
        </Button>
      </div>
    </div>
  );
}

function AnchoredComposer({ projectSlug, targetType, targetId, anchor, onDone }: { projectSlug: string; targetType: string; targetId: string; anchor: Anchor; onDone: (c?: Comment) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    ref.current?.scrollIntoView({ behavior: scrollBehavior(), block: "center" });
  }, [anchor]);
  return (
    <div ref={ref} className="rounded-lg border border-accent bg-surface p-3 ring-2 ring-accent/15 sm:p-4">
      <div className="mb-2.5 flex items-start gap-2 rounded-md border-l-2 border-warn bg-warn-soft/60 px-2.5 py-1.5 text-sm">
        <Quote size={13} className="mt-0.5 shrink-0 text-warn" aria-hidden />
        <span className="line-clamp-4 min-w-0 break-words italic">{anchor.quote}</span>
      </div>
      <Composer
        key={anchor.prefix + anchor.quote + anchor.suffix}
        projectSlug={projectSlug}
        targetType={targetType}
        targetId={targetId}
        anchor={anchor}
        autoFocus
        placeholder="Comment on the selected text…"
        onDone={(c) => onDone(c)}
        onCancel={() => onDone()}
      />
    </div>
  );
}
