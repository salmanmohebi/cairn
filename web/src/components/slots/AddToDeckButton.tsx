import { Pin, PinOff, Presentation } from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router";
import { useAttachments, useCanWrite } from "@/api/core";
import { PIN_TYPES, SLIDE_TYPES, useAddSlide, useDecks, useMakeDeck, usePin, useStatus, type ProjectStatus, type StatusItem } from "@/api/status";
import { Button } from "../Button";
import { ErrorBox } from "../ErrorBox";
import { Input } from "../Input";
import { Modal } from "../Modal";
import { Select } from "../Select";
import { Spinner } from "../Spinner";
import type { MenuItem } from "../Menu";
import type { EntitySlotProps } from "./types";

const NEW = "__new__";
const SECTION_NAMES: Record<string, string> = {
  data: "Data now",
  models: "Models",
  results: "Main results",
  decisions: "Decisions in force",
  questions: "Open questions",
  next_steps: "Next steps",
  papers: "Paper status",
};

/** Is this item pinned on the Status page? */
function isPinned(st: ProjectStatus | undefined, type: string, id: string): boolean {
  if (!st) return false;
  const lists: StatusItem[][] = [st.data.items, st.results.items, st.decisions.items, st.models.pinned, st.questions.items, st.next_steps.items, st.papers.items];
  return lists.some((l) => l.some((x) => x.pinned && x.type === type && x.id === id));
}

/**
 * Slot (module P, final round): "Add to presentation" on results, runs, datasets, decisions,
 * figures, story chapters and more. Adds a slide about the item to a chosen deck (at the end or
 * after a chosen slide, with a chosen figure of the item), or starts a new deck with it. The same
 * dialog pins the item to the Status page. Editors only. EntityPageShell renders this slot.
 */
export function AddToDeckButton({ projectSlug, targetType, targetId }: EntitySlotProps) {
  const canWrite = useCanWrite(projectSlug);
  const [open, setOpen] = useState(false);
  if (!canWrite || !(SLIDE_TYPES.has(targetType) || targetType === "attachment")) return null;
  return (
    <>
      <Button size="sm" icon={<Presentation size={14} />} onClick={() => setOpen(true)} title="Add a slide about this item to a presentation, or pin it to the Status page">
        Add to presentation
      </Button>
      {open && <AddToDeckModal projectSlug={projectSlug} targetType={targetType} targetId={targetId} onClose={() => setOpen(false)} />}
    </>
  );
}

/**
 * The same action as a "…" menu item (PLAN B5: the entity header keeps one primary action; the
 * rest go into "…"). `item` is null when you cannot use it here; render `modal` somewhere.
 */
export function useAddToDeckAction({ projectSlug, targetType, targetId }: EntitySlotProps): { item: MenuItem | null; modal: ReactNode } {
  const canWrite = useCanWrite(projectSlug);
  const [open, setOpen] = useState(false);
  if (!canWrite || !(SLIDE_TYPES.has(targetType) || targetType === "attachment")) return { item: null, modal: null };
  return {
    item: { label: "Add to presentation", icon: <Presentation size={14} />, onClick: () => setOpen(true) },
    modal: open ? <AddToDeckModal projectSlug={projectSlug} targetType={targetType} targetId={targetId} onClose={() => setOpen(false)} /> : null,
  };
}

function AddToDeckModal({ projectSlug, targetType, targetId, onClose }: EntitySlotProps & { onClose: () => void }) {
  const decks = useDecks(projectSlug);
  const add = useAddSlide(projectSlug);
  const make = useMakeDeck(projectSlug);
  const section = PIN_TYPES[targetType];
  const status = useStatus(projectSlug, !!section);
  const pin = usePin(projectSlug);
  const atts = useAttachments(projectSlug, targetType === "attachment" ? "" : targetType, targetType === "attachment" ? "" : targetId);
  const images = (atts.data?.items ?? []).filter((a) => a.content_type.startsWith("image/"));
  const [choice, setChoice] = useState<string>("");
  const [title, setTitle] = useState("");
  const [after, setAfter] = useState<string>("end");
  const [figure, setFigure] = useState<string>("");
  const [done, setDone] = useState<{ title: string; url: string; slides: number } | null>(null);
  const ref = `${targetType}:${targetId}`;
  const list = decks.data ?? [];
  const deck = choice || list[0]?.path || NEW;
  const current = list.find((d) => d.path === deck);
  const pinned = isPinned(status.data, targetType, targetId);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const fig = figure || undefined;
    const finish = (x: { title: string; url: string; slides: number }) => setDone({ title: x.title, url: x.url, slides: x.slides });
    if (deck === NEW && !fig) {
      make.mutate({ title: title.trim(), source: "refs", refs: [ref] }, { onSuccess: finish });
    } else if (deck === NEW) {
      make.mutate({ title: title.trim(), source: "empty" }, { onSuccess: (d) => add.mutate({ deck: d.path, ref, figure: fig }, { onSuccess: (x) => setDone({ title: x.title, url: x.url, slides: x.slides }) }) });
    } else {
      add.mutate({ deck, ref, figure: fig, after: after === "end" ? undefined : Number(after) }, { onSuccess: (x) => setDone({ title: x.title, url: x.url, slides: x.slides }) });
    }
  };
  const busy = add.isPending || make.isPending;
  return (
    <Modal
      open
      onClose={onClose}
      title="Add to presentation"
      footer={
        done ? (
          <Button variant="primary" onClick={onClose}>
            Done
          </Button>
        ) : (
          <>
            <Button onClick={onClose}>Cancel</Button>
            <Button type="submit" form="add-slide-form" variant="primary" loading={busy} disabled={decks.isLoading || (deck === NEW && !title.trim())}>
              Add slide
            </Button>
          </>
        )
      }
    >
      {done ? (
        <p className="text-sm text-fg">
          Added a slide to{" "}
          <Link to={done.url} className="font-medium text-accent hover:underline">
            {done.title}
          </Link>{" "}
          (now {done.slides} slides). Open the deck to change the text or the order.
        </p>
      ) : (
        <form id="add-slide-form" onSubmit={submit} className="space-y-4">
          <p className="text-sm text-muted">Cairn adds one slide with the title, the main text, the figure or the numbers of this item. Generated parts are refreshed from the data later, if nobody edited them.</p>
          {decks.isLoading ? (
            <Spinner size={14} label="Loading" />
          ) : (
            <fieldset className="space-y-1.5">
              <legend className="mb-1 text-sm font-medium text-fg">Deck</legend>
              {list.map((d) => (
                <label key={d.path} className="flex items-center gap-2 text-sm text-fg">
                  <input type="radio" name="deck" className="accent-[var(--color-accent)]" checked={deck === d.path} onChange={() => setChoice(d.path)} />
                  <span className="min-w-0 flex-1 truncate">{d.title}</span>
                  <span className="text-xs text-muted">{d.slides} slides</span>
                </label>
              ))}
              <label className="flex items-center gap-2 text-sm text-fg">
                <input type="radio" name="deck" className="accent-[var(--color-accent)]" checked={deck === NEW} onChange={() => setChoice(NEW)} />
                New presentation
              </label>
              {deck === NEW && <Input aria-label="Title of the new presentation" placeholder="Title" maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} />}
            </fieldset>
          )}
          {deck !== NEW && current && current.slides > 0 && (
            <Select
              label="Where"
              value={after}
              onChange={(e) => setAfter(e.target.value)}
              options={[{ value: "end", label: "At the end" }, ...Array.from({ length: current.slides }, (_v, i) => ({ value: String(i + 1), label: `After slide ${i + 1}` }))]}
            />
          )}
          {images.length > 0 && (
            <fieldset>
              <legend className="mb-1 text-sm font-medium text-fg">Figure</legend>
              <div className="flex flex-wrap gap-2">
                <label className="flex cursor-pointer items-center gap-1.5 rounded-md border border-line px-2 py-1 text-xs text-fg has-[:checked]:border-accent">
                  <input type="radio" name="figure" className="accent-[var(--color-accent)]" checked={figure === ""} onChange={() => setFigure("")} />
                  {targetType === "finding" ? "The first figure" : "No figure"}
                </label>
                {images.slice(0, 8).map((a) => (
                  <label key={a.id} className="flex cursor-pointer items-center gap-1.5 rounded-md border border-line p-1 text-xs text-fg has-[:checked]:border-accent" title={a.caption || a.filename}>
                    <input type="radio" name="figure" className="sr-only" checked={figure === a.id} onChange={() => setFigure(a.id)} />
                    <img src={a.url} alt={a.caption || a.filename} className="h-12 w-16 rounded object-cover" loading="lazy" />
                  </label>
                ))}
              </div>
            </fieldset>
          )}
          <ErrorBox error={add.error ?? make.error ?? decks.error} />
        </form>
      )}
      {section && (
        <div className="mt-5 flex flex-wrap items-center gap-2 border-t border-line pt-4">
          <span className="min-w-0 flex-1 text-sm text-muted">{pinned ? `Pinned to the Status page (${SECTION_NAMES[section]}).` : `Pin it to show it first on the Status page (${SECTION_NAMES[section]}).`}</span>
          <Button size="sm" icon={pinned ? <PinOff size={14} /> : <Pin size={14} />} loading={status.isLoading || pin.isPending} onClick={() => pin.mutate({ ref, pinned: !pinned })}>
            {pinned ? "Unpin" : "Pin to Status"}
          </Button>
          <ErrorBox error={pin.error} />
        </div>
      )}
    </Modal>
  );
}
