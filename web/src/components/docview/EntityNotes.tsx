/**
 * Cairn Lite: the notes of an item as a plain list, for pages that have no DocumentView listing
 * the page notes (e.g. a page with no main text, or while its edit form is open). It shows the
 * notes on the whole page, and the notes on a passage (with the quoted text) whose text no
 * document view on screen shows. Same comments as everywhere.
 *
 *   <EntityNotes projectSlug={slug} targetType="paper" targetId={p.id} />
 */
import { Eye, EyeOff, MessageSquarePlus, MessagesSquare } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useLocation } from "react-router";
import { useMe } from "@/api/core";
import { Button } from "../Button";
import { useDocComments, useDocContext, type DocComment } from "./api";
import { CommentCard, type Abilities } from "./CommentCard";
import { MAIN_FIELD, marginKey, useShownFields } from "./marginRegistry";
import { NoteComposer } from "./NoteComposer";

export function EntityNotes({ projectSlug, targetType, targetId }: { projectSlug: string; targetType: string; targetId: string }) {
  const { data: me } = useMe();
  const location = useLocation();
  const ctx = useDocContext(projectSlug, targetType, targetId).data;
  const q = useDocComments(projectSlug, targetType, targetId);
  const [composing, setComposing] = useState(false);
  const [showResolved, setShowResolved] = useState(false);
  const [activeId, setActiveId] = useState<string | null>(null);
  const shownFields = useShownFields(marginKey(projectSlug, targetType, targetId));
  const { roots, replies } = useMemo(() => {
    const items = (q.data?.items ?? []) as DocComment[];
    const rp = new Map<string, DocComment[]>();
    for (const c of items) if (c.parent_id) rp.set(c.parent_id, [...(rp.get(c.parent_id) ?? []), c]);
    // a note on text that a document view on screen shows is in that view's margin
    const inView = (c: DocComment) => !!c.anchor && shownFields.has(c.anchor.field ?? MAIN_FIELD);
    return { roots: items.filter((c) => !c.parent_id && !inView(c)), replies: rp };
  }, [q.data, shownFields]);
  const can: Abilities = {
    comment: !!ctx?.can_comment,
    moderate: !!ctx?.can_edit,
    accept: false,
    myUserId: me?.user?.id ?? null,
    guest: false,
  };
  const resolved = roots.filter((c) => c.resolved).length;
  const open = roots.length - resolved;
  const shown = roots.filter((c) => !c.resolved || showResolved || c.id === activeId);
  if (!roots.length && !can.comment && me?.user) return null;

  return (
    <section aria-label="Notes" className="space-y-2.5 border-t border-line pt-6">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="flex items-center gap-1.5 text-sm font-semibold text-fg">
          <MessagesSquare size={15} className="text-muted" aria-hidden />
          Notes
        </h2>
        {roots.length > 0 && <span className="text-xs text-muted">{open} open</span>}
        {resolved > 0 && (
          <button type="button" onClick={() => setShowResolved((v) => !v)} className="inline-flex items-center gap-1 rounded px-1 py-0.5 text-xs text-muted hover:bg-subtle hover:text-fg" aria-pressed={showResolved}>
            {showResolved ? <EyeOff size={12} aria-hidden /> : <Eye size={12} aria-hidden />}
            {showResolved ? "Hide" : "Show"} resolved ({resolved})
          </button>
        )}
        {can.comment && !composing && (
          <Button size="sm" variant="ghost" className="ml-auto" icon={<MessageSquarePlus size={14} />} onClick={() => setComposing(true)}>
            Add a note
          </Button>
        )}
      </div>
      {composing && (
        <NoteComposer
          projectSlug={projectSlug}
          target={{ type: targetType, id: targetId }}
          noun="note"
          onDone={(c) => {
            setComposing(false);
            if (c) setActiveId(c.id);
          }}
        />
      )}
      {shown.map((c) => (
        <CommentCard
          key={c.id}
          projectSlug={projectSlug}
          targetType={targetType}
          targetId={targetId}
          root={c}
          replies={replies.get(c.id) ?? []}
          can={can}
          active={activeId === c.id}
          showQuote
          quiet
          onActivate={setActiveId}
        />
      ))}
      {!roots.length && !composing && (
        <p className="text-sm text-muted">
          {can.comment ? (
            "No notes yet."
          ) : (
            <>
              <Link to={`/login?next=${encodeURIComponent(location.pathname + location.search)}`} className="text-accent hover:underline">
                Log in
              </Link>{" "}
              to add a note.
            </>
          )}
        </p>
      )}
    </section>
  );
}
