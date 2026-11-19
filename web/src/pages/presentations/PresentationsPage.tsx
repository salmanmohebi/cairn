/**
 * Docs › Presentations (SPEC-V2 P.2): the decks of the project, newest first. A deck is a Marp
 * Markdown file in presentations/ (readable and editable in any editor). Make a draft from the
 * Status page or an empty one, then add slides from items ("Add to presentation" on an item page).
 */
import { FileText, Plus, Presentation } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useDecks, useMakeDeck, type DeckStatus } from "@/api/status";
import { Badge, Button, EmptyState, ErrorBox, Input, Modal, PageHeader, PageSpinner, TimeAgo } from "@/components";

const STATUS: Record<DeckStatus, { label: string; tone: "neutral" | "info" | "ok" }> = {
  draft: { label: "Draft", tone: "neutral" },
  ready: { label: "Ready", tone: "info" },
  presented: { label: "Presented", tone: "ok" },
};

export default function PresentationsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const { data, isLoading, error } = useDecks(slug);
  const [open, setOpen] = useState(false);
  return (
    <div>
      <PageHeader
        title="Presentations"
        description="Slide decks as Markdown files (Marp format) in the presentations/ folder. Make a draft from the Status page, add slides from any result, run or decision, and present from the browser."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={15} />} onClick={() => setOpen(true)}>
              New presentation
            </Button>
          )
        }
      />
      <ErrorBox error={error} />
      {isLoading ? (
        <PageSpinner />
      ) : !data || data.length === 0 ? (
        <EmptyState icon={<Presentation />} title="No presentations yet">
          {canWrite ? "Make one from the Status page: Cairn writes a draft with the data, the best runs, the main results and what is open." : "Nobody has made a presentation yet."}
        </EmptyState>
      ) : (
        <ul className="divide-y divide-line rounded-lg border border-line bg-surface">
          {data.map((d) => {
            const st = STATUS[d.status ?? "draft"] ?? STATUS.draft;
            return (
              <li key={d.path} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3">
                <Presentation size={15} className="shrink-0 text-muted" aria-hidden />
                <Link to={d.url} className="min-w-0 flex-1 truncate font-medium text-fg hover:text-accent">
                  {d.title}
                </Link>
                <Badge tone={st.tone}>{st.label}</Badge>
                {d.event && <span className="hidden text-xs text-muted sm:inline">{d.event}</span>}
                <span className="text-xs text-muted">{d.slides === 1 ? "1 slide" : `${d.slides} slides`}</span>
                {d.updated && (
                  <span className="hidden text-xs text-muted md:inline">
                    changed <TimeAgo date={d.updated} />
                  </span>
                )}
                <Link to={`/p/${slug}/files/${d.path}`} className="inline-flex items-center gap-1 text-xs text-muted hover:text-fg" title="Open the Markdown file">
                  <FileText size={12} aria-hidden /> <span className="hidden lg:inline">{d.path}</span>
                  <span className="lg:hidden">File</span>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
      <NewDeckModal slug={slug} open={open} onClose={() => setOpen(false)} />
    </div>
  );
}

export function NewDeckModal({ slug, open, onClose, fromStatus = true }: { slug: string; open: boolean; onClose: () => void; fromStatus?: boolean }) {
  const make = useMakeDeck(slug);
  const navigate = useNavigate();
  const [title, setTitle] = useState("");
  const [event, setEvent] = useState("");
  const [minutes, setMinutes] = useState("15");
  const [source, setSource] = useState<"status" | "empty">(fromStatus ? "status" : "empty");
  const close = () => {
    make.reset();
    onClose();
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const duration = Number(minutes);
    make.mutate(
      { title: title.trim(), source, event: event.trim(), duration: duration >= 1 && duration <= 600 ? Math.round(duration) : undefined },
      {
        onSuccess: (d) => {
          setTitle("");
          setEvent("");
          close();
          navigate(d.url);
        },
      },
    );
  };
  return (
    <Modal
      open={open}
      onClose={close}
      title="New presentation"
      footer={
        <>
          <Button onClick={close}>Cancel</Button>
          <Button type="submit" form="new-deck-form" variant="primary" loading={make.isPending} disabled={!title.trim()}>
            Make the deck
          </Button>
        </>
      }
    >
      <form id="new-deck-form" onSubmit={submit} className="space-y-4">
        <Input label="Title" required autoFocus maxLength={200} placeholder="Where we stand, 12 May" value={title} onChange={(e) => setTitle(e.target.value)} />
        <div className="grid gap-3 sm:grid-cols-[1fr_8rem]">
          <Input label="For (optional)" maxLength={200} placeholder="Group meeting" value={event} onChange={(e) => setEvent(e.target.value)} />
          <Input label="Minutes" type="number" min={1} max={600} value={minutes} onChange={(e) => setMinutes(e.target.value)} />
        </div>
        <fieldset className="space-y-2">
          <legend className="mb-1 text-sm font-medium text-fg">Start from</legend>
          <label className="flex items-start gap-2 text-sm text-fg">
            <input type="radio" name="deck-source" className="mt-0.5 accent-[var(--color-accent)]" checked={source === "status"} onChange={() => setSource("status")} />
            <span>
              The Status page
              <span className="block text-xs text-muted">About 10 slides: goal, TL;DR, data now, models, one slide per main result, decisions, where we need input, next steps, and backup slides.</span>
            </span>
          </label>
          <label className="flex items-start gap-2 text-sm text-fg">
            <input type="radio" name="deck-source" className="mt-0.5 accent-[var(--color-accent)]" checked={source === "empty"} onChange={() => setSource("empty")} />
            <span>
              A title slide only
              <span className="block text-xs text-muted">Then add slides from items with "Add to presentation", or write them.</span>
            </span>
          </label>
        </fieldset>
        <ErrorBox error={make.error} />
      </form>
    </Modal>
  );
}
