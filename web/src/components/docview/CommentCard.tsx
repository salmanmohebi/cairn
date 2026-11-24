/**
 * One comment thread as a card (margin, bottom sheet, detached group): author, time, Markdown
 * body, suggested edit (old -> new, Accept / Reject), replies, Reply, Resolve/Reopen. Like Google
 * Docs: until the card is picked, the replies are folded (a count instead) and Reply / Resolve show
 * only on hover or keyboard focus. The card can take the focus.
 */
import clsx from "clsx";
import { ArrowRight, Check, CircleCheckBig, CornerDownRight, Link2, MoreHorizontal, Pencil, Quote, RotateCcw, Scale, Trash2, Unlink, UserRound, X } from "lucide-react";
import { forwardRef, useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { errorMessage } from "@/api/client";
import { ActorBadge } from "../ActorBadge";
import { Badge } from "../Badge";
import { Button } from "../Button";
import { Markdown } from "../Markdown";
import { MentionTextarea } from "../MentionTextarea";
import { Menu, type MenuItem } from "../Menu";
import { TimeAgo } from "../TimeAgo";
import { showUndoToast } from "../UndoToast";
import { useAddDocComment, useAnswerComment, useCommentAction, useDeleteDocComment, useEditDocComment, type DocComment } from "./api";

/** P9: what a reply can do about the answer of its thread (the asker or an editor). */
type AnswerControls = { mark: (c: DocComment, recordDecision: boolean) => void; unmark: (c: DocComment) => void; canRecord: boolean };

export type Abilities = {
  /** may write comments and replies */
  comment: boolean;
  /** editor: may resolve/delete any thread, reject any suggestion */
  moderate: boolean;
  /** may accept suggestions (applies the edit) */
  accept: boolean;
  myUserId: string | null;
  /** share-link visitor (guest): no menus, a name field */
  guest: boolean;
};

export type CardProps = {
  projectSlug: string;
  targetType: string;
  targetId: string;
  shareToken?: string;
  root: DocComment;
  replies: DocComment[];
  can: Abilities;
  active?: boolean;
  hovered?: boolean;
  /** the quoted text is gone from the document */
  detached?: boolean;
  /** the text was found again only roughly (it changed a little) */
  moved?: boolean;
  /** show the quoted text at the top (lists, detached group) */
  showQuote?: boolean;
  onActivate?: (id: string | null) => void;
  onHover?: (id: string | null) => void;
  onAccept?: (c: DocComment) => Promise<unknown>;
  style?: CSSProperties;
  className?: string;
};

export const CommentCard = forwardRef<HTMLDivElement, CardProps>(function CommentCard(
  { projectSlug, targetType, targetId, shareToken, root, replies, can, active, hovered, detached, moved, showQuote, onActivate, onHover, onAccept, style, className },
  ref,
) {
  const [replying, setReplying] = useState(false);
  const [showAll, setShowAll] = useState(false);
  const [acceptError, setAcceptError] = useState<string | null>(null);
  const [accepting, setAccepting] = useState(false);
  const action = useCommentAction(projectSlug, targetType, targetId);
  const answer = useAnswerComment(projectSlug, targetType, targetId);
  const isAuthor = !!can.myUserId && root.created_by.user?.id === can.myUserId;
  const canResolve = !can.guest && can.comment && (can.moderate || isAuthor);
  const sugg = root.suggestion !== null && root.suggestion !== undefined;
  const answered = replies.some((r) => r.is_answer);
  // P9: the person who asked (or an editor) marks the reply that answers; it resolves the thread
  const answerControls: AnswerControls | undefined =
    canResolve && !sugg
      ? {
          canRecord: can.moderate,
          mark: (c, recordDecision) =>
            answer.mutate(
              { commentId: c.id, answer: true, recordDecision },
              {
                onSuccess: (r) =>
                  showUndoToast(
                    r?.decision
                      ? { message: `Marked the answer and recorded decision D${r.decision.number}` }
                      : {
                          message: "Marked as the answer",
                          undo: async () => {
                            await answer.mutateAsync({ commentId: c.id, answer: false });
                            if (!root.resolved) await action.mutateAsync({ commentId: root.id, action: "reopen" });
                          },
                        },
                  ),
              },
            ),
          unmark: (c) => answer.mutate({ commentId: c.id, answer: false }),
        }
      : undefined;
  const open = sugg && root.suggestion_status === "open";
  const folded = !active;
  const hiddenReplies = !active && !showAll && replies.length > 2 ? replies.length - 2 : 0;
  const shownReplies = hiddenReplies ? replies.slice(-2) : replies;

  useEffect(() => {
    if (!active) setReplying(false);
  }, [active]);

  const accept = async () => {
    if (!onAccept) return;
    setAccepting(true);
    setAcceptError(null);
    try {
      await onAccept(root);
    } catch (err) {
      setAcceptError(errorMessage(err));
    } finally {
      setAccepting(false);
    }
  };

  return (
    <div
      ref={ref}
      id={`comment-${root.id}`}
      data-thread={root.id}
      style={style}
      role="group"
      aria-label={sugg ? "Suggested edit" : "Comment"}
      tabIndex={0}
      onMouseEnter={() => onHover?.(root.id)}
      onMouseLeave={() => onHover?.(null)}
      onClick={() => onActivate?.(root.id)}
      onKeyDown={(e) => {
        if ((e.key === "Enter" || e.key === " ") && e.target === e.currentTarget) {
          e.preventDefault();
          onActivate?.(root.id);
        }
      }}
      className={clsx(
        "docview-card group/card rounded-lg border bg-surface p-3 text-sm shadow-sm transition-[box-shadow,border-color,transform,top] duration-150",
        "focus-visible:outline-2 focus-visible:outline-accent",
        active ? "border-accent shadow-md ring-2 ring-accent/20" : hovered ? "border-line-strong shadow" : "border-line",
        root.resolved && !active && "opacity-70",
        className,
      )}
    >
      {(showQuote || detached) && root.anchor && (
        <div className="mb-2 flex items-start gap-1.5 rounded border-l-2 border-warn bg-warn-soft/50 px-2 py-1 text-xs">
          <Quote size={12} className="mt-0.5 shrink-0 text-warn" aria-hidden />
          <span className="line-clamp-3 min-w-0 break-words text-fg italic">{root.anchor.quote}</span>
        </div>
      )}
      {(detached || moved) && !(sugg && !open) && (
        <p className="mb-2 flex items-center gap-1 text-xs text-muted">
          <Unlink size={12} aria-hidden />
          {detached ? "The text this was about is gone." : "The text changed a little since this was written."}
        </p>
      )}

      <CommentBody projectSlug={projectSlug} targetType={targetType} targetId={targetId} shareToken={shareToken} c={root} can={can} />

      {sugg && (
        <div className="mt-2 rounded-md border border-line bg-subtle/60 p-2 text-xs">
          <p className="mb-1 font-medium text-muted">
            Suggested edit
            {root.suggestion_status === "accepted" && (
              <Badge tone="ok" className="ml-1.5">
                accepted
              </Badge>
            )}
            {root.suggestion_status === "rejected" && (
              <Badge tone="neutral" className="ml-1.5">
                rejected
              </Badge>
            )}
          </p>
          <p className="break-words">
            <del className="rounded bg-danger-soft px-0.5 text-danger decoration-danger/60">{root.anchor?.quote}</del>
            <ArrowRight size={12} className="mx-1 inline text-muted" aria-label="becomes" />
            {root.suggestion ? <ins className="rounded bg-ok-soft px-0.5 text-ok no-underline">{root.suggestion}</ins> : <span className="text-muted italic">(delete)</span>}
          </p>
          {open && (can.accept || can.moderate || isAuthor) && !can.guest && (
            <div className="mt-2 flex flex-wrap gap-1.5" onClick={(e) => e.stopPropagation()}>
              {can.accept && onAccept && (
                <Button size="sm" variant="primary" icon={<Check size={13} />} loading={accepting} onClick={accept} disabled={detached}>
                  Accept
                </Button>
              )}
              {(can.moderate || isAuthor) && (
                <Button size="sm" variant="ghost" icon={<X size={13} />} loading={action.isPending && action.variables?.action === "reject"} onClick={() => action.mutate({ commentId: root.id, action: "reject" })}>
                  {isAuthor && !can.moderate ? "Withdraw" : "Reject"}
                </Button>
              )}
            </div>
          )}
          {acceptError && <p className="mt-1.5 text-danger">{acceptError}</p>}
        </div>
      )}

      {replies.length > 0 && folded && (
        <p className="mt-1.5 flex items-center gap-1 text-xs text-muted">
          <CornerDownRight size={12} aria-hidden />
          {replies.length} {replies.length === 1 ? "reply" : "replies"}
        </p>
      )}
      {replies.length > 0 && !folded && (
        <div className="mt-2.5 space-y-2.5 border-t border-line pt-2.5">
          {hiddenReplies > 0 && (
            <button
              type="button"
              className="text-xs font-medium text-accent hover:underline"
              onClick={(e) => {
                e.stopPropagation();
                setShowAll(true);
              }}
            >
              Show {hiddenReplies} more {hiddenReplies === 1 ? "reply" : "replies"}
            </button>
          )}
          {shownReplies.map((r) => (
            <CommentBody key={r.id} projectSlug={projectSlug} targetType={targetType} targetId={targetId} shareToken={shareToken} c={r} can={can} reply answer={answerControls} />
          ))}
        </div>
      )}

      <div
        className={clsx("docview-noprint mt-2 flex-wrap items-center gap-1", folded && !root.resolved && !hovered ? "hidden group-hover/card:flex group-focus-within/card:flex" : "flex")}
        onClick={(e) => e.stopPropagation()}
      >
        {root.resolved && (
          <Badge tone="ok" icon={<Check size={12} />}>
            {sugg && root.suggestion_status !== "open" ? "Done" : answered ? "Answered" : "Resolved"}
          </Badge>
        )}
        {can.comment && !replying && (
          <Button
            size="sm"
            variant="ghost"
            icon={<CornerDownRight size={13} />}
            onClick={() => {
              setReplying(true);
              onActivate?.(root.id);
            }}
          >
            Reply
          </Button>
        )}
        {canResolve && !(sugg && root.suggestion_status !== "open") && (
          <Button
            size="sm"
            variant="ghost"
            loading={action.isPending && (action.variables?.action === "resolve" || action.variables?.action === "reopen")}
            icon={root.resolved ? <RotateCcw size={13} /> : <Check size={13} />}
            onClick={() =>
              root.resolved
                ? action.mutate({ commentId: root.id, action: "reopen" })
                : action.mutate(
                    { commentId: root.id, action: "resolve" },
                    // P6: resolve at once; Undo reopens the thread
                    { onSuccess: () => showUndoToast({ message: "Comment resolved", undo: () => action.mutateAsync({ commentId: root.id, action: "reopen" }) }) },
                  )
            }
          >
            {root.resolved ? "Reopen" : "Resolve"}
          </Button>
        )}
        {action.error && <span className="text-xs text-danger">{errorMessage(action.error)}</span>}
        {answer.error && <span className="text-xs text-danger">{errorMessage(answer.error)}</span>}
      </div>

      {replying && (
        <div className="mt-2" onClick={(e) => e.stopPropagation()}>
          <ReplyBox projectSlug={projectSlug} targetType={targetType} targetId={targetId} shareToken={shareToken} parentId={root.id} guest={can.guest} onDone={() => setReplying(false)} />
        </div>
      )}
    </div>
  );
});

function Author({ c }: { c: DocComment }) {
  if (c.external || (!c.created_by.user && c.guest_name)) {
    return (
      <span className="inline-flex min-w-0 items-center gap-1.5 text-xs">
        <span className="inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-subtle text-muted">
          <UserRound size={11} aria-hidden />
        </span>
        <span className="truncate font-medium text-fg">{c.guest_name ?? "Visitor"}</span>
        <Badge tone="neutral">external</Badge>
      </span>
    );
  }
  return <ActorBadge actor={c.created_by} size="sm" />;
}

function CommentBody({ projectSlug, targetType, targetId, shareToken, c, can, reply, answer }: { projectSlug: string; targetType: string; targetId: string; shareToken?: string; c: DocComment; can: Abilities; reply?: boolean; answer?: AnswerControls }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(c.body);
  const [copied, setCopied] = useState(false);
  const edit = useEditDocComment(projectSlug, targetType, targetId);
  const del = useDeleteDocComment(projectSlug, targetType, targetId);
  const mine = !!can.myUserId && c.created_by.user?.id === can.myUserId;
  const items: MenuItem[] = [];
  if (reply && answer) {
    if (c.is_answer) items.push({ label: "Not the answer", icon: <RotateCcw size={14} />, onClick: () => answer.unmark(c) });
    else {
      items.push({ label: "Mark as the answer", icon: <CircleCheckBig size={14} />, onClick: () => answer.mark(c, false) });
      if (answer.canRecord) items.push({ label: "Mark as the answer and record a decision", icon: <Scale size={14} />, onClick: () => answer.mark(c, true) });
    }
  }
  if (!can.guest) {
    items.push({
      label: copied ? "Copied" : "Copy link to comment",
      icon: <Link2 size={14} />,
      onClick: () => {
        const url = new URL(window.location.href);
        url.searchParams.set("comment", c.parent_id ?? c.id);
        url.hash = "";
        navigator.clipboard?.writeText(url.toString()).then(() => {
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1500);
        }, () => undefined);
      },
    });
    if (can.comment && mine) items.push({ label: "Edit", icon: <Pencil size={14} />, onClick: () => (setText(c.body), setEditing(true)) });
    if (can.comment && (mine || can.moderate))
      items.push({
        label: reply ? "Delete reply" : "Delete thread",
        icon: <Trash2 size={14} />,
        danger: true,
        onClick: () => {
          if (window.confirm(reply || !c.reply_count ? "Delete this comment?" : `Delete this comment and its ${c.reply_count} replies?`)) del.mutate(c.id);
        },
      });
  }
  const save = () => {
    if (!text.trim()) return;
    edit.mutate({ commentId: c.id, body: text }, { onSuccess: () => setEditing(false) });
  };
  return (
    <div className="min-w-0">
      <div className="flex items-center gap-1.5">
        <Author c={c} />
        <span className="shrink-0 text-xs text-muted">
          <TimeAgo date={c.created_at} />
          {c.edited_at && " · edited"}
        </span>

        {items.length > 0 && !editing && (
          <span onClick={(e) => e.stopPropagation()} className="docview-noprint ml-auto">
            <Menu
              label="Comment actions"
              trigger={
                <span className="rounded p-0.5 text-muted hover:bg-subtle hover:text-fg">
                  <MoreHorizontal size={15} />
                </span>
              }
              items={items}
            />
          </span>
        )}
      </div>
      {c.is_answer && (
        <p className="mt-0.5 inline-flex items-center gap-1 text-meta font-medium text-ok">
          <CircleCheckBig size={12} aria-hidden /> The answer
        </p>
      )}
      {editing ? (
        <div className="mt-1.5 space-y-1.5" onClick={(e) => e.stopPropagation()}>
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
          <div className="flex justify-end gap-1.5">
            <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>
              Cancel
            </Button>
            <Button size="sm" variant="primary" loading={edit.isPending} disabled={!text.trim()} onClick={save}>
              Save
            </Button>
          </div>
        </div>
      ) : c.body.trim() ? (
        <div className="mt-1 min-w-0 break-words">
          <Markdown projectSlug={projectSlug} shareToken={shareToken} compact>
            {c.body}
          </Markdown>
        </div>
      ) : null}
      {del.error && <p className="text-xs text-danger">{errorMessage(del.error)}</p>}
    </div>
  );
}

const GUEST_NAME_KEY = "cairn-guest-name";

export function readGuestName(): string {
  try {
    return localStorage.getItem(GUEST_NAME_KEY) ?? "";
  } catch {
    return "";
  }
}

export function saveGuestName(name: string) {
  try {
    localStorage.setItem(GUEST_NAME_KEY, name);
  } catch {
    /* storage may be blocked */
  }
}

export function GuestName({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <label className="block text-xs text-muted">
      Your name (shown with your comment)
      <input
        value={value}
        onChange={(e) => onChange(e.target.value)}
        maxLength={80}
        className="mt-1 block w-full rounded-md border border-line bg-surface px-2 py-1.5 text-sm text-fg focus:border-accent focus:outline-none"
        placeholder="For example: Dr. Rossi"
      />
    </label>
  );
}

/** A small text box for comments in the document view (mentions for members; plain for guests). */
export function CommentInput({ projectSlug, guest, value, onChange, onSubmit, onCancel, placeholder, label, rows = 2, autoFocus }: { projectSlug: string; guest: boolean; value: string; onChange: (v: string) => void; onSubmit: () => void; onCancel?: () => void; placeholder?: string; label: string; rows?: number; autoFocus?: boolean }) {
  const ref = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (autoFocus) ref.current?.focus({ preventScroll: true });
  }, [autoFocus]);
  const onKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      onSubmit();
    }
    if (e.key === "Escape") onCancel?.();
  };
  if (guest) {
    return (
      <textarea
        ref={ref}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        rows={rows}
        maxLength={5000}
        placeholder={placeholder}
        aria-label={label}
        onKeyDown={onKeyDown}
        className="block w-full resize-y rounded-md border border-line bg-surface px-2.5 py-1.5 text-sm text-fg focus:border-accent focus:outline-none"
      />
    );
  }
  return <MentionTextarea ref={ref} projectSlug={projectSlug} value={value} onChange={(e) => onChange(e.target.value)} rows={rows} placeholder={placeholder} aria-label={label} onKeyDown={onKeyDown} />;
}

function ReplyBox({ projectSlug, targetType, targetId, shareToken, parentId, guest, onDone }: { projectSlug: string; targetType: string; targetId: string; shareToken?: string; parentId: string; guest: boolean; onDone: () => void }) {
  const [text, setText] = useState("");
  const [name, setName] = useState(readGuestName);
  const add = useAddDocComment(projectSlug, targetType, targetId, shareToken);
  const submit = () => {
    if (!text.trim() || add.isPending || (guest && !name.trim())) return;
    if (guest) saveGuestName(name.trim());
    add.mutate({ body: text, parent_id: parentId, ...(guest ? { guest_name: name.trim() } : {}) }, { onSuccess: () => (setText(""), onDone()) });
  };
  return (
    <div className="space-y-1.5">
      {guest && <GuestName value={name} onChange={setName} />}
      <CommentInput projectSlug={projectSlug} guest={guest} value={text} onChange={setText} onSubmit={submit} onCancel={onDone} placeholder="Reply…" label="Reply" autoFocus />
      {add.error && <p className="text-xs text-danger">{errorMessage(add.error)}</p>}
      <div className="flex justify-end gap-1.5">
        <Button size="sm" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        <Button size="sm" variant="primary" loading={add.isPending} disabled={!text.trim() || (guest && !name.trim())} onClick={submit}>
          Reply
        </Button>
      </div>
    </div>
  );
}

export function SectionTitle({ children, icon }: { children: ReactNode; icon?: ReactNode }) {
  return <h3 className="mb-2 flex items-center gap-1.5 text-xs font-semibold tracking-wide text-muted uppercase">{icon}{children}</h3>;
}
