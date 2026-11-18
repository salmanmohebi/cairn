/**
 * Slot (module O): doc templates on the Docs page ("New doc from template").
 * `onPick` gets the chosen template (title + Markdown body); the Docs page creates the doc.
 */
import clsx from "clsx";
import { BookOpenCheck, ClipboardList, FileStack, FlaskConical, MessageSquareReply, NotebookPen, ScrollText, Users } from "lucide-react";
import { useState, type ReactNode } from "react";
import { errorMessage } from "@/api/client";
import { fetchDocTemplate, useDocTemplates } from "@/api/extras";
import { Button } from "../Button";
import { ErrorBox } from "../ErrorBox";
import { Modal } from "../Modal";
import { Spinner } from "../Spinner";

export type DocTemplatePick = { title: string; body: string; kind?: string };

const ICONS: Record<string, ReactNode> = {
  "meeting-notes": <Users size={18} />,
  "experiment-report": <FlaskConical size={18} />,
  "paper-draft": <ScrollText size={18} />,
  rebuttal: <MessageSquareReply size={18} />,
  "dataset-card": <ClipboardList size={18} />,
  "onboarding-guide": <BookOpenCheck size={18} />,
};

export function TemplatePicker({ projectSlug, onPick }: { projectSlug: string; onPick: (template: DocTemplatePick) => void }) {
  const [open, setOpen] = useState(false);
  const { data, isLoading, error } = useDocTemplates(open);
  const [loadingId, setLoadingId] = useState<string | null>(null);
  const [pickError, setPickError] = useState<string | null>(null);

  const pick = async (id: string) => {
    setLoadingId(id);
    setPickError(null);
    try {
      const t = await fetchDocTemplate(id, projectSlug);
      onPick({ title: t.doc_title, body: t.body ?? "", kind: t.kind });
      setOpen(false);
    } catch (e) {
      setPickError(errorMessage(e));
    } finally {
      setLoadingId(null);
    }
  };

  return (
    <>
      <Button icon={<FileStack size={16} />} onClick={() => setOpen(true)}>
        From template
      </Button>
      <Modal open={open} onClose={() => setOpen(false)} title="New doc from a template" size="lg">
        <p className="mb-4 text-sm text-muted">Start with a ready structure. You can change everything after.</p>
        {error ? (
          <ErrorBox error={error} />
        ) : isLoading || !data ? (
          <div className="flex justify-center py-8">
            <Spinner label="Loading templates" />
          </div>
        ) : (
          <ul className="grid gap-2 sm:grid-cols-2">
            {data.map((t) => (
              <li key={t.id}>
                <button
                  type="button"
                  disabled={loadingId !== null}
                  onClick={() => pick(t.id)}
                  className={clsx(
                    "flex h-full w-full items-start gap-3 rounded-lg border border-line bg-surface p-3 text-left transition hover:border-accent hover:bg-accent-soft/30 disabled:opacity-60",
                    loadingId === t.id && "border-accent",
                  )}
                >
                  <span className="mt-0.5 shrink-0 text-accent">{loadingId === t.id ? <Spinner size={18} /> : (ICONS[t.id] ?? <NotebookPen size={18} />)}</span>
                  <span className="min-w-0">
                    <span className="block font-medium text-fg">{t.title}</span>
                    <span className="block text-sm text-muted">{t.description}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
        <ErrorBox error={pickError} className="mt-3" />
      </Modal>
    </>
  );
}
