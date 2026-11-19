import { Pin, PinOff, Presentation } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link } from "react-router";
import { useCanWrite } from "@/api/core";
import { PIN_TYPES, SLIDE_TYPES, useAddSlide, useDecks, useMakeDeck, usePin, useStatus, type ProjectStatus } from "@/api/status";
import { Button } from "../Button";
import { ErrorBox } from "../ErrorBox";
import { Input } from "../Input";
import { Modal } from "../Modal";
import { Spinner } from "../Spinner";
import type { EntitySlotProps } from "./types";

const NEW = "__new__";

/** Is this item pinned on the Status page? */
function isPinned(st: ProjectStatus | undefined, type: string, id: string): boolean {
  if (!st) return false;
  const lists = [st.data.items, st.results.items, st.decisions.items, st.models.pinned];
  return lists.some((l) => l.some((x) => x.pinned && x.type === type && x.id === id));
}

/**
 * Slot (module P): header action "Add to presentation" on results, runs, datasets, decisions and
 * chapters. Appends a slide made from the item to a deck (or a new deck). For datasets, runs,
 * results and decisions the same dialog can pin the item to the Status page (status.md).
 * Editors only.
 */
export function PresentationButton({ projectSlug, targetType, targetId }: EntitySlotProps) {
  const canWrite = useCanWrite(projectSlug);
  const [open, setOpen] = useState(false);
  if (!canWrite || !SLIDE_TYPES.has(targetType)) return null;
  return (
    <>
      <Button size="sm" icon={<Presentation size={14} />} onClick={() => setOpen(true)} title="Add a slide about this item to a presentation, or pin it to the Status page">
        Add to presentation
      </Button>
      {open && <PresentationModal projectSlug={projectSlug} targetType={targetType} targetId={targetId} onClose={() => setOpen(false)} />}
    </>
  );
}

function PresentationModal({ projectSlug, targetType, targetId, onClose }: EntitySlotProps & { onClose: () => void }) {
  const decks = useDecks(projectSlug);
  const add = useAddSlide(projectSlug);
  const make = useMakeDeck(projectSlug);
  const pinnable = targetType in PIN_TYPES;
  const status = useStatus(projectSlug, pinnable);
  const pin = usePin(projectSlug);
  const [choice, setChoice] = useState<string>("");
  const [title, setTitle] = useState("");
  const [done, setDone] = useState<{ title: string; url: string } | null>(null);
  const ref = `${targetType}:${targetId}`;
  const list = decks.data ?? [];
  const deck = choice || list[0]?.path || NEW;
  const pinned = isPinned(status.data, targetType, targetId);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (deck === NEW) make.mutate({ title: title.trim(), source: "refs", refs: [ref] }, { onSuccess: (d) => setDone({ title: d.title, url: d.url }) });
    else add.mutate({ deck, ref }, { onSuccess: (d) => setDone({ title: d.title, url: d.url }) });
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
          </Link>
          . Change its text in the deck file.
        </p>
      ) : (
        <form id="add-slide-form" onSubmit={submit} className="space-y-3">
          <p className="text-sm text-muted">Cairn adds one slide at the end of the deck, with the title, the main text, the figure or the numbers of this item.</p>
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
          <ErrorBox error={add.error ?? make.error ?? decks.error} />
        </form>
      )}
      {pinnable && (
        <div className="mt-5 flex flex-wrap items-center gap-2 border-t border-line pt-4">
          <span className="min-w-0 flex-1 text-sm text-muted">{pinned ? "Pinned to the Status page." : "Pin it to show it first on the Status page."}</span>
          <Button
            size="sm"
            icon={pinned ? <PinOff size={14} /> : <Pin size={14} />}
            loading={status.isLoading || pin.isPending}
            onClick={() => pin.mutate({ ref, pinned: !pinned })}
          >
            {pinned ? "Unpin" : "Pin to Status"}
          </Button>
          <ErrorBox error={pin.error} />
        </div>
      )}
    </Modal>
  );
}
