/** Shared pieces of the discussion pages (module J). */
import { FormattingHelp } from "@/pages/docs/FormattingHelp";
import { typeLabel } from "@/components/EntityLink";
import clsx from "clsx";
import { CircleQuestionMark, FlaskConical, Megaphone, MessageSquare, Search, Vote, type LucideIcon } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router";
import { errorMessage } from "@/api/client";
import { useMe, useProject } from "@/api/core";
import { CATEGORY_LABELS, THREAD_CATEGORIES, useCreateThread, type Thread, type ThreadCategory } from "@/api/talk";
import { Avatar } from "@/components/ActorBadge";
import { Button } from "@/components/Button";
import { EntityLink } from "@/components/EntityLink";
import { ErrorBox } from "@/components/ErrorBox";
import { Input } from "@/components/Input";
import { MentionTextarea } from "@/components/MentionTextarea";
import { Modal } from "@/components/Modal";
import { Select } from "@/components/Select";
import { StatusBadge } from "@/components/StatusBadge";

export const CATEGORY_META: Record<ThreadCategory, { icon: LucideIcon; tone: string; hint: string }> = {
  question: { icon: CircleQuestionMark, tone: "text-violet bg-violet-soft", hint: "Ask the team something" },
  proposal: { icon: Vote, tone: "text-info bg-info-soft", hint: "Suggest a plan and get feedback" },
  result: { icon: FlaskConical, tone: "text-ok bg-ok-soft", hint: "Talk about a result" },
  announcement: { icon: Megaphone, tone: "text-warn bg-warn-soft", hint: "Tell everyone" },
  general: { icon: MessageSquare, tone: "text-muted bg-subtle", hint: "Anything else" },
  review: { icon: Search, tone: "text-accent bg-accent-soft", hint: "Ask for a review" },
};

/** The kinds people can choose for a new discussion. "Result" and "Review" are offered only to
 * keep an old thread's kind (the backend still accepts them). */
const CHOOSABLE: ThreadCategory[] = ["question", "proposal", "announcement", "general"];
export function threadCategoryOptions(current?: ThreadCategory) {
  return THREAD_CATEGORIES.filter((c) => CHOOSABLE.includes(c) || c === current).map((c) => ({ value: c, label: CATEGORY_LABELS[c] }));
}

export function CategoryIcon({ category, size = 32 }: { category: ThreadCategory; size?: number }) {
  const meta = CATEGORY_META[category] ?? CATEGORY_META.general;
  return (
    <span className={clsx("inline-flex shrink-0 items-center justify-center rounded-full", meta.tone)} style={{ width: size, height: size }} aria-hidden>
      <meta.icon size={size * 0.5} />
    </span>
  );
}

/** The status of a discussion, in the same calm style as every other status (dot + word). */
export function ThreadStatusBadge({ status }: { status: Thread["status"] }) {
  return <StatusBadge status={status} />;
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
          options={threadCategoryOptions()}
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
