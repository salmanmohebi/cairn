/** One discussion: posts, replies, answer, resolve, turn into decision, pin (module J). */
import clsx from "clsx";
import { CircleCheckBig, CornerDownRight, Ellipsis, Lock, LockOpen, MessagesSquare, Pencil, Pin, PinOff, Reply, Scale, Trash } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { ApiError, errorMessage } from "@/api/client";
import { useProjectSlug } from "@/api/core";
import { CATEGORY_LABELS, useThread, useThreadActions, type Post, type ThreadCategory, type ThreadDetail } from "@/api/talk";
import { ActorBadge } from "@/components/ActorBadge";
import { Badge } from "@/components/Badge";
import { Button, ButtonLink } from "@/components/Button";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { EmptyState } from "@/components/EmptyState";
import { EntityLink } from "@/components/EntityLink";
import { EntityPageShell } from "@/components/EntityPageShell";
import { ErrorBox } from "@/components/ErrorBox";
import { Input } from "@/components/Input";
import { Markdown } from "@/components/Markdown";
import { MentionTextarea } from "@/components/MentionTextarea";
import { Menu, type MenuItem } from "@/components/Menu";
import { Modal } from "@/components/Modal";
import { Select } from "@/components/Select";
import { PageSpinner } from "@/components/Spinner";
import { TimeAgo } from "@/components/TimeAgo";
import { CategoryIcon, Participants, threadCategoryOptions, ThreadStatusBadge, useTalkPerms } from "./shared";

type Perms = ReturnType<typeof useTalkPerms>;

export default function ThreadPage() {
  const slug = useProjectSlug();
  const { number } = useParams();
  const { data: thread, isLoading, error } = useThread(slug, number);
  if (isLoading) return <PageSpinner />;
  if (error || !thread) {
    const notFound = error instanceof ApiError && error.status === 404;
    return (
      <EmptyState
        icon={<MessagesSquare />}
        title={notFound ? "Question not found" : "Could not load this question"}
        action={<ButtonLink to={`/p/${slug}/ideas?show=questions`}>Open questions</ButtonLink>}
      >
        {notFound ? "It may have been deleted." : errorMessage(error)}
      </EmptyState>
    );
  }
  return <ThreadView slug={slug} thread={thread} />;
}

function ThreadView({ slug, thread }: { slug: string; thread: ThreadDetail }) {
  const perms = useTalkPerms(slug);
  const actions = useThreadActions(slug, thread.number);
  const navigate = useNavigate();
  const location = useLocation();
  const [replyTo, setReplyTo] = useState<Post | null>(null);
  const [modal, setModal] = useState<null | "resolve" | "decision" | "edit">(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const isAuthor = !!perms.me && thread.created_by.user?.id === perms.me.id;
  const canManage = perms.canTalk && (isAuthor || perms.isEditor);

  // scroll to #post-<id> from notification links
  useEffect(() => {
    if (!location.hash) return;
    const el = document.getElementById(location.hash.slice(1));
    if (el) {
      el.scrollIntoView({ block: "center" });
      el.classList.add("ring-2", "ring-accent/40");
      const t = setTimeout(() => el.classList.remove("ring-2", "ring-accent/40"), 2500);
      return () => clearTimeout(t);
    }
  }, [location.hash, thread.posts.length]);

  const { first, tree } = useMemo(() => buildTree(thread.posts), [thread.posts]);

  const menu: MenuItem[] = [];
  if (canManage) menu.push({ label: "Edit title or kind", icon: <Pencil size={14} />, onClick: () => setModal("edit") });
  if (perms.canTalk && perms.isEditor)
    menu.push({
      label: thread.pinned ? "Unpin" : "Pin to the top",
      icon: thread.pinned ? <PinOff size={14} /> : <Pin size={14} />,
      onClick: () => actions.update.mutate({ pinned: !thread.pinned }),
    });
  if (perms.canTalk && perms.isEditor && !thread.resolved_decision) menu.push({ label: "Turn into decision", icon: <Scale size={14} />, onClick: () => setModal("decision") });
  if (canManage && thread.status !== "closed")
    menu.push({ label: "Close without summary", icon: <Lock size={14} />, onClick: () => actions.resolve.mutate({ resolution: "", status: "closed" }) });
  if (perms.canTalk && (isAuthor || perms.isOwner)) {
    menu.push({ divider: true });
    menu.push({
      label: "Delete question",
      icon: <Trash size={14} />,
      danger: true,
      onClick: () => setConfirmDelete(true),
    });
  }

  const resolved = thread.status === "resolved" || thread.status === "closed";
  const headerActions = (
    <>
      {canManage &&
        (resolved ? (
          <Button icon={<LockOpen size={15} />} onClick={() => actions.reopen.mutate()} loading={actions.reopen.isPending}>
            Reopen
          </Button>
        ) : (
          <Button variant="primary" icon={<CircleCheckBig size={15} />} onClick={() => setModal("resolve")}>
            Resolve
          </Button>
        ))}
    </>
  );

  const actionError = [actions.update, actions.resolve, actions.reopen, actions.remove, actions.markAnswer, actions.unmarkAnswer, actions.deletePost].find((m) => m.isError)?.error;

  return (
    <EntityPageShell
      projectSlug={slug}
      targetType="thread"
      targetId={thread.id}
      // questions and discussions are under Ideas › Open questions (the sidebar row)
      breadcrumbs={[{ label: "Ideas", to: `/p/${slug}/ideas?show=questions` }, { label: `Question #${thread.number}` }]}
      title={
        <span className="inline-flex items-start gap-2">
          {thread.pinned && <Pin size={18} className="mt-1.5 shrink-0 text-accent" aria-label="Pinned" />}
          <span>
            <span className="mr-2 font-normal text-muted">#{thread.number}</span>
            {thread.title}
          </span>
        </span>
      }
      badges={<ThreadStatusBadge status={thread.status} />}
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-1.5">
          {CATEGORY_LABELS[thread.category]}
          {thread.target && (
            <>
              <span>· about</span>
              <EntityLink projectSlug={slug} type={thread.target.type} id={thread.target.id} label={thread.target.title} showType />
            </>
          )}
        </span>
      }
      actions={headerActions}
      moreItems={menu}
      properties={{
          canEdit: canManage,
          saving: actions.update.isPending,
          rows: [
            {
              label: "Kind",
              value: CATEGORY_LABELS[thread.category],
              edit: { type: "select", value: thread.category, options: threadCategoryOptions(thread.category), onChange: (v) => actions.update.mutate({ category: v as ThreadCategory }) },
            },
            { label: "Started by", inline: true, value: <ActorBadge actor={thread.created_by} size="sm" /> },
            { label: "Started", value: <TimeAgo date={thread.created_at} /> },
            { label: "Last activity", inline: true, value: <TimeAgo date={thread.last_activity_at} /> },
            { label: "Replies", value: String(thread.reply_count) },
            { label: "People", inline: true, value: <Participants actors={thread.participants} max={6} /> },
          ],
      }}
    >
      <ErrorBox error={actionError} />
      {(thread.resolution || thread.resolved_decision) && (
        <div className="rounded-lg border border-ok/30 bg-ok-soft/60 p-4">
          <p className="mb-1 flex items-center gap-1.5 text-sm font-semibold text-ok">
            <CircleCheckBig size={15} /> {thread.status === "closed" ? "Closed" : "Resolved"}
          </p>
          {thread.resolution && <Markdown projectSlug={slug}>{thread.resolution}</Markdown>}
          {thread.resolved_decision && (
            <p className="mt-2 text-sm">
              Decision:{" "}
              <Link to={thread.resolved_decision.url} className="font-medium text-accent hover:underline">
                {thread.resolved_decision.title}
              </Link>
            </p>
          )}
        </div>
      )}

      {first && (
        <PostCard slug={slug} thread={thread} post={first} perms={perms} canManage={canManage} onReply={setReplyTo} isFirst />
      )}

      <section aria-label="Replies" className="space-y-3">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-fg">
          <MessagesSquare size={15} className="text-muted" /> {thread.reply_count} {thread.reply_count === 1 ? "reply" : "replies"}
        </h2>
        {tree.map((node) => (
          <PostNode
            key={node.post.id}
            node={node}
            depth={0}
            slug={slug}
            thread={thread}
            perms={perms}
            canManage={canManage}
            onReply={setReplyTo}
            onRecordDecision={perms.canTalk && perms.isEditor && !thread.resolved_decision ? () => setModal("decision") : undefined}
          />
        ))}
      </section>

      {perms.canTalk ? (
        thread.status === "closed" ? (
          <p className="flex items-center gap-2 rounded-md border border-line bg-subtle px-3 py-2 text-sm text-muted">
            <Lock size={14} /> This question is closed. {canManage ? "Reopen it to reply." : ""}
          </p>
        ) : (
          <ReplyBox slug={slug} thread={thread} replyTo={replyTo} onClearReply={() => setReplyTo(null)} />
        )
      ) : (
        !perms.me && (
          <p className="text-sm text-muted">
            <Link to={`/login?next=${encodeURIComponent(location.pathname)}`} className="font-medium text-accent hover:underline">
              Log in
            </Link>{" "}
            to take part.
          </p>
        )
      )}

      <ResolveModal open={modal === "resolve"} onClose={() => setModal(null)} slug={slug} thread={thread} />
      <DecisionModal open={modal === "decision"} onClose={() => setModal(null)} slug={slug} thread={thread} />
      <EditModal open={modal === "edit"} onClose={() => setModal(null)} slug={slug} thread={thread} />
      <ConfirmDialog
        open={confirmDelete}
        title="Delete this question?"
        loading={actions.remove.isPending}
        onConfirm={() => actions.remove.mutate(undefined, { onSuccess: () => navigate(`/p/${slug}/ideas?show=questions`) })}
        onClose={() => setConfirmDelete(false)}
      >
        The question and all its replies are deleted. This cannot be undone.
      </ConfirmDialog>
    </EntityPageShell>
  );
}

// ---------------------------------------------------------------- posts

type Node = { post: Post; children: Node[] };

function buildTree(posts: Post[]): { first: Post | null; tree: Node[] } {
  const first = posts.find((p) => p.is_first) ?? posts[0] ?? null;
  const nodes = new Map<string, Node>();
  posts.forEach((p) => nodes.set(p.id, { post: p, children: [] }));
  const roots: Node[] = [];
  for (const p of posts) {
    if (first && p.id === first.id) continue;
    const node = nodes.get(p.id)!;
    const parent = p.parent_post_id && p.parent_post_id !== first?.id ? nodes.get(p.parent_post_id) : undefined;
    if (parent) parent.children.push(node);
    else roots.push(node);
  }
  return { first, tree: roots };
}

type PostProps = { slug: string; thread: ThreadDetail; perms: Perms; canManage: boolean; onReply: (p: Post) => void; onRecordDecision?: () => void };

function PostNode({ node, depth, ...rest }: PostProps & { node: Node; depth: number }) {
  return (
    <div className={clsx(depth > 0 && "border-l-2 border-line pl-3 sm:pl-4")}>
      <PostCard {...rest} post={node.post} />
      {node.children.length > 0 && (
        <div className="mt-3 space-y-3">
          {node.children.map((c) => (
            <PostNode key={c.post.id} node={c} depth={Math.min(depth + 1, 2)} {...rest} />
          ))}
        </div>
      )}
    </div>
  );
}

function PostCard({ slug, thread, post, perms, canManage, onReply, onRecordDecision, isFirst }: PostProps & { post: Post; isFirst?: boolean }) {
  const actions = useThreadActions(slug, thread.number);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(post.body);
  const mine = !!perms.me && post.created_by.user?.id === perms.me.id;
  const canDelete = !isFirst && perms.canTalk && (mine || perms.isEditor);
  const items: MenuItem[] = [];
  if (mine && perms.canTalk)
    items.push({
      label: "Edit",
      icon: <Pencil size={14} />,
      onClick: () => {
        setDraft(post.body);
        setEditing(true);
      },
    });
  if (canDelete)
    items.push({
      label: "Delete",
      icon: <Trash size={14} />,
      danger: true,
      onClick: () => window.confirm("Delete this post and its replies?") && actions.deletePost.mutate(post.id),
    });

  return (
    <article
      id={`post-${post.id}`}
      className={clsx(
        "rounded-lg border bg-surface shadow-xs transition-shadow",
        post.is_answer ? "border-ok/50" : "border-line",
        isFirst && "border-line-strong",
      )}
    >
      <header className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b border-line px-4 py-2 text-sm">
        {isFirst && <CategoryIcon category={thread.category} size={22} />}
        <ActorBadge actor={post.created_by} />
        <span className="text-muted">·</span>
        <TimeAgo date={post.created_at} className="text-xs text-muted" />
        {post.edited_at && <span className="text-xs text-muted" title={`Edited ${new Date(post.edited_at).toLocaleString()}`}>(edited)</span>}
        {post.is_answer && (
          <Badge tone="ok" icon={<CircleCheckBig size={11} />}>
            Answer
          </Badge>
        )}
        <span className="flex-1" />
        {items.length > 0 && (
          <Menu
            label="Post actions"
            trigger={
              <span className="rounded p-1 text-muted hover:bg-subtle hover:text-fg">
                <Ellipsis size={15} />
              </span>
            }
            items={items}
          />
        )}
      </header>
      <div className="px-4 py-3">
        {editing ? (
          <form
            className="space-y-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (draft.trim()) actions.editPost.mutate({ id: post.id, body: draft }, { onSuccess: () => setEditing(false) });
            }}
          >
            <MentionTextarea projectSlug={slug} value={draft} onChange={(e) => setDraft(e.target.value)} rows={5} autoFocus aria-label="Edit post" />
            <ErrorBox error={actions.editPost.error} />
            <div className="flex justify-end gap-2">
              <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>
                Cancel
              </Button>
              <Button size="sm" type="submit" variant="primary" loading={actions.editPost.isPending} disabled={!draft.trim()}>
                Save
              </Button>
            </div>
          </form>
        ) : (
          <Markdown projectSlug={slug}>{post.body}</Markdown>
        )}
      </div>
      <footer className="flex flex-wrap items-center gap-2 px-4 pb-3">
        <span className="flex-1" />
        {/* P9: the marked answer can become a decision in one step */}
        {post.is_answer && onRecordDecision && (
          <Button size="sm" variant="ghost" icon={<Scale size={13} />} onClick={onRecordDecision}>
            Record as decision
          </Button>
        )}
        {!isFirst && canManage && thread.status !== "closed" && (
          <Button
            size="sm"
            variant="ghost"
            icon={<CircleCheckBig size={13} />}
            onClick={() => (post.is_answer ? actions.unmarkAnswer.mutate() : actions.markAnswer.mutate(post.id))}
            loading={actions.markAnswer.isPending || actions.unmarkAnswer.isPending}
          >
            {post.is_answer ? "Not the answer" : "Mark as answer"}
          </Button>
        )}
        {perms.canTalk && thread.status !== "closed" && (
          <Button size="sm" variant="ghost" icon={<Reply size={13} />} onClick={() => onReply(post)}>
            Reply
          </Button>
        )}
      </footer>
    </article>
  );
}

function ReplyBox({ slug, thread, replyTo, onClearReply }: { slug: string; thread: ThreadDetail; replyTo: Post | null; onClearReply: () => void }) {
  const actions = useThreadActions(slug, thread.number);
  const [body, setBody] = useState("");
  const [focusKey, setFocusKey] = useState(0);
  useEffect(() => {
    if (replyTo) {
      setFocusKey((k) => k + 1);
      document.getElementById("reply-box")?.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  }, [replyTo]);
  const send = () => {
    if (!body.trim()) return;
    actions.reply.mutate(
      { body, parent_post_id: replyTo && !replyTo.is_first ? replyTo.id : null },
      {
        onSuccess: (p) => {
          setBody("");
          onClearReply();
          setTimeout(() => document.getElementById(`post-${p.id}`)?.scrollIntoView({ block: "center", behavior: "smooth" }), 300);
        },
      },
    );
  };
  return (
    <form
      id="reply-box"
      className="space-y-2 rounded-lg border border-line bg-surface p-3 shadow-xs"
      onSubmit={(e) => {
        e.preventDefault();
        send();
      }}
    >
      {replyTo && !replyTo.is_first && (
        <p className="flex items-center gap-1.5 text-xs text-muted">
          <CornerDownRight size={13} /> Replying to <ActorBadge actor={replyTo.created_by} size="sm" showAvatar={false} />
          <button type="button" onClick={onClearReply} className="ml-1 text-accent hover:underline">
            cancel
          </button>
        </p>
      )}
      <MentionTextarea
        key={focusKey}
        autoFocus={focusKey > 0}
        projectSlug={slug}
        value={body}
        onChange={(e) => setBody(e.target.value)}
        rows={4}
        placeholder="Write a reply. Markdown works; type @ to mention a member."
        aria-label="Reply"
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
            e.preventDefault();
            send();
          }
        }}
      />
      <ErrorBox error={actions.reply.error} />
      <div className="flex items-center justify-between gap-2">
        <span className="hidden text-xs text-muted sm:inline">Ctrl/⌘ + Enter to send</span>
        <Button type="submit" variant="primary" loading={actions.reply.isPending} disabled={!body.trim()}>
          Post reply
        </Button>
      </div>
    </form>
  );
}

// ---------------------------------------------------------------- modals

function ResolveModal({ open, onClose, slug, thread }: { open: boolean; onClose: () => void; slug: string; thread: ThreadDetail }) {
  const actions = useThreadActions(slug, thread.number);
  const answer = thread.posts.find((p) => p.is_answer);
  const [text, setText] = useState("");
  const [status, setStatus] = useState<"resolved" | "closed">("resolved");
  useEffect(() => {
    if (open) setText(thread.resolution || "");
  }, [open, thread.resolution]);
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Resolve the question"
      size="lg"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={actions.resolve.isPending} onClick={() => actions.resolve.mutate({ resolution: text, status }, { onSuccess: onClose })}>
            {status === "resolved" ? "Resolve" : "Close"}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <MentionTextarea
          projectSlug={slug}
          label="Summary"
          hint="What did the team agree on? People who follow this question will see it."
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={5}
          autoFocus
        />
        {answer && !text && (
          <Button size="sm" variant="ghost" onClick={() => setText(answer.body)}>
            Use the marked answer
          </Button>
        )}
        <Select
          label="Mark as"
          value={status}
          onChange={(e) => setStatus(e.target.value as "resolved" | "closed")}
          options={[
            { value: "resolved", label: "Resolved: we have an outcome" },
            { value: "closed", label: "Closed: no outcome, no more replies" },
          ]}
        />
        <ErrorBox error={actions.resolve.error} />
      </div>
    </Modal>
  );
}

function DecisionModal({ open, onClose, slug, thread }: { open: boolean; onClose: () => void; slug: string; thread: ThreadDetail }) {
  const actions = useThreadActions(slug, thread.number);
  const navigate = useNavigate();
  const answer = thread.posts.find((p) => p.is_answer);
  const [title, setTitle] = useState(thread.title);
  const [decision, setDecision] = useState("");
  const [status, setStatus] = useState<"accepted" | "proposed">("accepted");
  useEffect(() => {
    if (open) {
      setTitle(thread.title);
      setDecision(thread.resolution || answer?.body || "");
    }
  }, [open, thread.title, thread.resolution, answer?.body]);
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Turn into a decision"
      size="lg"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            icon={<Scale size={14} />}
            loading={actions.toDecision.isPending}
            disabled={!title.trim()}
            onClick={() =>
              actions.toDecision.mutate(
                { title: title.trim(), decision, status },
                {
                  onSuccess: (r) => {
                    onClose();
                    navigate(r.decision.url);
                  },
                },
              )
            }
          >
            Record decision
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <p className="text-sm text-muted">This records a decision in the decision log, links it to this question, and marks the question as resolved.</p>
        <Input label="Decision title" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={500} />
        <MentionTextarea projectSlug={slug} label="What was decided" value={decision} onChange={(e) => setDecision(e.target.value)} rows={5} hint="Markdown. The first post becomes the context." />
        <Select
          label="Status"
          value={status}
          onChange={(e) => setStatus(e.target.value as "accepted" | "proposed")}
          options={[
            { value: "accepted", label: "Accepted" },
            { value: "proposed", label: "Proposed (not final yet)" },
          ]}
        />
        <ErrorBox error={actions.toDecision.error} />
      </div>
    </Modal>
  );
}

function EditModal({ open, onClose, slug, thread }: { open: boolean; onClose: () => void; slug: string; thread: ThreadDetail }) {
  const actions = useThreadActions(slug, thread.number);
  const [title, setTitle] = useState(thread.title);
  const [category, setCategory] = useState<ThreadCategory>(thread.category);
  useEffect(() => {
    if (open) {
      setTitle(thread.title);
      setCategory(thread.category);
    }
  }, [open, thread.title, thread.category]);
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Edit question"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={actions.update.isPending} disabled={!title.trim()} onClick={() => actions.update.mutate({ title: title.trim(), category }, { onSuccess: onClose })}>
            Save
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Input label="Title" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={500} />
        <Select label="Kind" value={category} onChange={(e) => setCategory(e.target.value as ThreadCategory)} options={threadCategoryOptions(thread.category)} />
        <ErrorBox error={actions.update.error} />
      </div>
    </Modal>
  );
}
