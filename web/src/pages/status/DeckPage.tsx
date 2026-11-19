/**
 * One presentation (SPEC-V2 P.2): presentations/<name>.md, a Marp Markdown deck. The page shows
 * the slides, and has Present mode (full screen, arrow keys or space, slide counter, speaker
 * notes with N), Print / PDF (one 16:9 slide per page) and Download .md. The text is edited in
 * the file itself (All files, or any editor); Cairn keeps the file as it is.
 */
import clsx from "clsx";
import { ChevronLeft, ChevronRight, Download, FileText, Play, Printer, StickyNote, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "react-router";
import { useProjectSlug } from "@/api/core";
import { useRawFile } from "@/api/files";
import { splitSlides } from "@/api/status";
import { Button, ButtonLink, EmptyState, ErrorBox, Markdown, PageHeader, PageSpinner } from "@/components";

type Slide = { md: string; notes: string };

/** Speaker notes are HTML comments (Marp convention); Marp directives (<!-- _class: x -->) are not notes. */
function toSlide(text: string): Slide {
  const notes: string[] = [];
  const md = text.replace(/<!--([\s\S]*?)-->/g, (_m, inner: string) => {
    const t = inner.trim();
    if (t && !/^_?[a-zA-Z]+:\s/.test(t)) notes.push(t);
    return "";
  });
  return { md: md.trim(), notes: notes.join("\n\n") };
}

function deckTitle(text: string, fallback: string): string {
  const fm = text.match(/^---\n([\s\S]*?)\n---/);
  const t = fm?.[1].match(/^title:\s*(.+)$/m)?.[1]?.trim() ?? "";
  return t.replace(/^["']|["']$/g, "") || fallback;
}

export default function DeckPage() {
  const slug = useProjectSlug();
  const name = useParams().name ?? "";
  const path = `presentations/${name}.md`;
  const { data: file, isLoading, error } = useRawFile(slug, path);
  const slides = useMemo(() => (file ? splitSlides(file.content).map(toSlide) : []), [file]);
  const [presenting, setPresenting] = useState<number | null>(null);
  const title = file ? deckTitle(file.content, name) : name;

  useEffect(() => {
    document.title = `${title} · Cairn`;
  }, [title]);

  const download = () => {
    if (!file) return;
    const url = URL.createObjectURL(new Blob([file.content], { type: "text/markdown" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = `${name}.md`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  if (isLoading) return <PageSpinner />;
  if (!file) {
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
  return (
    <div>
      <PageHeader
        title={title}
        breadcrumbs={[{ label: "Presentations", to: `/p/${slug}/presentations` }, { label: name }]}
        description={`${slides.length === 1 ? "1 slide" : `${slides.length} slides`}. Edit the text in the file; slides are separated by a line with ---.`}
        actions={
          <>
            <Button variant="primary" icon={<Play size={15} />} disabled={slides.length === 0} onClick={() => setPresenting(0)}>
              Present
            </Button>
            <ButtonLink to={`/p/${slug}/files/${path}`} icon={<FileText size={15} />}>
              {file.editable ? "Edit file" : "Open file"}
            </ButtonLink>
            <Button icon={<Printer size={15} />} onClick={() => window.print()} title="Print, or save as PDF: one slide per page">
              Print / PDF
            </Button>
            <Button icon={<Download size={15} />} onClick={download}>
              Download .md
            </Button>
          </>
        }
      />
      <style>{PRINT_CSS}</style>
      {slides.length === 0 ? (
        <EmptyState icon={<FileText />} title="No slides yet">
          Add text to the file, or use "Add to presentation" on a result, run or decision.
        </EmptyState>
      ) : (
        <ol className="deck-print-area grid gap-6 lg:grid-cols-2">
          {slides.map((s, i) => (
            <li key={i} className="deck-print-slide">
              <button type="button" onClick={() => setPresenting(i)} className="group block w-full text-left" aria-label={`Present from slide ${i + 1}`}>
                <SlideFrame slide={s} slug={slug} />
              </button>
              <div className="deck-no-print mt-1 flex items-center gap-2 text-xs text-muted">
                <span className="tabular-nums">{i + 1}</span>
                {s.notes && (
                  <span className="inline-flex items-center gap-1" title={s.notes}>
                    <StickyNote size={11} aria-hidden /> notes
                  </span>
                )}
              </div>
            </li>
          ))}
        </ol>
      )}
      {presenting !== null && <PresentMode slides={slides} slug={slug} start={presenting} onClose={() => setPresenting(null)} />}
    </div>
  );
}

/** A 16:9 slide box. `big` = Present mode. */
function SlideFrame({ slide, slug, big }: { slide: Slide; slug: string; big?: boolean }) {
  return (
    <div
      className={clsx(
        "deck-slide relative aspect-video w-full overflow-hidden border-line bg-surface text-fg",
        big ? "rounded-none px-[6%] py-[5%] text-[clamp(1rem,2.2vw,2.2rem)]" : "rounded-lg border px-[6%] py-[5%] text-[0.7rem] shadow-xs group-hover:border-accent",
      )}
    >
      <Markdown projectSlug={slug} headingAnchors={false} className={clsx("deck-md", big && "deck-md-big")}>
        {slide.md}
      </Markdown>
    </div>
  );
}

function PresentMode({ slides, slug, start, onClose }: { slides: Slide[]; slug: string; start: number; onClose: () => void }) {
  const [i, setI] = useState(start);
  const [notes, setNotes] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const go = useCallback((d: number) => setI((x) => Math.min(slides.length - 1, Math.max(0, x + d))), [slides.length]);

  useEffect(() => {
    const el = box.current;
    try {
      void el?.requestFullscreen?.().catch(() => undefined);
    } catch {
      /* full screen is optional */
    }
    const onFs = () => {
      if (!document.fullscreenElement) onClose();
    };
    document.addEventListener("fullscreenchange", onFs);
    return () => {
      document.removeEventListener("fullscreenchange", onFs);
      if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
    };
  }, [onClose]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (["ArrowRight", "ArrowDown", "PageDown", " ", "Enter"].includes(e.key)) {
        e.preventDefault();
        go(1);
      } else if (["ArrowLeft", "ArrowUp", "PageUp", "Backspace"].includes(e.key)) {
        e.preventDefault();
        go(-1);
      } else if (e.key === "Home") setI(0);
      else if (e.key === "End") setI(slides.length - 1);
      else if (e.key === "Escape") onClose();
      else if (e.key === "n" || e.key === "N") setNotes((v) => !v);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [go, onClose, slides.length]);

  const slide = slides[i];
  return (
    <div ref={box} role="dialog" aria-modal="true" aria-label="Present mode" className="fixed inset-0 z-50 flex flex-col bg-bg">
      <div className="flex min-h-0 flex-1 items-center justify-center p-2 sm:p-6">
        <div className="w-full max-w-[min(100%,calc((100vh-6rem)*16/9))]">
          <SlideFrame slide={slide} slug={slug} big />
        </div>
      </div>
      {notes && (
        <div className="max-h-40 overflow-auto border-t border-line bg-surface px-6 py-3 text-sm whitespace-pre-wrap text-fg">
          {slide.notes || <span className="text-muted">No notes on this slide.</span>}
        </div>
      )}
      <div className="flex items-center gap-2 border-t border-line bg-surface px-3 py-2 text-sm text-muted">
        <Button size="sm" variant="ghost" icon={<ChevronLeft size={14} />} onClick={() => go(-1)} disabled={i === 0} aria-label="Previous slide" />
        <span className="tabular-nums">
          {i + 1} / {slides.length}
        </span>
        <Button size="sm" variant="ghost" icon={<ChevronRight size={14} />} onClick={() => go(1)} disabled={i === slides.length - 1} aria-label="Next slide" />
        <Button size="sm" variant="ghost" icon={<StickyNote size={14} />} onClick={() => setNotes((v) => !v)} className="ml-2">
          {notes ? "Hide notes" : "Notes (N)"}
        </Button>
        <span className="ml-auto hidden text-xs sm:inline">Arrow keys or space to move · Esc to stop</span>
        <Button size="sm" variant="ghost" icon={<X size={14} />} onClick={onClose}>
          Stop
        </Button>
      </div>
    </div>
  );
}

/** Slide text sizes, and Print / PDF: only the slides, one 16:9 slide per page. */
const PRINT_CSS = `
.deck-md h1 { font-size: 2.2em; line-height: 1.15; margin: 0 0 .4em; }
.deck-md h2 { font-size: 1.6em; line-height: 1.2; margin: 0 0 .5em; }
.deck-md h3 { font-size: 1.25em; margin: 0 0 .4em; }
.deck-md, .deck-md p, .deck-md li, .deck-md td, .deck-md th { font-size: 1em; }
.deck-md img { max-height: 55%; max-width: 100%; object-fit: contain; }
@media print {
  @page { size: 1280px 720px; margin: 0; }
  body * { visibility: hidden; }
  .deck-print-area, .deck-print-area * { visibility: visible; }
  .deck-print-area { position: absolute; inset: 0 auto auto 0; width: 1280px; display: block; }
  .deck-print-slide { width: 1280px; height: 720px; break-after: page; page-break-after: always; }
  .deck-print-slide .deck-slide { width: 1280px; height: 720px; border: 0; border-radius: 0; box-shadow: none; font-size: 28px; }
  .deck-no-print { display: none !important; }
}
`;
