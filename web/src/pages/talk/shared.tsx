/** Shared pieces of the discussion pages (module J). */
import { FormattingHelp } from "@/pages/docs/FormattingHelp";
import { typeLabel } from "@/components/EntityLink";
import clsx from "clsx";
import { CircleCheckBig, CircleQuestionMark, FlaskConical, Lock, Megaphone, MessageSquare, MessagesSquare, Pin, Scale, Search, Vote, type LucideIcon } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { errorMessage } from "@/api/client";
import { useMe, useProject } from "@/api/core";
import { CATEGORY_LABELS, THREAD_CATEGORIES, useCreateThread, type Thread, type ThreadCategory } from "@/api/talk";
import { ActorBadge, Avatar } from "@/components/ActorBadge";
import { Badge } from "@/components/Badge";
import { Button } from "@/components/Button";
import { EntityLink } from "@/components/EntityLink";
import { ErrorBox } from "@/components/ErrorBox";
import { Input } from "@/components/Input";
import { MentionTextarea } from "@/components/MentionTextarea";
import { Modal } from "@/components/Modal";
import { Select } from "@/components/Select";
import { TimeAgo } from "@/components/TimeAgo";

export const CATEGORY_META: Record<ThreadCategory, { icon: LucideIcon; tone: string; hint: string }> = {
  question: { icon: CircleQuestionMark, tone: "text-violet bg-violet-soft", hint: "Ask the team something" },
  proposal: { icon: Vote, tone: "text-info bg-info-soft", hint: "Suggest a plan and get feedback" },
  result: { icon: FlaskConical, tone: "text-ok bg-ok-soft", hint: "Talk about a result" },
  announcement: { icon: Megaphone, tone: "text-warn bg-warn-soft", hint: "Tell everyone" },
  general: { icon: MessageSquare, tone: "text-muted bg-subtle", hint: "Anything else" },
  review: { icon: Search, tone: "text-accent bg-accent-soft", hint: "Ask for a review" },
};

export function CategoryIcon({ category, size = 32 }: { category: ThreadCategory; size?: number }) {
  const meta = CATEGORY_META[category] ?? CATEGORY_META.general;
  return (
    <span className={clsx("inline-flex shrink-0 items-center justify-center rounded-full", meta.tone)} style={{ width: size, height: size }} aria-hidden>
      <meta.icon size={size * 0.5} />
    </span>
  );
}

export function ThreadStatusBadge({ status }: { status: Thread["status"] }) {
  if (status === "open") return <Badge tone="info">open</Badge>;
  if (status === "answered") return <Badge tone="ok" icon={<CircleCheckBig size={11} />}>answered</Badge>;
  if (status === "resolved") return <Badge tone="ok" icon={<CircleCheckBig size={11} />}>resolved</Badge>;
  return <Badge icon={<Lock size={11} />}>closed</Badge>;
}

/** What the current viewer may do in this project's discussions. */
export function useTalkPerms(slug: string) {
  const { data: me } = useMe();
  const { data: project } = useProject(slug);
  const writeScope = (me?.scopes ?? []).includes("write");
  const member = !!me?.user && !!project?.my_role;
  return {
    me: me?.user ?? null,
    canTalk: member && writeScope,
    isEditor: !!project?.can_write,
    isOwner: project?.my_role === "owner" && writeScope,
  };
}

export function Participants({ actors, max = 4 }: { actors: Thread["participants"]; max?: number }) {
  if (!actors.length) return null;
  const shown = actors.slice(0, max);
  return (
    <span className="flex -space-x-1.5" title={actors.map((a) => (a.agent ? `${a.agent.name} (for ${a.user?.name})` : a.user?.name)).join(", ")}>
      {shown.map((a, i) => (
        <span key={i} className="rounded-full ring-2 ring-surface">
          <Avatar name={a.agent?.name ?? a.user?.name ?? "?"} size={20} />
        </span>
      ))}
      {actors.length > max && <span className="flex h-5 items-center rounded-full bg-subtle px-1.5 text-meta text-muted ring-2 ring-surface">+{actors.length - max}</span>}
    </span>
  );
}

/** One row in a list of discussions. */
export function ThreadRow({ slug, t, showTarget = true }: { slug: string; t: Thread; showTarget?: boolean }) {
  return (
    <li className="flex gap-3 px-4 py-3 hover:bg-subtle/60">
      <CategoryIcon category={t.category} />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          {t.pinned && <Pin size={13} className="text-accent" aria-label="Pinned" />}
          <Link to={`/p/${slug}/discussions/${t.number}`} className="min-w-0 font-medium text-fg hover:text-accent">
            {t.title}
          </Link>
          <ThreadStatusBadge status={t.status} />
          {t.resolved_decision && (
            <Badge tone="violet" icon={<Scale size={11} />}>
              decision
            </Badge>
          )}
        </div>
        {t.excerpt && <p className="mt-0.5 line-clamp-2 text-sm text-muted">{t.excerpt}</p>}
        <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
          <span>
            #{t.number} · {CATEGORY_LABELS[t.category]}
          </span>
          <ActorBadge actor={t.created_by} size="sm" />
          {showTarget && t.target && (
            <span className="inline-flex min-w-0 items-center gap-1">
              about <EntityLink projectSlug={slug} type={t.target.type} id={t.target.id} label={t.target.title} showType />
            </span>
          )}
          <span className="inline-flex items-center gap-1">
            <MessagesSquare size={12} aria-hidden /> {t.reply_count} {t.reply_count === 1 ? "reply" : "replies"}
          </span>
          <TimeAgo date={t.last_activity_at} />
        </div>
      </div>
      <div className="hidden shrink-0 sm:block">
        <Participants actors={t.participants} />
      </div>
    </li>
  );
}

/** Form to start a discussion (optionally about an entity). Used in a modal and in the home composer. */
export function NewThreadForm({
  slug,
  target,
  onDone,
  onCancel,
  initialCategory = "question",
  autoFocus,
}: {
  slug: string;
  target?: { type: string; id: string; title?: string } | null;
  onDone?: (t: { number: number }) => void;
  onCancel?: () => void;
  initialCategory?: ThreadCategory;
  autoFocus?: boolean;
}) {
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [category, setCategory] = useState<ThreadCategory>(initialCategory);
  const create = useCreateThread(slug);
  const submit = () => {
    if (!title.trim() || !body.trim()) return;
    create.mutate(
      { title: title.trim(), body, category, target_type: target?.type ?? null, target_id: target?.id ?? null },
      {
        onSuccess: (t) => {
          setTitle("");
          setBody("");
          onDone?.(t);
        },
      },
    );
  };
  return (
    <form
      className="space-y-3"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      {target && (
        <p className="text-sm text-muted">
          About{" "}
          <EntityLink projectSlug={slug} type={target.type} id={target.id} label={target.title} showType />
          <span className="sr-only"> ({typeLabel(target.type)})</span>
        </p>
      )}
      <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_11rem]">
        <Input label="Title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="What do you want to talk about?" maxLength={500} required autoFocus={autoFocus} />
        <Select
          label="Kind"
          value={category}
          onChange={(e) => setCategory(e.target.value as ThreadCategory)}
          options={THREAD_CATEGORIES.map((c) => ({ value: c, label: CATEGORY_LABELS[c] }))}
        />
      </div>
      <MentionTextarea
        projectSlug={slug}
        label="Message"
        hint={<>{CATEGORY_META[category].hint}. Markdown works. <FormattingHelp /></>}
        value={body}
        onChange={(e) => setBody(e.target.value)}
        rows={5}
        required
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
            e.preventDefault();
            submit();
          }
        }}
      />
      <ErrorBox error={create.error ? errorMessage(create.error) : null} />
      <div className="flex justify-end gap-2">
        {onCancel && (
          <Button variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
        )}
        <Button type="submit" variant="primary" loading={create.isPending} disabled={!title.trim() || !body.trim()}>
          Start discussion
        </Button>
      </div>
    </form>
  );
}

export function NewThreadModal({
  slug,
  open,
  onClose,
  target,
}: {
  slug: string;
  open: boolean;
  onClose: () => void;
  target?: { type: string; id: string; title?: string } | null;
}) {
  const navigate = useNavigate();
  return (
    <Modal open={open} onClose={onClose} title="Start a discussion" size="lg">
      <NewThreadForm
        slug={slug}
        target={target}
        autoFocus
        onCancel={onClose}
        onDone={(t) => {
          onClose();
          navigate(`/p/${slug}/discussions/${t.number}`);
        }}
      />
    </Modal>
  );
}
