/**
 * Shared parts of a Marp deck view (SPEC-V2 P.2): slide parsing, the 16:9 slide box and Present
 * mode. Used by the deck page (DeckPage) and by a share link to a deck file (SharedViewPage).
 */
import clsx from "clsx";
import { ChevronLeft, ChevronRight, StickyNote, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { splitSlides } from "@/api/status";
import { Button, Markdown } from "@/components";

export type Slide = { md: string; notes: string };

/** Speaker notes are HTML comments (Marp convention); Marp directives (<!-- _class: x -->) are not notes. */
export function toSlide(text: string): Slide {
  const notes: string[] = [];
  const md = text.replace(/<!--([\s\S]*?)-->/g, (_m, inner: string) => {
    const t = inner.trim();
    if (t && !/^_?[a-zA-Z]+:\s/.test(t)) notes.push(t);
    return "";
  });
  return { md: md.trim(), notes: notes.join("\n\n") };
}

/** The slides of a deck file (with or without front matter). */
export function deckSlides(text: string): Slide[] {
  return splitSlides(text).map(toSlide);
}

/** A 16:9 slide box. `big` = Present mode. */
export function SlideFrame({ slide, slug, big, shareToken }: { slide: Slide; slug: string; big?: boolean; shareToken?: string }) {
  return (
    <div
      className={clsx(
        "deck-slide relative aspect-video w-full overflow-hidden border-line bg-surface text-fg",
        big ? "rounded-none px-[6%] py-[5%] text-[clamp(1rem,2.2vw,2.2rem)]" : "rounded-lg border px-[6%] py-[5%] text-[0.7rem] shadow-xs group-hover:border-accent",
      )}
    >
      <Markdown projectSlug={slug} shareToken={shareToken} headingAnchors={false} className={clsx("deck-md", big && "deck-md-big")}>
        {slide.md}
      </Markdown>
    </div>
  );
}

export function PresentMode({ slides, slug, start, onClose, shareToken }: { slides: Slide[]; slug: string; start: number; onClose: () => void; shareToken?: string }) {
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
          <SlideFrame slide={slide} slug={slug} big shareToken={shareToken} />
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
export const DECK_CSS = `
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
