/** Shared pieces for the ideas and brainstorm pages (module I). */
import clsx from "clsx";
import { ChevronDown, ChevronUp, Gauge, ShieldAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router";
import { errorMessage } from "@/api/client";
import { useMembers, useMe } from "@/api/core";
import {
  EFFORT_LABELS,
  IDEA_STATUSES,
  IDEA_STATUS_LABELS,
  RISK_LABELS,
  useCreateIdea,
  useVoteIdea,
  type Effort,
  type Idea,
  type IdeaInput,
  type IdeaStatus,
  type NoteColor,
  type Risk,
} from "@/api/ideas";
import { Badge, Button, ErrorBox, Input, MentionTextarea, Modal, Select } from "@/components";

// ---------------------------------------------------------------- votes

/** Up/down vote control. `compact` = horizontal for list rows. */
export function VoteControl({ slug, idea, canVote, compact }: { slug: string; idea: Idea; canVote: boolean; compact?: boolean }) {
  const vote = useVoteIdea(slug);
  const set = (value: -1 | 1) => vote.mutate({ number: idea.number, value: idea.my_vote === value ? 0 : value });
  const btn = (value: -1 | 1) => {
    const active = idea.my_vote === value;
    const Icon = value === 1 ? ChevronUp : ChevronDown;
    return (
      <button
        type="button"
        disabled={!canVote}
        onClick={(e) => {
          e.preventDefault();
          e.stopPropagation();
          set(value);
        }}
        aria-pressed={active}
        aria-label={value === 1 ? (active ? "Remove my up vote" : "Vote up") : active ? "Remove my down vote" : "Vote down"}
        title={canVote ? (value === 1 ? "Vote up" : "Vote down") : "You need the commenter role or higher to vote"}
        className={clsx(
          "flex h-7 w-7 items-center justify-center rounded-md transition-colors disabled:cursor-default disabled:opacity-60",
          active ? (value === 1 ? "bg-accent-soft text-accent" : "bg-danger-soft text-danger") : "text-muted enabled:hover:bg-subtle enabled:hover:text-fg",
        )}
      >
        <Icon size={18} strokeWidth={2.4} />
      </button>
    );
  };
  return (
    <div className={clsx("flex shrink-0 items-center", compact ? "flex-row gap-0.5" : "flex-col")} title={`${idea.up} up, ${idea.down} down`}>
      {btn(1)}
      <span className={clsx("min-w-6 text-center text-sm font-semibold tabular-nums", idea.score > 0 ? "text-accent" : idea.score < 0 ? "text-danger" : "text-muted")}>
        {idea.score}
      </span>
      {btn(-1)}
    </div>
  );
}

// ---------------------------------------------------------------- badges

export function EffortBadge({ effort }: { effort: Effort | null }) {
  if (!effort) return null;
  return (
    <Badge tone="neutral" icon={<Gauge size={11} />} title="Effort">
      {EFFORT_LABELS[effort]} effort
    </Badge>
  );
}

export function RiskBadge({ risk }: { risk: Risk | null }) {
  if (!risk) return null;
  const tone = risk === "high" ? "danger" : risk === "medium" ? "warn" : "neutral";
  return (
    <Badge tone={tone} icon={<ShieldAlert size={11} />} title="Risk">
      {RISK_LABELS[risk]} risk
    </Badge>
  );
}

export function TagChips({ tags, onClick, active }: { tags: string[]; onClick?: (tag: string) => void; active?: string }) {
  if (!tags.length) return null;
  return (
    <span className="inline-flex flex-wrap gap-1">
      {tags.map((t) =>
        onClick ? (
          <button
            key={t}
            type="button"
            onClick={(e) => {
              e.preventDefault();
              e.stopPropagation();
              onClick(t);
            }}
            className={clsx("rounded px-1.5 py-0.5 text-xs", active === t ? "bg-accent text-accent-fg" : "bg-subtle text-muted hover:text-fg")}
          >
            #{t}
          </button>
        ) : (
          <span key={t} className="rounded bg-subtle px-1.5 py-0.5 text-xs text-muted">
            #{t}
          </span>
        ),
      )}
    </span>
  );
}

export function parseTags(text: string): string[] {
  const out: string[] = [];
  for (const raw of text.split(/[,\s]+/)) {
    const t = raw.trim().replace(/^#/, "").toLowerCase();
    if (t && !out.includes(t)) out.push(t);
  }
  return out;
}

export const statusOptions = IDEA_STATUSES.map((s) => ({ value: s, label: IDEA_STATUS_LABELS[s] }));
export const effortOptions = (["s", "m", "l"] as Effort[]).map((e) => ({ value: e, label: EFFORT_LABELS[e] }));
export const riskOptions = (["low", "medium", "high"] as Risk[]).map((r) => ({ value: r, label: RISK_LABELS[r] }));

export function useOwnerOptions(slug: string) {
  const { data: members } = useMembers(slug);
  return (members ?? []).map((m) => ({ value: m.user.id, label: m.user.name }));
}

// ---------------------------------------------------------------- new idea

/** Modal to propose an idea. `parent` (number) makes it a sub-idea. */
export function NewIdeaModal({ slug, open, onClose, onCreated, parent, initialTitle }: { slug: string; open: boolean; onClose: () => void; onCreated?: (idea: Idea) => void; parent?: { number: number; title: string }; initialTitle?: string }) {
  const create = useCreateIdea(slug);
  const { data: me } = useMe();
  const owners = useOwnerOptions(slug);
  const [title, setTitle] = useState(initialTitle ?? "");
  const [body, setBody] = useState("");
  const [motivation, setMotivation] = useState("");
  const [hypothesis, setHypothesis] = useState("");
  const [expected, setExpected] = useState("");
  const [effort, setEffort] = useState("");
  const [risk, setRisk] = useState("");
  const [tags, setTags] = useState("");
  const [owner, setOwner] = useState<string | null>(null);
  const [more, setMore] = useState(false);

  const reset = () => {
    setTitle("");
    setBody("");
    setMotivation("");
    setHypothesis("");
    setExpected("");
    setEffort("");
    setRisk("");
    setTags("");
    setOwner(null);
    setMore(false);
    create.reset();
  };
  const close = () => {
    reset();
    onClose();
  };
  const submit = () => {
    if (!title.trim()) return;
    const input: IdeaInput = {
      title: title.trim(),
      body,
      motivation,
      hypothesis,
      expected_outcome: expected,
      effort: (effort || null) as Effort | null,
      risk: (risk || null) as Risk | null,
      tags: parseTags(tags),
      owner_user_id: owner ?? me?.user?.id ?? null,
      parent: parent ? String(parent.number) : null,
    };
    create.mutate(input, {
      onSuccess: (idea) => {
        reset();
        onCreated?.(idea);
        onClose();
      },
    });
  };

  return (
    <Modal
      open={open}
      onClose={close}
      size="lg"
      title={parent ? `New sub-idea of #${parent.number}` : "New idea"}
      footer={
        <>
          <Button variant="ghost" onClick={close}>
            Cancel
          </Button>
          <Button variant="primary" loading={create.isPending} disabled={!title.trim()} onClick={submit}>
            Add idea
          </Button>
        </>
      }
    >
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) submit();
        }}
      >
        {parent && <p className="text-sm text-muted">Part of: #{parent.number} {parent.title}</p>}
        <Input label="Idea in one line" placeholder="e.g. Add terrain slope as an input" value={title} onChange={(e) => setTitle(e.target.value)} autoFocus maxLength={500} />
        <MentionTextarea projectSlug={slug} label="The idea" hint="Markdown. Link things with [[run:name]] or [[Doc title]]." rows={4} value={body} onChange={(e) => setBody(e.target.value)} />
        {more ? (
          <>
            <MentionTextarea projectSlug={slug} label="Motivation" hint="Why is this worth trying?" rows={3} value={motivation} onChange={(e) => setMotivation(e.target.value)} />
            <MentionTextarea projectSlug={slug} label="Hypothesis" hint="What do you expect to be true?" rows={2} value={hypothesis} onChange={(e) => setHypothesis(e.target.value)} />
            <MentionTextarea projectSlug={slug} label="Expected outcome" hint="What would success look like?" rows={2} value={expected} onChange={(e) => setExpected(e.target.value)} />
            <div className="grid gap-3 sm:grid-cols-3">
              <Select label="Effort" options={effortOptions} placeholder="Not set" value={effort} onChange={(e) => setEffort(e.target.value)} />
              <Select label="Risk" options={riskOptions} placeholder="Not set" value={risk} onChange={(e) => setRisk(e.target.value)} />
              <Select label="Owner" options={owners} placeholder="Nobody" value={owner ?? me?.user?.id ?? ""} onChange={(e) => setOwner(e.target.value)} />
            </div>
          </>
        ) : (
          <button type="button" className="text-sm font-medium text-accent hover:underline" onClick={() => setMore(true)}>
            Add motivation, hypothesis, effort and risk
          </button>
        )}
        <Input label="Tags" hint="Separate with commas or spaces." placeholder="data, model" value={tags} onChange={(e) => setTags(e.target.value)} />
        {create.error && <ErrorBox error={errorMessage(create.error)} />}
        <button type="submit" hidden />
      </form>
    </Modal>
  );
}

// ---------------------------------------------------------------- sticky note colors

/** Sticky note colors: soft paper in light mode, deep tints in dark mode. */
export const NOTE_STYLES: Record<NoteColor, { card: string; dot: string; label: string }> = {
  yellow: { card: "bg-amber-100 border-amber-300 text-amber-950 dark:bg-amber-950/70 dark:border-amber-800 dark:text-amber-50", dot: "bg-yellow-300 dark:bg-yellow-400", label: "Yellow" },
  blue: { card: "bg-sky-100 border-sky-300 text-sky-950 dark:bg-sky-950/70 dark:border-sky-800 dark:text-sky-50", dot: "bg-sky-300 dark:bg-sky-600", label: "Blue" },
  green: { card: "bg-emerald-100 border-emerald-300 text-emerald-950 dark:bg-emerald-950/70 dark:border-emerald-800 dark:text-emerald-50", dot: "bg-emerald-300 dark:bg-emerald-600", label: "Green" },
  pink: { card: "bg-pink-100 border-pink-300 text-pink-950 dark:bg-pink-950/70 dark:border-pink-800 dark:text-pink-50", dot: "bg-pink-300 dark:bg-pink-600", label: "Pink" },
  purple: { card: "bg-violet-100 border-violet-300 text-violet-950 dark:bg-violet-950/70 dark:border-violet-800 dark:text-violet-50", dot: "bg-violet-300 dark:bg-violet-600", label: "Purple" },
  orange: { card: "bg-orange-100 border-orange-300 text-orange-950 dark:bg-orange-950/70 dark:border-orange-800 dark:text-orange-50", dot: "bg-orange-300 dark:bg-orange-600", label: "Orange" },
  gray: { card: "bg-stone-100 border-stone-300 text-stone-900 dark:bg-stone-800 dark:border-stone-600 dark:text-stone-100", dot: "bg-stone-300 dark:bg-stone-500", label: "Gray" },
};

/** Small segmented links between the Ideas and Brainstorm pages. */
export function ThinkTabs({ slug, active }: { slug: string; active: "ideas" | "boards" }) {
  const item = (id: "ideas" | "boards", label: string) => (
    <Link
      to={`/p/${slug}/${id}`}
      aria-current={active === id ? "page" : undefined}
      className={clsx("rounded px-3 py-1 text-sm", active === id ? "bg-surface font-medium text-fg shadow-xs" : "text-muted hover:text-fg")}
    >
      {label}
    </Link>
  );
  return (
    <div className="mb-4 inline-flex rounded-md border border-line bg-subtle p-0.5">
      {item("ideas", "Ideas")}
      {item("boards", "Brainstorm boards")}
    </div>
  );
}

export function isIdeaStatus(s: string): s is IdeaStatus {
  return (IDEA_STATUSES as readonly string[]).includes(s);
}

/** True while <html> has the "dark" class (the app theme). */
export function useIsDark(): boolean {
  const get = () => typeof document !== "undefined" && document.documentElement.classList.contains("dark");
  const [dark, setDark] = useState(get);
  useEffect(() => {
    const obs = new MutationObserver(() => setDark(get()));
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
    return () => obs.disconnect();
  }, []);
  return dark;
}
