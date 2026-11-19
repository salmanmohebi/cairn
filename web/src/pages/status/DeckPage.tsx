/**
 * One presentation (SPEC-V2 P.2): presentations/<name>.md, a Marp Markdown deck. The page shows
 * the slides, and has Present mode (full screen, arrow keys or space, slide counter, speaker
 * notes with N), Print / PDF (one 16:9 slide per page) and Download .md. The text is edited in
 * the file itself (All files, or any editor); Cairn keeps the file as it is.
 * Editors also get "Refresh from data" (P.2): a dry run lists the generated data blocks and a diff;
 * blocks a person edited are kept unless ticked "take new"; the real refresh is one file write.
 */
import clsx from "clsx";
import { Download, FileText, Play, Printer, RefreshCw, StickyNote } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useParams } from "react-router";
import { errorMessage } from "@/api/client";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useRawFile } from "@/api/files";
import { useRefreshDeck, type BlockChange, type RefreshResult } from "@/api/status";
import { Badge, Button, ButtonLink, EmptyState, ErrorBox, Modal, PageHeader, PageSpinner, type BadgeTone } from "@/components";
import { DECK_CSS, PresentMode, SlideFrame, deckSlides } from "./deck";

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
  const slides = useMemo(() => (file ? deckSlides(file.content) : []), [file]);
  const [presenting, setPresenting] = useState<number | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const canWrite = useCanWrite(slug);
  const hasBlocks = !!file && /^\[\/\/\]: # \(cairn:data /m.test(file.content);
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
            {canWrite && file.editable && hasBlocks && (
              <Button icon={<RefreshCw size={15} />} onClick={() => setRefreshing(true)} title="Update the generated tables and lists with the current data">
                Refresh from data
              </Button>
            )}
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
      <style>{DECK_CSS}</style>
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
      {refreshing && <RefreshModal slug={slug} deck={path} onClose={() => setRefreshing(false)} />}
      {presenting !== null && <PresentMode slides={slides} slug={slug} start={presenting} onClose={() => setPresenting(null)} />}
    </div>
  );
}

const BLOCK_STATUS: Record<BlockChange["status"], { label: string; tone: BadgeTone; help: string }> = {
  same: { label: "No change", tone: "neutral", help: "The data has not changed." },
  update: { label: "Will update", tone: "info", help: "New data. Nobody edited this block, so it is replaced." },
  edited: { label: "Edited by a person", tone: "warn", help: "Someone changed this block. It is kept unless you tick “Take new”." },
  take: { label: "Take new", tone: "accent", help: "Edited, but the new data replaces your text." },
  gone: { label: "No data now", tone: "neutral", help: "The item or section has no data now. The block is kept." },
};

/** A readable name for a block key ("models", "item:run:<id>"). */
function blockName(key: string): string {
  const names: Record<string, string> = { data: "Data now", models: "Models", decisions: "Decisions", questions: "Open questions", next: "Next steps" };
  if (names[key]) return names[key];
  const m = key.match(/^item:([a-z_]+):/);
  return m ? `${m[1] === "finding" ? "Result" : m[1][0].toUpperCase() + m[1].slice(1)} slide` : key;
}

/** "Refresh from data": dry run first, then write with the ticked edited blocks in `take`. */
function RefreshModal({ slug, deck, onClose }: { slug: string; deck: string; onClose: () => void }) {
  const refresh = useRefreshDeck(slug);
  const [preview, setPreview] = useState<RefreshResult | null>(null);
  const [take, setTake] = useState<string[]>([]);
  const [done, setDone] = useState<RefreshResult | null>(null);
  const { mutate } = refresh;

  const runDry = useCallback(
    (keys: string[]) => mutate({ deck, dry_run: true, take: keys }, { onSuccess: (r) => setPreview(r) }),
    [deck, mutate],
  );
  useEffect(() => runDry([]), [runDry]);

  const toggle = (key: string) => {
    const next = take.includes(key) ? take.filter((k) => k !== key) : [...take, key];
    setTake(next);
    runDry(next);
  };
  const changes = preview ? preview.blocks.filter((b) => b.status === "update" || b.status === "take").length : 0;
  const write = () => mutate({ deck, dry_run: false, take }, { onSuccess: (r) => setDone(r) });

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
        <p className="text-sm text-fg">{done.written ? "The deck was updated. The change is one edit in the file history." : "Nothing changed."}</p>
      ) : (
        <div className="space-y-4 text-sm">
          <p className="text-muted">
            Tables and lists that Cairn made are updated with the current data. Text outside these blocks, speaker notes and the slide order are never changed. Nothing is written until you click Update.
          </p>
          {refresh.error && <p className="text-danger">{errorMessage(refresh.error)}</p>}
          {!preview ? (
            <p className="text-muted">Checking the data…</p>
          ) : preview.blocks.length === 0 ? (
            <p className="text-muted">This deck has no generated data blocks.</p>
          ) : (
            <ul className="divide-y divide-line rounded-lg border border-line">
              {preview.blocks.map((b, i) => {
                const st = BLOCK_STATUS[b.status];
                const canTake = b.status === "edited" || b.status === "take";
                return (
                  <li key={`${b.key}-${i}`} className="flex flex-wrap items-center gap-2 px-3 py-2">
                    <span className="font-medium text-fg">{blockName(b.key)}</span>
                    <Badge tone={st.tone} title={st.help}>
                      {st.label}
                    </Badge>
                    {canTake && (
                      <label className="ml-auto inline-flex items-center gap-1.5 text-xs text-muted">
                        <input type="checkbox" className="accent-[var(--color-accent)]" checked={take.includes(b.key)} onChange={() => toggle(b.key)} disabled={refresh.isPending} />
                        Take new (replace the edited text)
                      </label>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
          {preview && (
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
            "whitespace-pre-wrap break-words",
            line.startsWith("+") && !line.startsWith("+++") && "bg-ok-soft text-ok",
            line.startsWith("-") && !line.startsWith("---") && "bg-danger-soft text-danger",
            line.startsWith("@@") && "text-info",
          )}
        >
          {line || "\u00a0"}
        </div>
      ))}
    </pre>
  );
}
