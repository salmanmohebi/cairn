/**
 * Story dialogs (module M): create/edit a chapter, pick a chapter for items, accept suggestions.
 * Used by the Story page, the Steps page (bulk assign) and the ChapterChip slot.
 */
import clsx from "clsx";
import { Plus, WandSparkles } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { STAGES, type Stage } from "@/api/core";
import {
  CHAPTER_STATUSES,
  countsLine,
  useAcceptSuggestions,
  useAssignToChapter,
  useChapterSuggestions,
  useChapters,
  useCreateChapter,
  useUpdateChapter,
  type AssignResult,
  type Chapter,
  type ChapterStatus,
} from "@/api/story";
import { Button, EmptyState, ErrorBox, Input, Modal, PageSpinner, Select, StageBadge, Textarea } from "@/components";
import { dateRange, stageLabel } from "./StoryPath";

// ---------------------------------------------------------------- create / edit

type FormState = { title: string; stage: string; status: ChapterStatus; start_date: string; end_date: string; summary: string };

/** Create a chapter (no `chapter`) or edit one. `items` are put in a new chapter. */
export function ChapterFormModal({
  projectSlug,
  open,
  onClose,
  chapter,
  defaultStage,
  items,
  onSaved,
}: {
  projectSlug: string;
  open: boolean;
  onClose: () => void;
  chapter?: Chapter | null;
  defaultStage?: string | null;
  items?: string[];
  onSaved?: (c: Chapter) => void;
}) {
  const create = useCreateChapter(projectSlug);
  const update = useUpdateChapter(projectSlug);
  const m = chapter ? update : create;
  const initial = (): FormState => ({
    title: chapter?.title ?? "",
    stage: chapter?.stage ?? (defaultStage && defaultStage !== "other" ? defaultStage : ""),
    status: chapter?.status ?? "active",
    start_date: chapter?.start_date ?? "",
    end_date: chapter?.end_date ?? "",
    summary: chapter?.summary ?? "",
  });
  const [f, setF] = useState<FormState>(initial);
  const [touched, setTouched] = useState(false);
  useEffect(() => {
    if (open) {
      setF(initial());
      setTouched(false);
      create.reset();
      update.reset();
    }
  }, [open, chapter?.id]);
  const set = (k: keyof FormState, v: string) => setF((x) => ({ ...x, [k]: v }));
  const titleError = touched && !f.title.trim() ? "Please give a title." : undefined;
  const dateError = f.start_date && f.end_date && f.end_date < f.start_date ? "The end date must be on or after the start date." : undefined;

  const save = () => {
    setTouched(true);
    if (!f.title.trim() || dateError) return;
    const body = {
      title: f.title.trim(),
      stage: (f.stage || null) as Stage | null,
      status: f.status,
      start_date: f.start_date || null,
      end_date: f.end_date || null,
      summary: f.summary,
    };
    const done = (c: Chapter) => {
      onSaved?.(c);
      onClose();
    };
    if (chapter) update.mutate({ key: chapter.number, ...body }, { onSuccess: done });
    else create.mutate({ ...body, items: items ?? [] }, { onSuccess: done });
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={chapter ? `Edit chapter ${chapter.number}` : items?.length ? `New chapter with ${items.length} ${items.length === 1 ? "item" : "items"}` : "New chapter"}
      size="lg"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" loading={m.isPending} onClick={save}>
            {chapter ? "Save" : "Create chapter"}
          </Button>
        </>
      }
    >
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          save();
        }}
      >
        <Input label="Title" value={f.title} onChange={(e) => set("title", e.target.value)} error={titleError} placeholder="For example: Global evaluation" maxLength={300} />
        <div className="grid gap-4 sm:grid-cols-2">
          <Select
            label="Stage"
            value={f.stage}
            onChange={(e) => set("stage", e.target.value)}
            placeholder="Find it from the items"
            options={STAGES.map((s) => ({ value: s, label: stageLabel(s) }))}
          />
          <Select label="Status" value={f.status} onChange={(e) => set("status", e.target.value)} options={CHAPTER_STATUSES.map((s) => ({ value: s, label: stageLabel(s) }))} />
          <Input label="Start" type="date" value={f.start_date} onChange={(e) => set("start_date", e.target.value)} hint="Optional. Else the date of the first item." />
          <Input label="End" type="date" value={f.end_date} onChange={(e) => set("end_date", e.target.value)} error={dateError} hint={!dateError ? "Optional. Else the date of the last item." : undefined} />
        </div>
        <Textarea
          label="Summary"
          rows={6}
          value={f.summary}
          onChange={(e) => set("summary", e.target.value)}
          hint="Markdown. The first sentence is shown on the story path, so make it a clear one-line abstract."
          placeholder="What happened in this chapter, and what did we learn?"
          className="font-mono text-[13px]"
          onKeyDown={(e) => {
            if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) save();
          }}
        />
        <ErrorBox error={m.error} />
        <button type="submit" hidden />
      </form>
    </Modal>
  );
}

// ---------------------------------------------------------------- pick a chapter for items

const NEW = "__new__";
const NONE = "__none__";

/** Options grouped by stage: "Eval · 3 Global evaluation". */
export function chapterOptions(chapters: Chapter[]) {
  return chapters.map((c) => ({ value: String(c.number), label: `${c.stage ? `${stageLabel(c.stage)} · ` : ""}${c.number}. ${c.title}${c.status === "done" ? " (done)" : ""}` }));
}

/**
 * Put `refs` in a chapter (or a new one). `currentChapter` (number) is preselected;
 * `allowNone` adds "No chapter" (take them out).
 */
export function ChapterPickerModal({
  projectSlug,
  open,
  onClose,
  refs,
  currentChapter,
  allowNone,
  defaultStage,
  onDone,
}: {
  projectSlug: string;
  open: boolean;
  onClose: () => void;
  refs: string[];
  currentChapter?: number | null;
  allowNone?: boolean;
  defaultStage?: string | null;
  onDone?: (r: AssignResult | null) => void;
}) {
  const chapters = useChapters(projectSlug, open);
  const assign = useAssignToChapter(projectSlug);
  const [value, setValue] = useState("");
  const [creating, setCreating] = useState(false);
  useEffect(() => {
    if (open) {
      setValue(currentChapter ? String(currentChapter) : "");
      assign.reset();
    }
  }, [open, currentChapter]);
  const list = chapters.data ?? [];
  const options = useMemo(
    () => [...chapterOptions(list), { value: NEW, label: "New chapter…" }, ...(allowNone ? [{ value: NONE, label: "No chapter (take out)" }] : [])],
    [list, allowNone],
  );
  const n = refs.length;
  const what = `${n} ${n === 1 ? "item" : "items"}`;

  const apply = () => {
    if (value === NEW) {
      setCreating(true);
      return;
    }
    if (!value) return;
    assign.mutate(
      { refs, chapter: value === NONE ? null : value },
      {
        onSuccess: (r) => {
          onDone?.(r);
          onClose();
        },
      },
    );
  };

  if (creating)
    return (
      <ChapterFormModal
        projectSlug={projectSlug}
        open={open}
        items={refs}
        defaultStage={defaultStage}
        onClose={() => {
          setCreating(false);
          onClose();
        }}
        onSaved={() => onDone?.(null)}
      />
    );

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={allowNone && currentChapter ? "Change the chapter" : `Add ${what} to a chapter`}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" loading={assign.isPending} disabled={!value || (value === String(currentChapter ?? "") && value !== NEW)} onClick={apply}>
            {value === NEW ? "Next" : value === NONE ? "Take out" : "Save"}
          </Button>
        </>
      }
    >
      {chapters.isLoading ? (
        <PageSpinner />
      ) : (
        <div className="space-y-3">
          <Select label="Chapter" value={value} onChange={(e) => setValue(e.target.value)} placeholder="Choose a chapter" options={options} autoFocus />
          <p className="text-xs text-muted">An item is in one chapter at a time. If it is in another chapter now, it moves.</p>
          {list.length === 0 && <p className="text-sm text-muted">There are no chapters yet. Choose “New chapter…” to start one.</p>}
          <ErrorBox error={chapters.error ?? assign.error} />
        </div>
      )}
    </Modal>
  );
}

// ---------------------------------------------------------------- suggestions

export function SuggestChaptersModal({ projectSlug, open, onClose, stage }: { projectSlug: string; open: boolean; onClose: () => void; stage?: string | null }) {
  const q = useChapterSuggestions(projectSlug, open);
  const accept = useAcceptSuggestions(projectSlug);
  const all = q.data ?? [];
  const list = stage ? all.filter((s) => s.stage === stage) : all;
  const [picked, setPicked] = useState<Set<string>>(new Set());
  useEffect(() => {
    if (open && q.data) setPicked(new Set(list.map((s) => s.key)));
    if (open) accept.reset();
  }, [open, q.data, stage]);
  const toggle = (key: string) =>
    setPicked((p) => {
      const next = new Set(p);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });

  return (
    <Modal
      open={open}
      onClose={onClose}
      size="lg"
      title={stage ? `Suggested chapters for ${stage}` : "Suggested chapters"}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="primary"
            icon={<Plus size={14} />}
            disabled={picked.size === 0}
            loading={accept.isPending}
            onClick={() => accept.mutate([...picked], { onSuccess: onClose })}
          >
            Create {picked.size || ""} {picked.size === 1 ? "chapter" : "chapters"}
          </Button>
        </>
      }
    >
      <p className="mb-3 text-sm text-muted">
        Items that are not in a chapter, grouped by stage. A new group starts after a pause of more than 10 days. You can rename and edit the chapters later.
      </p>
      {q.isLoading ? (
        <PageSpinner />
      ) : list.length === 0 ? (
        <EmptyState icon={<WandSparkles />} title="Nothing to suggest">
          Every item is in a chapter already, or the groups are too small (a single item).
        </EmptyState>
      ) : (
        <ul className="space-y-2">
          {list.map((s) => {
            const on = picked.has(s.key);
            return (
              <li key={s.key}>
                <label className={clsx("flex cursor-pointer gap-3 rounded-lg border p-3 transition-colors", on ? "border-accent/50 bg-accent-soft/40" : "border-line hover:bg-subtle")}>
                  <input type="checkbox" className="mt-1 h-4 w-4 accent-[var(--c-accent)]" checked={on} onChange={() => toggle(s.key)} />
                  <span className="min-w-0 flex-1">
                    <span className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-medium text-fg">{s.title}</span>
                      <StageBadge stage={s.stage} />
                      <span className="text-xs text-muted">{s.status === "done" ? "done" : "active"}</span>
                    </span>
                    <span className="mt-0.5 block text-xs text-muted">
                      {dateRange(s.start_date, s.end_date)} · {countsLine(s.counts)}
                    </span>
                    {s.key_items.length > 0 && (
                      <span className="mt-1.5 flex flex-wrap gap-1">
                        {s.key_items.slice(0, 3).map((k) => (
                          <span key={k.ref} className="max-w-full truncate rounded border border-line bg-surface px-1.5 py-0.5 text-[11px] text-muted">
                            {k.title}
                          </span>
                        ))}
                      </span>
                    )}
                  </span>
                </label>
              </li>
            );
          })}
        </ul>
      )}
      <ErrorBox error={q.error ?? accept.error} className="mt-3" />
    </Modal>
  );
}
