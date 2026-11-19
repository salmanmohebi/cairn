/**
 * Shared parts of a deck view (SPEC-V2 P.2), kept for the pages that show a deck without the deck
 * page (a share link: pages/sharing/SharedViewPage.tsx). Since the final round they render with
 * Marp (pages/presentations/marp.ts): the same look as the deck page, Present mode with the
 * keys, overview and help.
 *
 * Exports: Slide, toSlide, deckSlides, SlideFrame, PresentMode, DECK_CSS.
 */
import clsx from "clsx";
import { useDark as useIsDark } from "../presentations/useDark";
import { Spinner } from "@/components";
import { notesOfSlide, realSlides, splitDeck } from "../presentations/deckText";
import { useMarp } from "../presentations/marp";
import { MarpSlide } from "../presentations/MarpSlide";
import { AudienceView } from "../presentations/present";

/** One slide: its Markdown and notes, plus the whole deck text and its place (for Marp). */
export type Slide = { md: string; notes: string; deck?: string; index?: number };

/** Speaker notes are HTML comments (Marp convention); Marp directives (<!-- _class: x -->) are not notes. */
export function toSlide(text: string): Slide {
  const md = text
    .replace(/<!--([\s\S]*?)-->/g, (m, inner: string) => (/^\s*_?[a-zA-Z]+:\s*\S+\s*$/.test(inner) ? m : ""))
    .replace(/^\[\/\/\]: # \(cairn:[^)]*\)\s*$/gm, "")
    .trim();
  return { md, notes: notesOfSlide(text) };
}

/** The slides of a deck file (with or without front matter). */
export function deckSlides(text: string): Slide[] {
  return realSlides(splitDeck(text)).map((s, i) => ({ ...toSlide(s.text), deck: text, index: i }));
}

/** A slide box. `big` = Present mode size. */
export function SlideFrame({ slide, slug, big, shareToken }: { slide: Slide; slug: string; big?: boolean; shareToken?: string }) {
  const dark = useIsDark();
  const { deck, error } = useMarp(slide.deck ?? slide.md, { slug, shareToken });
  const s = deck?.slides[slide.index ?? 0];
  return (
    <div className={clsx("deck-slide relative w-full overflow-hidden border-line bg-surface", big ? "rounded-none" : "rounded-lg border shadow-xs group-hover:border-accent")}>
      {s && deck ? (
        <MarpSlide css={deck.css} html={s.html} dark={dark} label={`Slide ${(slide.index ?? 0) + 1}`} />
      ) : (
        <div className="grid aspect-video place-items-center text-xs text-muted">{error ?? <Spinner size={14} label="Loading the slide" />}</div>
      )}
    </div>
  );
}

/** Present mode as an overlay (share links): full screen, keys, overview, help. */
export function PresentMode({ slides, slug, start, onClose, shareToken }: { slides: Slide[]; slug: string; start: number; onClose: () => void; shareToken?: string }) {
  const dark = useIsDark();
  const text = slides[0]?.deck ?? slides.map((s) => s.md).join("\n\n---\n\n");
  const { deck, error } = useMarp(text, { slug, shareToken });
  if (!deck) {
    return (
      <div className="fixed inset-0 z-50 grid place-items-center bg-black text-sm text-white/80" role="dialog" aria-modal="true" aria-label="Present mode">
        {error ?? <Spinner size={16} label="Loading the slides" />}
        <button type="button" className="absolute top-3 right-3 rounded bg-white/10 px-3 py-1 text-white" onClick={onClose}>
          Stop
        </button>
      </div>
    );
  }
  return <AudienceView deck={deck} start={start} onExit={onClose} dark={dark} />;
}

/** Print / PDF of a slide grid: only the slides, one 16:9 slide per page. */
export const DECK_CSS = `
@media print {
  @page { size: 1280px 720px; margin: 0; }
  body * { visibility: hidden; }
  .deck-print-area, .deck-print-area * { visibility: visible; }
  .deck-print-area { position: absolute; inset: 0 auto auto 0; width: 1280px; display: block; }
  .deck-print-slide { width: 1280px; height: 720px; overflow: hidden; break-after: page; page-break-after: always; }
  .deck-print-slide .deck-slide { width: 1280px; border: 0; border-radius: 0; box-shadow: none; }
  .deck-print-slide .marp-slide { width: 1280px; }
  .deck-no-print { display: none !important; }
  * { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
}
`;
