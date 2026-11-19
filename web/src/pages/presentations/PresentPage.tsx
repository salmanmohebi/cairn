/**
 * Present mode as its own page (SPEC-V2 P.2): /p/:slug/presentations/:name/present
 *
 * - default: the audience view (full screen slides, keys, overview, black screen, URL hash #7)
 * - ?view=presenter: the presenter view (current + next slide, notes, timer, clock), synced with
 *   the audience window by BroadcastChannel (same browser, no server)
 * - ?print=slides: all slides, one 16:9 slide per page, then the print dialog (save as PDF)
 * - ?print=handout: A4 pages with two slides and their notes each
 */
import { Printer } from "lucide-react";
import { useEffect, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";
import { useRawFile } from "@/api/files";
import { useDeckInfo } from "@/api/status";
import { Button, Spinner } from "@/components";
import { deckTitle, frontValue } from "./deckText";
import { useMarp, type MarpDeck } from "./marp";
import { MarpSlide } from "./MarpSlide";
import { AudienceView, PresenterView } from "./present";
import { useDark } from "./useDark";

export default function PresentPage() {
  const { slug = "", name = "" } = useParams();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const dark = useDark();
  const path = `presentations/${name}.md`;
  const { data: file, error } = useRawFile(slug, path);
  const info = useDeckInfo(slug, name);
  const ready = !!file && !info.isLoading;
  const { deck, error: renderError } = useMarp(ready ? file.content : undefined, { slug, images: info.data?.images });
  const view = params.get("view");
  const print = params.get("print");
  const back = `/p/${slug}/presentations/${encodeURIComponent(name)}`;
  const channel = `cairn-deck-${slug}-${name}`;
  const title = file ? deckTitle(file.content, name) : name;
  const duration = info.data?.duration ?? (file ? Number(frontValue(file.content, "duration")) || null : null);

  const exit = () => {
    if (view === "presenter" && window.opener) window.close();
    else navigate(back);
  };

  if (error || renderError) {
    return (
      <div className="grid min-h-screen place-items-center bg-bg p-6 text-center text-sm text-fg">
        <div>
          <p className="mb-3">{renderError ?? "This presentation was not found, or you cannot see it."}</p>
          <Button onClick={() => navigate(back)}>Back to the deck</Button>
        </div>
      </div>
    );
  }
  if (!deck) {
    return (
      <div className="grid min-h-screen place-items-center bg-black text-white/80">
        <Spinner label="Loading the slides" />
      </div>
    );
  }
  if (print === "slides" || print === "handout") return <PrintView deck={deck} title={title} handout={print === "handout"} />;
  if (view === "presenter") {
    return <PresenterView deck={deck} start={Number(window.location.hash.slice(1)) - 1 || 0} onExit={exit} channel={channel} dark={dark} duration={duration} title={title} audienceUrl={`${back}/present`} />;
  }
  return <AudienceView deck={deck} onExit={exit} channel={channel} presenterUrl={`${back}/present?view=presenter`} hash dark={dark} duration={duration} title={title} />;
}

/** Print / PDF: one slide per page (`@page` = the slide size), or a handout with notes. */
function PrintView({ deck, title, handout }: { deck: MarpDeck; title: string; handout: boolean }) {
  const [printed, setPrinted] = useState(false);
  useEffect(() => {
    document.title = title;
    let live = true;
    const go = async () => {
      try {
        await document.fonts?.ready;
      } catch {
        /* ignore */
      }
      // give images a moment to load (they are in the shadow roots)
      await new Promise((r) => window.setTimeout(r, 800));
      if (live && !printed) {
        setPrinted(true);
        window.print();
      }
    };
    void go();
    return () => {
      live = false;
    };
  }, [title, printed]);

  const w = Math.round(deck.width);
  const h = Math.round(deck.height);
  const css = handout
    ? `@page { size: A4 portrait; margin: 14mm; }
       html, body { background: #fff !important; }
       .print-sheet { width: 100%; }
       .print-item { break-inside: avoid; page-break-inside: avoid; margin-bottom: 8mm; }
       .print-item:nth-child(2n) { break-after: page; page-break-after: always; }
       .print-slide { width: 100%; border: 1px solid #ccc; }
       * { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
       @media print { .no-print { display: none !important; } }`
    : `@page { size: ${w}px ${h}px; margin: 0; }
       html, body { margin: 0; padding: 0; background: #fff !important; }
       .print-item { width: ${w}px; height: ${h}px; overflow: hidden; break-after: page; page-break-after: always; }
       .print-slide { width: ${w}px; }
       * { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
       @media screen { .print-item { margin: 0 auto 24px; box-shadow: 0 1px 4px rgba(0,0,0,.2); } body { background: #eee !important; } }
       @media print { .no-print { display: none !important; } }`;
  return (
    <div className="print-sheet bg-white text-black">
      <style>{css}</style>
      <div className="no-print sticky top-0 z-10 flex flex-wrap items-center gap-3 border-b border-black/10 bg-white px-4 py-2 text-sm">
        <span className="font-medium">{title}</span>
        <span className="text-black/60">{handout ? "Handout: slides with notes, A4." : "One slide per page."} For a PDF, pick “Save as PDF” in the print dialog. Best in Chrome or Edge; turn on “Background graphics”.</span>
        <Button size="sm" icon={<Printer size={14} />} className="ml-auto" onClick={() => window.print()}>
          Print again
        </Button>
      </div>
      <div className={handout ? "mx-auto max-w-[180mm] p-4" : ""}>
        {deck.slides.map((s, i) => (
          <div key={i} className="print-item">
            <MarpSlide css={deck.css} html={s.html} className="print-slide" label={`Slide ${i + 1}`} />
            {handout && (
              <div className="mt-2 text-[11pt] leading-snug whitespace-pre-wrap">
                <span className="font-semibold">Slide {i + 1}. </span>
                {s.notes || <span className="text-black/50">No notes.</span>}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
