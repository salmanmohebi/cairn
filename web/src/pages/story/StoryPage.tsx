/**
 * Story (module M, SPEC-V2 M): an abstract overview of the project with zoom levels.
 *
 *   level 1  the path of stages              /p/:slug/story
 *   level 2  the chapters of one stage       /p/:slug/story?stage=eval
 *   level 3  the items of one chapter/group  /p/:slug/story?stage=eval&chapter=3
 *                                            /p/:slug/story?stage=eval&group=unsorted:eval:2026-10
 *   level 4  the entity page (items link to it)
 *
 * Keyboard: arrow keys move along the path, Enter zooms in, Escape zooms out one level.
 * Editors can create and edit chapters, accept suggested chapters, and move items into a
 * chapter (select them, or drag them onto a chapter card).
 */
import clsx from "clsx";
import { format } from "date-fns";
import {
  ArrowDown,
  ArrowUp,
  ChevronDown,
  ChevronRight,
  Ellipsis,
  Footprints,
  FolderInput,
  GripVertical,
  Pencil,
  Plus,
  Route,
  Trash2,
  WandSparkles,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent, type ReactNode } from "react";
import { Link, useLocation, useSearchParams } from "react-router";
import { ENTITY_LABELS, useCanWrite, useProjectSlug, type EntityType } from "@/api/core";
import {
  STAGE_STATUS_LABEL,
  countsLine,
  useAssignToChapter,
  useChapters,
  useDeleteChapter,
  useStory,
  useStoryGroup,
  useStoryStage,
  useUpdateChapter,
  type Chapter,
  type StoryGroup,
  type StoryItem,
  type StoryStage,
} from "@/api/story";
import { ActorBadge, Badge, Button, EmptyState, ErrorBox, Markdown, Menu, Modal, PageHeader, PageSpinner, Spinner, StatusBadge, type BadgeTone, type Crumb } from "@/components";
import { openLogStep } from "@/layout/logStep";
import { ChapterFormModal, ChapterPickerModal, SuggestChaptersModal } from "./ChapterForms";
import { MiniPath, StoryPath, dateRange, monthRange, stageLabel } from "./StoryPath";

const DRAG_TYPE = "application/x-cairn-refs";

const CHAPTER_TONE: Record<string, BadgeTone> = { planned: "neutral", active: "accent", done: "ok" };
const STAGE_TONE: Record<string, BadgeTone> = { not_started: "neutral", active: "accent", done: "ok" };

function isTyping(): boolean {
  const el = document.activeElement as HTMLElement | null;
  if (!el) return false;
  return el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName);
}

export default function StoryPage() {
  const slug = useProjectSlug();
  const base = `/p/${slug}`;
  const canWrite = useCanWrite(slug);
  const [params, setParams] = useSearchParams();
  const stageParam = params.get("stage");
  const chapterParam = params.get("chapter");
  const groupParam = params.get("group");
  const openKey = chapterParam ?? groupParam;

  const story = useStory(slug);
  const chapters = useChapters(slug);
  // a link like ?chapter=3 (entity URL) has no stage: find it from the chapter
  const openGroup = useStoryGroup(slug, !stageParam && openKey ? openKey : null);
  const stage = stageParam ?? openGroup.data?.group.stage ?? null;

  const [creating, setCreating] = useState(false);
  const [suggesting, setSuggesting] = useState(false);

  const zoom = useCallback(
    (next: { stage?: string | null; open?: string | null }) => {
      const p = new URLSearchParams();
      const st = next.stage === undefined ? stage : next.stage;
      if (st) p.set("stage", st);
      const open = next.open === undefined ? openKey : next.open;
      if (st && open) p.set(open.startsWith("unsorted:") ? "group" : "chapter", open);
      setParams(p);
    },
    [stage, openKey, setParams],
  );

  // Escape zooms out one level
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || isTyping() || document.querySelector("[role=dialog]")) return;
      if (openKey) zoom({ open: null });
      else if (stage) zoom({ stage: null, open: null });
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [openKey, stage, zoom]);

  const openTitle = useMemo(() => {
    if (!openKey) return null;
    if (openGroup.data) return openGroup.data.group.title;
    const c = chapters.data?.find((x) => String(x.number) === openKey);
    return c?.title ?? null;
  }, [openKey, openGroup.data, chapters.data]);

  const crumbs: Crumb[] | undefined = stage
    ? [
        { label: "Story", to: `${base}/story` },
        openKey ? { label: stageLabel(stage), to: `${base}/story?stage=${stage}` } : { label: stageLabel(stage) },
        ...(openKey && openTitle ? [{ label: openTitle }] : []),
      ]
    : undefined;

  const data = story.data;
  const empty = data && data.counts.total === 0 && data.chapters === 0;

  return (
    <div>
      <PageHeader
        breadcrumbs={crumbs}
        title="Story"
        description="The path of the project, from data to release. Zoom in on a stage to see its chapters, and on a chapter to see every step."
        actions={
          canWrite &&
          !empty && (
            <>
              <Button icon={<WandSparkles size={15} />} onClick={() => setSuggesting(true)}>
                Suggest chapters
              </Button>
              <Button variant="primary" icon={<Plus size={15} />} onClick={() => setCreating(true)}>
                New chapter
              </Button>
            </>
          )
        }
      />
      <ErrorBox error={story.error} className="mb-4" />
      {story.isLoading && <PageSpinner />}
      {data && (
        <>
          <section className={clsx("mb-6 rounded-xl border border-line bg-surface px-3 pt-4 pb-2 shadow-xs sm:px-4 md:pt-9", stage && "hidden md:block")}>
            <StoryPath story={data} selected={stage} onSelect={(s) => zoom({ stage: s === stage ? null : s, open: null })} />
          </section>
          {stage && (
            <section className="mb-5 rounded-xl border border-line bg-surface px-3 py-2 shadow-xs md:hidden">
              <MiniPath story={data} selected={stage} onSelect={(s) => zoom({ stage: s, open: null })} />
            </section>
          )}
          {empty ? (
            <EmptyState
              icon={<Route />}
              title="No story yet"
              action={
                canWrite && (
                  <Button variant="primary" icon={<Plus size={15} />} onClick={() => openLogStep()}>
                    Log a step
                  </Button>
                )
              }
            >
              The story fills itself: steps, results, decisions and issues are grouped by stage and month. Later you can name the parts as chapters.
            </EmptyState>
          ) : stage ? (
            <StageSection
              key={stage}
              projectSlug={slug}
              stage={stage}
              openKey={openKey}
              canWrite={canWrite}
              chapters={chapters.data ?? []}
              onOpen={(key) => zoom({ open: key })}
            />
          ) : (
            <AllChapters
              chapters={chapters.data}
              loading={chapters.isLoading}
              unsorted={data.unsorted}
              canWrite={canWrite}
              here={data.stages.find((s) => s.here) ?? null}
              onOpen={(c) => zoom({ stage: c.stage ?? null, open: String(c.number) })}
              onStage={(s) => zoom({ stage: s, open: null })}
              onSuggest={() => setSuggesting(true)}
            />
          )}
          {!stage && openKey && openGroup.isError && <ErrorBox error={openGroup.error} className="mt-4" />}
        </>
      )}
      <ChapterFormModal projectSlug={slug} open={creating} onClose={() => setCreating(false)} defaultStage={stage} />
      <SuggestChaptersModal projectSlug={slug} open={suggesting} onClose={() => setSuggesting(false)} stage={stage} />
    </div>
  );
}

// ---------------------------------------------------------------- level 1: list of all chapters

function AllChapters({
  chapters,
  loading,
  unsorted,
  canWrite,
  here,
  onOpen,
  onStage,
  onSuggest,
}: {
  chapters: Chapter[] | undefined;
  loading: boolean;
  unsorted: number;
  canWrite: boolean;
  here: StoryStage | null;
  onOpen: (c: Chapter) => void;
  onStage: (stage: string) => void;
  onSuggest: () => void;
}) {
  if (loading) return <PageSpinner />;
  const list = chapters ?? [];
  return (
    <div className="space-y-4">
      {list.length === 0 ? (
        <div className="rounded-lg border border-dashed border-line px-5 py-6">
          <h2 className="text-sm font-semibold text-fg">No chapters yet, and that is fine</h2>
          <p className="mt-1 max-w-2xl text-sm text-muted">
            The story already works: items are grouped by stage and month. Click a stage above to zoom in. When you are ready, name the parts of the work as chapters with a short summary.
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            {here && (
              <Button size="sm" onClick={() => onStage(here.stage)}>
                Open {here.stage}
              </Button>
            )}
            {canWrite && unsorted > 0 && (
              <Button size="sm" variant="primary" icon={<WandSparkles size={13} />} onClick={onSuggest}>
                Suggest chapters
              </Button>
            )}
          </div>
        </div>
      ) : (
        <section aria-labelledby="all-chapters">
          <h2 id="all-chapters" className="mb-2 text-sm font-semibold text-fg">
            Chapters
          </h2>
          <ol className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
            {list.map((c) => (
              <li key={c.id}>
                <button type="button" onClick={() => onOpen(c)} className="flex w-full flex-col gap-1 px-4 py-3 text-left hover:bg-subtle sm:flex-row sm:items-center sm:gap-3">
                  <span className="flex min-w-0 flex-1 items-baseline gap-2">
                    <span className="shrink-0 text-xs text-muted tabular-nums">{c.number}.</span>
                    <span className="min-w-0">
                      <span className="block truncate text-sm font-medium text-fg">{c.title}</span>
                      {c.summary && <span className="line-clamp-1 text-xs text-muted">{firstLine(c.summary)}</span>}
                    </span>
                  </span>
                  <span className="flex shrink-0 flex-wrap items-center gap-2 pl-5 text-xs text-muted sm:pl-0">
                    {c.stage && <Badge>{c.stage}</Badge>}
                    <Badge tone={CHAPTER_TONE[c.status]}>{c.status}</Badge>
                    <span>
                      {c.item_count} {c.item_count === 1 ? "item" : "items"}
                    </span>
                    {(c.start_date || c.end_date) && <span className="tabular-nums">{monthRange(c.start_date, c.end_date)}</span>}
                  </span>
                </button>
              </li>
            ))}
          </ol>
          {unsorted > 0 && (
            <p className="mt-2 text-xs text-muted">
              {unsorted} {unsorted === 1 ? "item is" : "items are"} not in a chapter yet. They show per stage and month.
              {canWrite && (
                <>
                  {" "}
                  <button type="button" className="text-accent hover:underline" onClick={onSuggest}>
                    Suggest chapters
                  </button>
                </>
              )}
            </p>
          )}
        </section>
      )}
    </div>
  );
}

/** "[[run:x|baseline]]" -> "baseline", "[[issue:3]]" -> "#3", "[[run:x]]" -> "x". */
function wikilinkLabel(_m: string, target: string, label?: string): string {
  if (label) return label.trim();
  const num = /^(issue|task|idea|thread|decision|chapter):(\d+)$/.exec(target.trim());
  if (num) return `#${num[2]}`;
  return target.includes(":") ? target.slice(target.indexOf(":") + 1) : target.split("/").pop() ?? target;
}

function firstLine(md: string): string {
  const line = md.split("\n").find((l) => l.trim()) ?? "";
  return line
    .replace(/\[\[([^\]|]+?)(?:\|([^\]]+))?\]\]/g, wikilinkLabel)
    .replace(/[#*_`>[\]]/g, "")
    .trim();
}

// ---------------------------------------------------------------- level 2: a stage

function StageSection({
  projectSlug,
  stage,
  openKey,
  canWrite,
  chapters,
  onOpen,
}: {
  projectSlug: string;
  stage: string;
  openKey: string | null;
  canWrite: boolean;
  chapters: Chapter[];
  onOpen: (key: string | null) => void;
}) {
  const q = useStoryStage(projectSlug, stage);
  const [editing, setEditing] = useState<Chapter | null>(null);
  const [deleting, setDeleting] = useState<Chapter | null>(null);
  const update = useUpdateChapter(projectSlug);
  const assign = useAssignToChapter(projectSlug);
  const byId = useMemo(() => new Map(chapters.map((c) => [c.id, c])), [chapters]);
  if (q.isLoading) return <PageSpinner />;
  if (q.error) return <ErrorBox error={q.error} />;
  const view = q.data;
  if (!view) return null;
  const s = view.stage;
  const cards = view.chapters;

  const move = (i: number, dir: -1 | 1) => {
    const a = cards[i];
    const b = cards[i + dir];
    if (!a || !b) return;
    const beyond = cards[i + dir * 2];
    const bp = b.position ?? 0;
    const pos = beyond ? (bp + (beyond.position ?? 0)) / 2 : bp + dir;
    update.mutate({ key: a.number ?? a.key, position: pos === bp ? bp + dir * 0.5 : pos });
  };

  return (
    <section aria-labelledby="stage-title" className="space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h2 id="stage-title" className="text-lg font-semibold text-fg">
              {stageLabel(s.stage)}
            </h2>
            <Badge tone={STAGE_TONE[s.status]}>{STAGE_STATUS_LABEL[s.status]}</Badge>
            {s.here && <Badge tone="accent">you are here</Badge>}
          </div>
          <p className="mt-1 max-w-2xl text-sm text-muted">{s.abstract}</p>
          <p className="mt-1 text-xs text-muted">
            {[dateRange(s.start_date, s.end_date), s.counts.total && !s.abstract_auto ? countsLine(s.counts, 6) : ""].filter(Boolean).join(" · ")}
          </p>
        </div>
      </div>

      {cards.length === 0 && view.unsorted.length === 0 && (
        <EmptyState icon={<Footprints />} title={`Nothing in ${s.stage} yet`}>
          Steps, results, decisions and issues of this stage show here as soon as someone logs them.
        </EmptyState>
      )}

      {cards.length > 0 && (
        <ol className="space-y-3" aria-label="Chapters">
          {cards.map((g, i) => {
            const chapter = g.id ? byId.get(g.id) : undefined;
            return (
              <li key={g.key}>
                <GroupCard
                  projectSlug={projectSlug}
                  group={g}
                  open={openKey === g.key}
                  onToggle={() => onOpen(openKey === g.key ? null : g.key)}
                  canWrite={canWrite}
                  onDropRefs={(refs) => assign.mutate({ refs, chapter: g.key })}
                  dropping={assign.isPending && assign.variables?.chapter === g.key}
                  menu={
                    canWrite &&
                    chapter && (
                      <Menu
                        label={`Actions for chapter ${g.number}`}
                        trigger={
                          <span className="flex h-7 w-7 items-center justify-center rounded text-muted hover:bg-subtle hover:text-fg">
                            <Ellipsis size={16} />
                          </span>
                        }
                        items={[
                          { label: "Edit", icon: <Pencil size={14} />, onClick: () => setEditing(chapter) },
                          ...(i > 0 ? [{ label: "Move up", icon: <ArrowUp size={14} />, onClick: () => move(i, -1) }] : []),
                          ...(i < cards.length - 1 ? [{ label: "Move down", icon: <ArrowDown size={14} />, onClick: () => move(i, 1) }] : []),
                          { divider: true as const },
                          { label: "Delete", icon: <Trash2 size={14} />, danger: true, onClick: () => setDeleting(chapter) },
                        ]}
                      />
                    )
                  }
                />
              </li>
            );
          })}
        </ol>
      )}
      <ErrorBox error={assign.error ?? update.error} />

      {view.unsorted.length > 0 && (
        <section aria-labelledby="unsorted-title">
          <h3 id="unsorted-title" className="mb-1 text-sm font-semibold text-fg">
            Not in a chapter yet
          </h3>
          <p className="mb-3 text-xs text-muted">
            Grouped by month. {canWrite ? "Select items to put them in a chapter, or drag them onto a chapter card." : "Editors can put them in chapters."}
          </p>
          <ol className="space-y-2" aria-label="Groups without a chapter">
            {view.unsorted.map((g) => (
              <li key={g.key}>
                <GroupCard projectSlug={projectSlug} group={g} open={openKey === g.key} onToggle={() => onOpen(openKey === g.key ? null : g.key)} canWrite={canWrite} />
              </li>
            ))}
          </ol>
        </section>
      )}

      <ChapterFormModal projectSlug={projectSlug} open={!!editing} chapter={editing} onClose={() => setEditing(null)} />
      <DeleteChapterModal projectSlug={projectSlug} chapter={deleting} onClose={() => setDeleting(null)} onDeleted={() => openKey && deleting && openKey === String(deleting.number) && onOpen(null)} />
    </section>
  );
}

function DeleteChapterModal({ projectSlug, chapter, onClose, onDeleted }: { projectSlug: string; chapter: Chapter | null; onClose: () => void; onDeleted: () => void }) {
  const del = useDeleteChapter(projectSlug);
  return (
    <Modal
      open={!!chapter}
      onClose={onClose}
      size="sm"
      title="Delete this chapter?"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="danger"
            loading={del.isPending}
            onClick={() =>
              chapter &&
              del.mutate(chapter.number, {
                onSuccess: () => {
                  onDeleted();
                  onClose();
                },
              })
            }
          >
            Delete
          </Button>
        </>
      }
    >
      <p className="text-sm text-fg">
        “{chapter?.title}” will be deleted. Its {chapter?.item_count ?? 0} {chapter?.item_count === 1 ? "item stays" : "items stay"} in the project and go back to “not in a chapter”.
      </p>
      <ErrorBox error={del.error} className="mt-3" />
    </Modal>
  );
}

// ---------------------------------------------------------------- a chapter card or an automatic group

function GroupCard({
  projectSlug,
  group: g,
  open,
  onToggle,
  canWrite,
  menu,
  onDropRefs,
  dropping,
}: {
  projectSlug: string;
  group: StoryGroup;
  open: boolean;
  onToggle: () => void;
  canWrite: boolean;
  menu?: ReactNode;
  onDropRefs?: (refs: string[]) => void;
  dropping?: boolean;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [over, setOver] = useState(false);
  const panelId = `group-${g.key.replace(/[^a-z0-9]/gi, "-")}`;
  const isChapter = g.kind === "chapter";

  // scroll an opened card into view (e.g. after following a link to ?chapter=3)
  useEffect(() => {
    if (open) ref.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [open]);

  const dropProps =
    canWrite && onDropRefs
      ? {
          onDragOver: (e: DragEvent) => {
            if (!e.dataTransfer.types.includes(DRAG_TYPE)) return;
            e.preventDefault();
            e.dataTransfer.dropEffect = "move";
            setOver(true);
          },
          onDragLeave: () => setOver(false),
          onDrop: (e: DragEvent) => {
            setOver(false);
            const raw = e.dataTransfer.getData(DRAG_TYPE);
            if (!raw) return;
            e.preventDefault();
            try {
              const refs = JSON.parse(raw) as string[];
              if (refs.length) onDropRefs(refs);
            } catch {
              /* not ours */
            }
          },
        }
      : {};

  return (
    <div
      ref={ref}
      {...dropProps}
      className={clsx(
        "scroll-mt-20 rounded-lg border bg-surface transition-colors",
        isChapter ? "border-line shadow-xs" : "border-dashed border-line bg-transparent",
        open && isChapter && "border-line-strong shadow-sm",
        over && "border-accent bg-accent-soft/40 ring-2 ring-accent/30",
      )}
    >
      <div className="flex items-start gap-2 p-3 sm:p-4">
        <button type="button" onClick={onToggle} aria-expanded={open} aria-controls={panelId} className="group flex min-w-0 flex-1 items-start gap-2 text-left">
          <span className="mt-0.5 shrink-0 text-muted group-hover:text-fg" aria-hidden>
            {open ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
          </span>
          <span className="min-w-0 flex-1">
            <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
              {isChapter && <span className="text-xs text-muted tabular-nums">Chapter {g.number}</span>}
              <span className={clsx("font-medium text-fg group-hover:text-accent", isChapter ? "text-[15px]" : "text-sm")}>{g.title}</span>
              {isChapter && <Badge tone={CHAPTER_TONE[g.status]}>{g.status}</Badge>}
              {dropping && <Spinner size={12} />}
            </span>
            <span className="mt-0.5 block text-xs text-muted tabular-nums">
              {[dateRange(g.start_date, g.end_date), countsLine(g.counts)].filter(Boolean).join(" · ") || "No items yet"}
            </span>
            {isChapter && g.abstract && !open && <span className="mt-1.5 block text-sm leading-relaxed text-fg/90">{g.abstract}</span>}
          </span>
        </button>
        {menu}
      </div>
      {!open && g.key_items.length > 0 && (
        <ul className="-mt-1 flex flex-wrap gap-1.5 px-3 pb-3 pl-9 sm:px-4 sm:pb-4 sm:pl-10" aria-label="Key items">
          {g.key_items.map((k) => (
            <li key={k.ref} className="max-w-full">
              <KeyChip item={k} />
            </li>
          ))}
        </ul>
      )}
      {open && (
        <div id={panelId} className="border-t border-line px-3 py-3 sm:px-4">
          {isChapter && g.summary.trim() && (
            <div className="mb-4 max-w-3xl">
              <Markdown projectSlug={projectSlug}>{g.summary}</Markdown>
            </div>
          )}
          <GroupItems projectSlug={projectSlug} groupKey={g.key} groupTitle={g.title} canWrite={canWrite} inChapter={isChapter ? g.number : null} stage={g.stage} />
        </div>
      )}
    </div>
  );
}

const KEY_STYLE: Record<string, { tone: BadgeTone; border: string }> = {
  decision: { tone: "violet", border: "border-l-violet" },
  finding: { tone: "ok", border: "border-l-ok" },
  issue: { tone: "danger", border: "border-l-danger" },
  meeting: { tone: "info", border: "border-l-info" },
  submission: { tone: "accent", border: "border-l-accent" },
};

function typeLabel(t: string): string {
  return ENTITY_LABELS[t as EntityType] ?? t;
}

function KeyChip({ item }: { item: StoryItem }) {
  const tone = KEY_STYLE[item.type]?.tone ?? "neutral";
  return (
    <Link
      to={item.url}
      title={`${typeLabel(item.type)}: ${item.title}${item.status ? ` (${item.status})` : ""}`}
      className="inline-flex max-w-full items-center gap-1.5 rounded-full border border-line bg-surface py-0.5 pr-2 pl-0.5 text-xs text-fg hover:border-line-strong hover:text-accent"
    >
      <Badge tone={tone} className="px-1.5 py-0 text-[10px]">
        {typeLabel(item.type)}
      </Badge>
      <span className={clsx("truncate", item.type === "issue" && !item.open && "line-through decoration-muted/60")}>{item.title}</span>
    </Link>
  );
}

// ---------------------------------------------------------------- level 3: the items

/** The zoom path of the story (Story › stage › chapter), given to the entity page through the
 * link state, so its breadcrumb keeps the story context (SPEC-V2 M, level 4). */
export type StoryTrail = { label: string; to: string }[];

function GroupItems({
  projectSlug,
  groupKey,
  groupTitle,
  canWrite,
  inChapter,
  stage,
}: {
  projectSlug: string;
  groupKey: string;
  groupTitle: string;
  canWrite: boolean;
  inChapter: number | null;
  stage: string;
}) {
  const q = useStoryGroup(projectSlug, groupKey);
  const location = useLocation();
  const base = `/p/${projectSlug}`;
  const trail: StoryTrail = [
    { label: "Story", to: `${base}/story` },
    { label: stageLabel(stage), to: `${base}/story?stage=${encodeURIComponent(stage)}` },
    { label: groupTitle, to: `${location.pathname}${location.search}` },
  ];
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [picking, setPicking] = useState(false);
  const items = q.data?.items ?? [];
  const days = useMemo(() => {
    const out: { day: string; items: StoryItem[] }[] = [];
    for (const it of items) {
      const last = out[out.length - 1];
      if (last && last.day === it.day) last.items.push(it);
      else out.push({ day: it.day, items: [it] });
    }
    return out;
  }, [items]);

  if (q.isLoading) return <Spinner label="Loading items…" />;
  if (q.error) return <ErrorBox error={q.error} />;
  if (items.length === 0)
    return <p className="text-sm text-muted">{inChapter ? "No items in this chapter yet. Select items in “Not in a chapter yet” or on the Steps page, or drag them here." : "No items."}</p>;

  const toggle = (ref: string) =>
    setSelected((s) => {
      const next = new Set(s);
      if (next.has(ref)) next.delete(ref);
      else next.add(ref);
      return next;
    });
  const allOn = selected.size === items.length;
  const refs = [...selected];

  return (
    <div>
      {canWrite && (
        <div className={clsx("mb-2 flex min-h-8 flex-wrap items-center gap-2 rounded-md px-2 py-1 text-xs", selected.size ? "bg-accent-soft/60" : "")}>
          <label className="inline-flex items-center gap-1.5 text-muted">
            <input type="checkbox" className="h-3.5 w-3.5 accent-[var(--c-accent)]" checked={allOn} onChange={() => setSelected(allOn ? new Set() : new Set(items.map((i) => i.ref)))} aria-label="Select all items" />
            {selected.size ? `${selected.size} selected` : "Select"}
          </label>
          {selected.size > 0 && (
            <>
              <Button size="sm" variant="primary" icon={<FolderInput size={13} />} onClick={() => setPicking(true)}>
                {inChapter ? "Move to chapter" : "Add to chapter"}
              </Button>
              <Button size="sm" variant="ghost" icon={<X size={13} />} onClick={() => setSelected(new Set())}>
                Clear
              </Button>
            </>
          )}
          {!selected.size && <span className="hidden text-muted sm:inline">· or drag rows onto a chapter card</span>}
        </div>
      )}
      <ol className="space-y-4">
        {days.map((d) => (
          <li key={d.day}>
            <h4 className="mb-1 text-[11px] font-semibold tracking-wide text-muted uppercase">{format(new Date(`${d.day}T12:00:00`), "EEE d MMM yyyy")}</h4>
            <ul className="space-y-1">
              {d.items.map((it) => (
                <ItemRow
                  key={it.ref}
                  item={it}
                  trail={trail}
                  canWrite={canWrite}
                  checked={selected.has(it.ref)}
                  onCheck={() => toggle(it.ref)}
                  dragRefs={() => (selected.has(it.ref) ? refs : [it.ref])}
                />
              ))}
            </ul>
          </li>
        ))}
      </ol>
      <ChapterPickerModal
        projectSlug={projectSlug}
        open={picking}
        onClose={() => setPicking(false)}
        refs={refs}
        currentChapter={inChapter}
        allowNone={!!inChapter}
        defaultStage={stage}
        onDone={() => setSelected(new Set())}
      />
    </div>
  );
}

function ItemRow({ item, trail, canWrite, checked, onCheck, dragRefs }: { item: StoryItem; trail: StoryTrail; canWrite: boolean; checked: boolean; onCheck: () => void; dragRefs: () => string[] }) {
  const style = item.key ? KEY_STYLE[item.type] : undefined;
  const time = item.type === "step" || item.type === "run" ? format(new Date(item.when), "HH:mm") : null;
  return (
    <li
      draggable={canWrite}
      onDragStart={(e) => {
        const refs = dragRefs();
        e.dataTransfer.setData(DRAG_TYPE, JSON.stringify(refs));
        e.dataTransfer.setData("text/plain", refs.join("\n"));
        e.dataTransfer.effectAllowed = "move";
      }}
      className={clsx(
        "group flex items-center gap-2 rounded-md px-1.5",
        style ? clsx("border border-l-[3px] border-line bg-subtle/60 py-2", style.border) : "py-1 hover:bg-subtle/70",
        checked && "bg-accent-soft/50",
      )}
    >
      {canWrite && (
        <>
          <GripVertical size={13} className="hidden shrink-0 cursor-grab text-muted/60 group-hover:text-muted sm:block" aria-hidden />
          <input type="checkbox" className="h-3.5 w-3.5 shrink-0 accent-[var(--c-accent)]" checked={checked} onChange={onCheck} aria-label={`Select ${item.title}`} />
        </>
      )}
      {style ? (
        <Badge tone={style.tone} className="shrink-0">
          {typeLabel(item.type)}
        </Badge>
      ) : (
        <StepDot status={item.status} type={item.type} />
      )}
      <Link to={item.url} state={{ storyTrail: trail }} className={clsx("min-w-0 flex-1 truncate text-sm hover:text-accent", style ? "font-medium text-fg" : "text-fg")} title={item.title}>
        {!style && item.type !== "step" && <span className="mr-1 text-xs text-muted">{typeLabel(item.type)}:</span>}
        {item.title}
      </Link>
      <span className="flex shrink-0 items-center gap-2 text-xs text-muted">
        {item.status && (style || (item.status !== "done" && item.type === "step")) && <StatusBadge status={item.status} className="hidden sm:inline-flex" />}
        <span className="hidden md:inline-flex">
          <ActorBadge actor={item.created_by} size="sm" />
        </span>
        {time && <span className="tabular-nums">{time}</span>}
      </span>
    </li>
  );
}

const DOT: Record<string, string> = { done: "bg-ok", running: "bg-warn", planned: "bg-info", failed: "bg-danger", abandoned: "bg-line-strong", discarded: "bg-line-strong" };

function StepDot({ status, type }: { status: string | null; type: string }) {
  return (
    <span
      className={clsx("mx-1 h-2 w-2 shrink-0 rounded-full", DOT[status ?? ""] ?? "bg-line-strong", type !== "step" && "rounded-sm")}
      title={status ?? undefined}
      aria-label={status ? `status ${status}` : undefined}
    />
  );
}
