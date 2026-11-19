/**
 * One presentation (SPEC-V2 P.2): presentations/<name>.md, a Marp Markdown deck.
 *
 * - Slides view: every slide rendered with Marp (Shadow DOM), with notes and problems marked.
 * - Edit (editors): the live-preview Markdown editor next to the selected slide and its notes;
 *   a strip of thumbnails to pick, drag to reorder, copy or delete slides. Nothing is saved until
 *   Save (Ctrl/Cmd+S). The file stays a normal Markdown file (Obsidian, VS Code, Marp CLI).
 * - Present (overlay, full screen) with the presenter view in a second window; Print / PDF
 *   (one 16:9 slide per page) and Handout (slides with notes); .pptx; download .md.
 * - "Refresh from data": a dry run lists the generated data blocks and a diff; edited blocks are
 *   kept unless "Take new" is picked, "Keep mine" marks them so Cairn does not ask again.
 * - Talk history (`presented:`), status draft / ready / presented, freeze, duplicate.
 */
import { DndContext, KeyboardSensor, PointerSensor, closestCenter, useSensor, useSensors, type DragEndEvent } from "@dnd-kit/core";
import { SortableContext, horizontalListSortingStrategy, sortableKeyboardCoordinates, useSortable } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import {
  AlertTriangle,
  CheckCircle2,
  Copy,
  Download,
  FileDown,
  FileText,
  GripVertical,
  History,
  Lock,
  MoreHorizontal,
  Pencil,
  Play,
  Printer,
  RefreshCw,
  Save,
  StickyNote,
  Trash2,
  Unlock,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { useNavigate, useParams } from "react-router";
import { errorMessage } from "@/api/client";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useRawFile, useSaveFile } from "@/api/files";
import { useDeckInfo, useDeckMeta, useDuplicateDeck, useMarkPresented, useRefreshDeck, type BlockChange, type DeckStatus, type LintItem, type RefreshResult } from "@/api/status";
import { Badge, Button, EmptyState, ErrorBox, Menu, Modal, PageHeader, PageSpinner, Spinner, type BadgeTone, type MenuItem } from "@/components";
import { LazyMarkdownEditor } from "@/components/LazyMarkdownEditor";
import { changedSlide, deckTitle, duplicateSlide, moveSlide, realSlides, removeSlide, splitDeck } from "./deckText";
import { useMarp, type MarpDeck } from "./marp";
import { MarpSlide } from "./MarpSlide";
import { AudienceView } from "./present";
import { useDark } from "./useDark";

export const DECK_STATUS: Record<DeckStatus, { label: string; tone: BadgeTone }> = {
  draft: { label: "Draft", tone: "neutral" },
  ready: { label: "Ready", tone: "info" },
  presented: { label: "Presented", tone: "ok" },
};

export default function DeckPage() {
  const slug = useProjectSlug();
  const name = useParams().name ?? "";
  const path = `presentations/${name}.md`;
  const navigate = useNavigate();
  const qc = useQueryClient();
  const dark = useDark();
  const canWrite = useCanWrite(slug);
  const { data: file, isLoading, error, refetch } = useRawFile(slug, path);
  const info = useDeckInfo(slug, name);
  const save = useSaveFile(slug);
  const meta = useDeckMeta(slug, name);
  const presented = useMarkPresented(slug, name);
  const dup = useDuplicateDeck(slug, name);

  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<string | null>(null);
  const [selected, setSelected] = useState(0);
  const [presenting, setPresenting] = useState<number | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [overflow, setOverflow] = useState<Set<number>>(new Set());
  const [pptxBusy, setPptxBusy] = useState(false);
  const [pptxError, setPptxError] = useState<string | null>(null);

  const text = draft ?? file?.content;
  const dirty = draft !== null && draft !== file?.content;
  const images = info.data?.images;
  const { deck, error: renderError } = useMarp(text, { slug, images, delay: editing ? 150 : 0 });
  const title = text ? deckTitle(text, name) : name;
  const editable = canWrite && !!file?.editable;
  const d = info.data;
  const frozen = !!d && (d.freeze || d.status === "presented");

  useEffect(() => {
    document.title = `${title} · Cairn`;
  }, [title]);

  // leaving with unsaved changes
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const onOverflow = useCallback((i: number, over: boolean) => {
    setOverflow((prev) => {
      if (prev.has(i) === over) return prev;
      const next = new Set(prev);
      if (over) next.add(i);
      else next.delete(i);
      return next;
    });
  }, []);

  const edit = (value: string) => {
    const before = draft ?? file?.content ?? "";
    const ch = changedSlide(before, value);
    if (ch !== null) setSelected(ch);
    setDraft(value);
  };

  const doSave = useCallback(() => {
    if (!file || draft === null) return;
    save.mutate(
      { path, content: draft, base_sha: file.sha256 },
      {
        onSuccess: () => {
          setDraft(null);
          void refetch();
          qc.invalidateQueries({ queryKey: ["project", slug, "presentations"] });
        },
      },
    );
  }, [file, draft, save, path, refetch, qc, slug]);

  const download = () => {
    if (!text) return;
    const url = URL.createObjectURL(new Blob([text], { type: "text/markdown" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `${name}.md`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const pptx = async () => {
    if (!text) return;
    setPptxBusy(true);
    setPptxError(null);
    try {
      const { exportPptx } = await import("./pptx");
      await exportPptx(text, { slug, images, fileName: `${name}.pptx`, title });
    } catch (err) {
      setPptxError(err instanceof Error ? err.message : "The .pptx file could not be made.");
    } finally {
      setPptxBusy(false);
    }
  };

  const presentBase = `/p/${slug}/presentations/${encodeURIComponent(name)}/present`;
  const channel = `cairn-deck-${slug}-${name}`;

  if (isLoading) return <PageSpinner />;
  if (!file || !text) {
    return (
      <div>
        <PageHeader title="Presentation" breadcrumbs={[{ label: "Presentations", to: `/p/${slug}/presentations` }]} />
        <ErrorBox error={error} />
        <EmptyState icon={<FileText />} title="This presentation was not found">
          It may have been renamed or deleted.
        </EmptyState>
      </div>
    );
  }

  const count = deck?.slides.length ?? realSlides(splitDeck(text)).length;
  const lint: LintItem[] = [
    ...(d?.warnings ?? []),
    ...[...overflow].sort((a, b) => a - b).map((i) => ({ slide: i + 1, level: "warn" as const, message: "The text is taller than the slide. Make it shorter, or add <!-- fit --> to a heading." })),
  ];

  const more: MenuItem[] = [
    { label: "Print / PDF (one slide per page)", icon: <Printer size={14} />, onClick: () => window.open(`${presentBase}?print=slides`, "_blank", "noopener") },
    { label: "Handout PDF (slides with notes)", icon: <StickyNote size={14} />, onClick: () => window.open(`${presentBase}?print=handout`, "_blank", "noopener") },
    { label: pptxBusy ? "Making the .pptx…" : "Download .pptx (PowerPoint)", icon: <FileDown size={14} />, onClick: () => void pptx() },
    { label: "Download .md", icon: <Download size={14} />, onClick: download },
    { label: file.editable ? "Open the file" : "Show the file", icon: <FileText size={14} />, to: `/p/${slug}/files/${path}` },
  ];
  if (editable) {
    more.push({ divider: true });
    if (d?.status !== "ready" && d?.status !== "presented") more.push({ label: "Mark as ready", icon: <CheckCircle2 size={14} />, onClick: () => meta.mutate({ status: "ready" }) });
    more.push({ label: "I gave this talk (add to history)", icon: <History size={14} />, onClick: () => presented.mutate({ event: d?.event ?? "" }) });
    more.push({
      label: d?.freeze ? "Unfreeze (allow refresh from data)" : "Freeze (no refresh from data)",
      icon: d?.freeze ? <Unlock size={14} /> : <Lock size={14} />,
      onClick: () => meta.mutate({ freeze: !d?.freeze }),
    });
    more.push({ label: "Duplicate as a new draft", icon: <Copy size={14} />, onClick: () => dup.mutate({}, { onSuccess: (x) => navigate(x.url) }) });
  }

  return (
    <div>
      <PageHeader
        title={title}
        breadcrumbs={[{ label: "Presentations", to: `/p/${slug}/presentations` }, { label: name }]}
        badges={
          d && (
            <>
              <Badge tone={DECK_STATUS[d.status ?? "draft"]?.tone ?? "neutral"}>{DECK_STATUS[d.status ?? "draft"]?.label ?? d.status}</Badge>
              {d.freeze && (
                <Badge tone="neutral" icon={<Lock size={11} />} title="Refresh from data is off">
                  Frozen
                </Badge>
              )}
            </>
          )
        }
        description={
          <>
            {count === 1 ? "1 slide" : `${count} slides`}
            {d?.duration ? ` · ${d.duration} min` : ""}
            {d?.event ? ` · ${d.event}` : ""}
            {d?.presented.length ? ` · last given ${d.presented[d.presented.length - 1].date}` : ""}
            {". "}A Markdown file in the Marp format: slides are split by a line with ---, notes are {"<!-- ... -->"}.
          </>
        }
        actions={
          <>
            <Button variant="primary" icon={<Play size={15} />} disabled={count === 0 || !deck} onClick={() => setPresenting(editing ? selected : 0)}>
              Present
            </Button>
            {editable && !editing && (
              <Button icon={<Pencil size={15} />} onClick={() => setEditing(true)}>
                Edit
              </Button>
            )}
            {editable && !editing && (d?.blocks ?? 0) > 0 && !frozen && (
              <Button icon={<RefreshCw size={15} />} onClick={() => setRefreshing(true)} title="Update the generated tables and lists with the current data">
                Refresh from data
              </Button>
            )}
            <Menu label="More actions" trigger={<MoreHorizontal size={16} />} items={more} />
          </>
        }
      />
      <ErrorBox error={meta.error ?? presented.error ?? dup.error} />
      {pptxError && <p className="mb-3 text-sm text-danger">{pptxError}</p>}
      {renderError && <p className="mb-3 text-sm text-danger">{renderError}</p>}
      <Checks items={lint} onPick={(n) => setSelected(n - 1)} />

      {editing ? (
        <Editor
          slug={slug}
          text={text}
          deck={deck}
          dark={dark}
          selected={Math.min(selected, Math.max(0, count - 1))}
          onSelect={setSelected}
          onChange={edit}
          onSave={doSave}
          dirty={dirty}
          saving={save.isPending}
          saveError={save.error}
          onDone={() => {
            if (dirty && !window.confirm("Leave the editor without saving your changes?")) return;
            setDraft(null);
            save.reset();
            setEditing(false);
          }}
          onDiscard={() => {
            setDraft(null);
            save.reset();
          }}
          onReload={() => {
            void refetch();
            save.reset();
          }}
          onOverflow={onOverflow}
        />
      ) : count === 0 ? (
        <EmptyState icon={<FileText />} title="No slides yet">
          {editable ? 'Click Edit to write slides, or use "Add to presentation" on a result, run or decision.' : "Nobody has written slides here yet."}
        </EmptyState>
      ) : !deck ? (
        <div className="py-10">
          <Spinner label="Loading the slides" />
        </div>
      ) : (
        <ol className="grid gap-6 lg:grid-cols-2">
          {deck.slides.map((s, i) => (
            <li key={i}>
              <button type="button" onClick={() => setPresenting(i)} className="group block w-full overflow-hidden rounded-lg border border-line text-left shadow-xs hover:border-accent focus-visible:outline-2 focus-visible:outline-accent" aria-label={`Present from slide ${i + 1}`}>
                <MarpSlide css={deck.css} html={s.html} dark={dark} label={`Slide ${i + 1}`} onOverflow={(o) => onOverflow(i, o)} />
              </button>
              <div className="mt-1 flex items-center gap-2 text-xs text-muted">
                <span className="tabular-nums">{i + 1}</span>
                {s.notes && (
                  <span className="inline-flex min-w-0 items-center gap-1" title={s.notes}>
                    <StickyNote size={12} aria-hidden /> <span className="truncate">{s.notes.split("\n")[0]}</span>
                  </span>
                )}
                {overflow.has(i) && (
                  <span className="inline-flex items-center gap-1 text-warn">
                    <AlertTriangle size={12} aria-hidden /> text cut off
                  </span>
                )}
              </div>
            </li>
          ))}
        </ol>
      )}

      {d && d.presented.length > 0 && !editing && (
        <section className="mt-8">
          <h2 className="mb-2 text-sm font-semibold text-fg">Talk history</h2>
          <ul className="divide-y divide-line rounded-lg border border-line bg-surface text-sm">
            {[...d.presented].reverse().map((t, i) => (
              <li key={i} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2">
                <span className="font-medium text-fg tabular-nums">{t.date}</span>
                {t.event && <span className="text-fg">{t.event}</span>}
                {t.by && <span className="text-muted">by {t.by}</span>}
                {t.commit && (
                  <span className="ml-auto font-mono text-xs text-muted" title="The git version of the project folder at this talk (see History in All files)">
                    version {t.commit.slice(0, 7)}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      {refreshing && <RefreshModal slug={slug} deck={path} onClose={() => setRefreshing(false)} onDone={() => void refetch()} />}
      {presenting !== null && deck && (
        <AudienceView deck={deck} start={presenting} onExit={() => setPresenting(null)} channel={channel} presenterUrl={`${presentBase}?view=presenter#${presenting + 1}`} dark={dark} duration={d?.duration} title={title} />
      )}
    </div>
  );
}

// ---------------------------------------------------------------- checks before the talk

function Checks({ items, onPick }: { items: LintItem[]; onPick: (slide: number) => void }) {
  const [open, setOpen] = useState(false);
  if (items.length === 0) return null;
  const warns = items.filter((i) => i.level === "warn").length;
  return (
    <div className={clsx("mb-4 rounded-lg border px-4 py-2 text-sm", warns ? "border-warn/40 bg-warn-soft/40" : "border-line bg-surface")}>
      <button type="button" className="flex w-full items-center gap-2 text-left" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
        <AlertTriangle size={14} className={warns ? "text-warn" : "text-muted"} aria-hidden />
        <span className="flex-1 font-medium text-fg">{items.length === 1 ? "1 thing to check before the talk" : `${items.length} things to check before the talk`}</span>
        <span className="text-xs text-muted">{open ? "Hide" : "Show"}</span>
      </button>
      {open && (
        <ul className="mt-2 space-y-1">
          {items.map((it, i) => (
            <li key={i} className="flex items-baseline gap-2">
              {it.slide ? (
                <button type="button" className="shrink-0 text-xs text-accent tabular-nums hover:underline" onClick={() => onPick(it.slide as number)}>
                  Slide {it.slide}
                </button>
              ) : (
                <span className="shrink-0 text-xs text-muted">File</span>
              )}
              <span className={it.level === "info" ? "text-muted" : "text-fg"}>{it.message}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- editor

function Editor({
  slug,
  text,
  deck,
  dark,
  selected,
  onSelect,
  onChange,
  onSave,
  dirty,
  saving,
  saveError,
  onDone,
  onDiscard,
  onReload,
  onOverflow,
}: {
  slug: string;
  text: string;
  deck: MarpDeck | null;
  dark: boolean;
  selected: number;
  onSelect: (i: number) => void;
  onChange: (v: string) => void;
  onSave: () => void;
  dirty: boolean;
  saving: boolean;
  saveError: unknown;
  onDone: () => void;
  onDiscard: () => void;
  onReload: () => void;
  onOverflow: (i: number, over: boolean) => void;
}) {
  const slide = deck?.slides[selected];
  const [live, setLive] = useState(false);
  const conflict = saveError instanceof Error && /changed since|reload/i.test(saveError.message);
  return (
    <div>
      <div className="sticky top-0 z-10 -mx-1 mb-3 flex flex-wrap items-center gap-2 border-b border-line bg-bg/95 px-1 py-2 backdrop-blur">
        <span className={clsx("text-sm", dirty ? "font-medium text-fg" : "text-muted")}>{dirty ? "Unsaved changes" : "All changes saved"}</span>
        <span className="hidden text-xs text-muted sm:inline">· Ctrl/⌘+S saves · drag the thumbnails to change the order</span>
        <span className="ml-auto flex gap-2">
          {dirty && (
            <Button size="sm" variant="ghost" onClick={onDiscard}>
              Discard
            </Button>
          )}
          <Button size="sm" variant="primary" icon={<Save size={14} />} loading={saving} disabled={!dirty} onClick={onSave}>
            Save
          </Button>
          <Button size="sm" icon={<X size={14} />} onClick={onDone}>
            Done
          </Button>
        </span>
      </div>
      {saveError ? (
        <div className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border border-danger/40 bg-danger-soft/40 px-3 py-2 text-sm text-danger">
          <span className="flex-1">{errorMessage(saveError)}</span>
          {conflict && (
            <Button size="sm" onClick={onReload}>
              Load the new version (your changes stay here until you discard them)
            </Button>
          )}
        </div>
      ) : null}
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <div className="min-w-0">
          <LazyMarkdownEditor value={text} onChange={onChange} projectSlug={slug} onSave={onSave} livePreview={live} minHeight="32rem" maxHeight="70vh" ariaLabel="Deck text (Markdown)" />
          <label className="mt-1 inline-flex items-center gap-1.5 text-xs text-muted">
            <input type="checkbox" className="accent-accent" checked={live} onChange={(e) => setLive(e.target.checked)} />
            Live preview in the editor (Markdown shown formatted, syntax only on the current line)
          </label>
        </div>
        <div className="min-w-0 space-y-3">
          <div className="overflow-hidden rounded-lg border border-line shadow-xs">
            {slide && deck ? <MarpSlide css={deck.css} html={slide.html} dark={dark} label={`Slide ${selected + 1}`} onOverflow={(o) => onOverflow(selected, o)} /> : <div className="grid aspect-video place-items-center text-sm text-muted">{deck ? "No slide here." : <Spinner label="Loading" />}</div>}
          </div>
          <div className="rounded-lg border border-line bg-surface px-3 py-2 text-sm">
            <div className="mb-1 flex items-center gap-1 text-xs font-medium text-muted">
              <StickyNote size={12} aria-hidden /> Notes for slide {selected + 1}
            </div>
            {slide?.notes ? <p className="whitespace-pre-wrap text-fg">{slide.notes}</p> : <p className="text-muted">No notes. Write them in the slide as {"<!-- your notes -->"}.</p>}
          </div>
        </div>
      </div>
      {deck && <ThumbStrip deck={deck} dark={dark} selected={selected} onSelect={onSelect} text={text} onReplace={onChange} />}
    </div>
  );
}

function ThumbStrip({ deck, dark, selected, onSelect, text, onReplace }: { deck: MarpDeck; dark: boolean; selected: number; onSelect: (i: number) => void; text: string; onReplace: (v: string) => void }) {
  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 6 } }), useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }));
  const raw = realSlides(splitDeck(text)).length;
  const same = raw === deck.slides.length; // reorder only when the text and the slides agree
  const ids = useMemo(() => deck.slides.map((_s, i) => `slide-${i}`), [deck.slides]);
  const end = (e: DragEndEvent) => {
    if (!e.over || e.active.id === e.over.id) return;
    const from = ids.indexOf(String(e.active.id));
    const to = ids.indexOf(String(e.over.id));
    if (from < 0 || to < 0) return;
    onReplace(moveSlide(text, from, to));
    onSelect(to);
  };
  return (
    <div className="mt-4">
      <DndContext
        sensors={sensors}
        collisionDetection={closestCenter}
        onDragEnd={end}
        accessibility={{
          announcements: {
            onDragStart: ({ active }) => `Picked up slide ${ids.indexOf(String(active.id)) + 1}.`,
            onDragOver: ({ over }) => (over ? `Over position ${ids.indexOf(String(over.id)) + 1}.` : "Not over a slide."),
            onDragEnd: ({ over }) => (over ? `Moved to position ${ids.indexOf(String(over.id)) + 1}.` : "Not moved."),
            onDragCancel: () => "Not moved.",
          },
        }}
      >
        <SortableContext items={ids} strategy={horizontalListSortingStrategy}>
          <ol className="flex gap-3 overflow-x-auto pb-2" aria-label="Slides">
            {deck.slides.map((s, i) => (
              <Thumb
                key={ids[i]}
                id={ids[i]}
                index={i}
                css={deck.css}
                html={s.html}
                dark={dark}
                active={i === selected}
                canMove={same}
                onSelect={() => onSelect(i)}
                actions={
                  same ? (
                    <>
                      <ThumbAction label={`Copy slide ${i + 1}`} onClick={() => onReplace(duplicateSlide(text, i))}>
                        <Copy size={12} />
                      </ThumbAction>
                      <ThumbAction
                        label={`Delete slide ${i + 1}`}
                        onClick={() => {
                          if (window.confirm(`Delete slide ${i + 1}? You can still discard the change before saving.`)) {
                            onReplace(removeSlide(text, i));
                            onSelect(Math.max(0, i - 1));
                          }
                        }}
                      >
                        <Trash2 size={12} />
                      </ThumbAction>
                    </>
                  ) : null
                }
              />
            ))}
          </ol>
        </SortableContext>
      </DndContext>
    </div>
  );
}

function ThumbAction({ label, onClick, children }: { label: string; onClick: () => void; children: ReactNode }) {
  return (
    <button type="button" className="rounded p-0.5 text-muted hover:bg-subtle hover:text-fg" onClick={onClick} aria-label={label} title={label}>
      {children}
    </button>
  );
}

function Thumb({ id, index, css, html, dark, active, canMove, onSelect, actions }: { id: string; index: number; css: string; html: string; dark: boolean; active: boolean; canMove: boolean; onSelect: () => void; actions: ReactNode }) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id, disabled: !canMove });
  return (
    <li ref={setNodeRef} style={{ transform: CSS.Transform.toString(transform), transition }} className={clsx("w-44 shrink-0", isDragging && "z-10 opacity-80")}>
      <button type="button" onClick={onSelect} className={clsx("block w-full overflow-hidden rounded-md border-2 text-left", active ? "border-accent" : "border-line hover:border-line-strong")} aria-label={`Show slide ${index + 1}`} aria-current={active ? "true" : undefined}>
        <MarpSlide css={css} html={html} dark={dark} />
      </button>
      <div className="mt-0.5 flex items-center gap-1 text-xs text-muted">
        {canMove && (
          <button type="button" className="cursor-grab rounded p-0.5 hover:bg-subtle hover:text-fg active:cursor-grabbing" aria-label={`Move slide ${index + 1} (drag, or Space then arrow keys)`} {...attributes} {...listeners}>
            <GripVertical size={12} />
          </button>
        )}
        <span className="tabular-nums">{index + 1}</span>
        <span className="ml-auto flex gap-0.5">{actions}</span>
      </div>
    </li>
  );
}

// ---------------------------------------------------------------- refresh from data

const BLOCK_STATUS: Record<BlockChange["status"], { label: string; tone: BadgeTone; help: string }> = {
  same: { label: "No change", tone: "neutral", help: "The data has not changed." },
  update: { label: "Will update", tone: "info", help: "New data. Nobody edited this block, so it is replaced." },
  edited: { label: "Edited by a person", tone: "warn", help: "Someone changed this block. Pick “Take new” or “Keep mine”." },
  take: { label: "Take new", tone: "accent", help: "Edited, but the new data replaces the text." },
  keep: { label: "Keep mine", tone: "ok", help: "The edited text stays, and Cairn will not ask about it again." },
  pinned: { label: "Kept (your text)", tone: "neutral", help: "You chose “Keep mine” before. Pick “Take new” to update it anyway." },
  gone: { label: "No data now", tone: "neutral", help: "The item was deleted or is private, or the section is empty. The block is kept." },
};

/** A readable name for a block key ("models", "item:run:<id>", "group:unet"). */
function blockName(key: string): string {
  const names: Record<string, string> = { goal: "Goal", tldr: "TL;DR", data: "Data now", models: "Models", decisions: "Decisions", questions: "Where we need input", next: "Next steps", metrics: "Backup: all runs", issues: "Backup: data issues" };
  if (names[key]) return names[key];
  if (key.startsWith("group:")) return `Models: ${key.slice(6)}`;
  const m = key.match(/^item:([a-z_]+):/);
  return m ? `${m[1] === "finding" ? "Result" : m[1][0].toUpperCase() + m[1].slice(1)} slide` : key;
}

/** "Refresh from data": dry run first, then write with the chosen edited blocks in take / keep. */
function RefreshModal({ slug, deck, onClose, onDone }: { slug: string; deck: string; onClose: () => void; onDone: () => void }) {
  const refresh = useRefreshDeck(slug);
  const [preview, setPreview] = useState<RefreshResult | null>(null);
  const [choice, setChoice] = useState<Record<string, "take" | "keep" | undefined>>({});
  const [done, setDone] = useState<RefreshResult | null>(null);
  const { mutate } = refresh;
  const lists = (c: typeof choice) => ({
    take: Object.keys(c).filter((k) => c[k] === "take"),
    keep: Object.keys(c).filter((k) => c[k] === "keep"),
  });
  const runDry = useCallback((c: typeof choice) => mutate({ deck, dry_run: true, ...lists(c) }, { onSuccess: (r) => setPreview(r) }), [deck, mutate]);
  useEffect(() => runDry({}), [runDry]);

  const pick = (key: string, v: "take" | "keep") => {
    const next = { ...choice, [key]: choice[key] === v ? undefined : v };
    setChoice(next);
    runDry(next);
  };
  const changes = preview ? preview.blocks.filter((b) => ["update", "take", "keep"].includes(b.status)).length : 0;
  const write = () =>
    mutate(
      { deck, dry_run: false, ...lists(choice) },
      {
        onSuccess: (r) => {
          setDone(r);
          onDone();
        },
      },
    );

  return (
    <Modal
      open
      onClose={onClose}
      size="xl"
      title="Refresh from data"
      footer={
        done ? (
          <Button variant="primary" onClick={onClose}>
            Close
          </Button>
        ) : (
          <>
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button variant="primary" loading={refresh.isPending} disabled={!preview || changes === 0} onClick={write}>
              {changes === 0 ? "Nothing to update" : `Update ${changes === 1 ? "1 block" : `${changes} blocks`}`}
            </Button>
          </>
        )
      }
    >
      {done ? (
        <p className="text-sm text-fg">{done.written ? "The deck was updated. The change is one edit in the file history, so it is easy to undo." : "Nothing changed."}</p>
      ) : (
        <div className="space-y-4 text-sm">
          <p className="text-muted">Tables and lists that Cairn made are updated with the current data. Text outside these blocks, speaker notes and the slide order are never changed. Nothing is written until you click Update.</p>
          {refresh.error && <p className="text-danger">{errorMessage(refresh.error)}</p>}
          {preview?.frozen && <p className="text-fg">This deck is frozen (or was presented), so it is not refreshed. Duplicate it to make an updated copy.</p>}
          {!preview ? (
            <p className="text-muted">Checking the data…</p>
          ) : preview.blocks.length === 0 ? (
            !preview.frozen && <p className="text-muted">This deck has no generated data blocks.</p>
          ) : (
            <ul className="divide-y divide-line rounded-lg border border-line">
              {preview.blocks.map((b, i) => {
                const st = BLOCK_STATUS[b.status];
                const ask = ["edited", "take", "keep", "pinned"].includes(b.status);
                return (
                  <li key={`${b.key}-${i}`} className="px-3 py-2">
                    <div className="flex flex-wrap items-center gap-2">
                      {b.slide ? <span className="text-xs text-muted tabular-nums">Slide {b.slide}</span> : null}
                      <span className="font-medium text-fg">{blockName(b.key)}</span>
                      <Badge tone={st.tone} title={st.help}>
                        {st.label}
                      </Badge>
                      {ask && b.new !== null && (
                        <span className="ml-auto flex gap-1">
                          <Button size="sm" variant={choice[b.key] === "take" ? "primary" : "secondary"} onClick={() => pick(b.key, "take")} disabled={refresh.isPending} aria-pressed={choice[b.key] === "take"}>
                            Take new
                          </Button>
                          {b.status !== "pinned" && (
                            <Button size="sm" variant={choice[b.key] === "keep" ? "primary" : "secondary"} onClick={() => pick(b.key, "keep")} disabled={refresh.isPending} aria-pressed={choice[b.key] === "keep"}>
                              Keep mine
                            </Button>
                          )}
                        </span>
                      )}
                    </div>
                    {ask && b.new !== null && b.status !== "pinned" && (
                      <div className="mt-2 grid gap-2 md:grid-cols-2">
                        <div>
                          <div className="mb-0.5 text-xs text-muted">Your text</div>
                          <pre className="max-h-40 overflow-auto rounded border border-line bg-subtle p-2 font-mono text-xs whitespace-pre-wrap">{b.old}</pre>
                        </div>
                        <div>
                          <div className="mb-0.5 text-xs text-muted">From the data now</div>
                          <pre className="max-h-40 overflow-auto rounded border border-line bg-subtle p-2 font-mono text-xs whitespace-pre-wrap">{b.new}</pre>
                        </div>
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
          {preview?.warnings && preview.warnings.length > 0 && (
            <ul className="space-y-1 rounded-lg border border-warn/40 bg-warn-soft/40 px-3 py-2">
              {preview.warnings.map((w, i) => (
                <li key={i} className="flex gap-2 text-fg">
                  <AlertTriangle size={14} className="mt-0.5 shrink-0 text-warn" aria-hidden />
                  {w}
                </li>
              ))}
            </ul>
          )}
          {preview && !preview.frozen && (
            <div>
              <h3 className="mb-1 text-xs font-semibold tracking-wide text-muted uppercase">Changes to the file</h3>
              {preview.diff ? <DiffView diff={preview.diff} /> : <p className="text-muted">No changes.</p>}
            </div>
          )}
        </div>
      )}
    </Modal>
  );
}

function DiffView({ diff }: { diff: string }) {
  return (
    <pre className="max-h-80 overflow-auto rounded-lg border border-line bg-subtle p-2 font-mono text-xs leading-5">
      {diff.split("\n").map((line, i) => (
        <div
          key={i}
          className={clsx(
            "break-words whitespace-pre-wrap",
            line.startsWith("+") && !line.startsWith("+++") && "bg-ok-soft text-ok",
            line.startsWith("-") && !line.startsWith("---") && "bg-danger-soft text-danger",
            line.startsWith("@@") && "text-info",
          )}
        >
          {line || " "}
        </div>
      ))}
    </pre>
  );
}
