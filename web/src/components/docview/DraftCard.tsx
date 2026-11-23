/**
 * The card for a new margin comment or a suggested edit on the selected text.
 */
import clsx from "clsx";
import { ArrowRight, MessageSquarePlus, PenLine, Quote } from "lucide-react";
import { forwardRef, useState, type CSSProperties } from "react";
import { errorMessage } from "@/api/client";
import { Button } from "../Button";
import type { Anchor } from "./anchors";
import { useAddDocComment, type DocComment } from "./api";
import { CommentInput, GuestName, readGuestName, saveGuestName } from "./CommentCard";

export type Draft = { anchor: Anchor; mode: "comment" | "suggest" };

export type DraftCardProps = {
  projectSlug: string;
  targetType: string;
  targetId: string;
  shareToken?: string;
  guest: boolean;
  draft: Draft;
  onDone: (created?: DocComment) => void;
  onMode: (mode: Draft["mode"]) => void;
  /** may suggest edits (members who can comment; not guests) */
  canSuggest: boolean;
  style?: CSSProperties;
  className?: string;
  /** "note" in Lite mode, "comment" otherwise (labels only) */
  noun?: "comment" | "note";
};

export const DraftCard = forwardRef<HTMLDivElement, DraftCardProps>(function DraftCard(
  { projectSlug, targetType, targetId, shareToken, guest, draft, onDone, onMode, canSuggest, style, className, noun = "comment" },
  ref,
) {
  const [text, setText] = useState("");
  const [replacement, setReplacement] = useState(draft.anchor.quote);
  const [name, setName] = useState(readGuestName);
  const add = useAddDocComment(projectSlug, targetType, targetId, shareToken);
  const suggest = draft.mode === "suggest";
  const changed = replacement !== draft.anchor.quote;
  const ok = suggest ? changed : !!text.trim() && (!guest || !!name.trim());

  const submit = () => {
    if (!ok || add.isPending) return;
    if (guest) saveGuestName(name.trim());
    add.mutate(
      {
        body: text,
        anchor: draft.anchor,
        ...(suggest ? { suggestion: replacement } : {}),
        ...(guest ? { guest_name: name.trim() } : {}),
      },
      { onSuccess: (c) => onDone(c) },
    );
  };

  return (
    <div
      ref={ref}
      style={style}
      className={clsx("docview-card rounded-lg border border-accent bg-surface p-3 text-sm shadow-md ring-2 ring-accent/20", className)}
      onClick={(e) => e.stopPropagation()}
      role="dialog"
      aria-label={suggest ? "Suggest an edit" : noun === "note" ? "New note" : "New comment"}
    >
      {canSuggest && (
        <div role="tablist" aria-label="Kind" className="mb-2 flex rounded-md border border-line bg-subtle p-0.5 text-xs">
          {(
            [
              ["comment", noun === "note" ? "Note" : "Comment", <MessageSquarePlus key="c" size={13} aria-hidden />],
              ["suggest", "Suggest edit", <PenLine key="s" size={13} aria-hidden />],
            ] as const
          ).map(([id, label, icon]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={draft.mode === id}
              onClick={() => onMode(id)}
              className={clsx("inline-flex flex-1 items-center justify-center gap-1 rounded px-2 py-1", draft.mode === id ? "bg-surface font-medium text-fg shadow-sm" : "text-muted hover:text-fg")}
            >
              {icon}
              {label}
            </button>
          ))}
        </div>
      )}
      <div className="mb-2 flex items-start gap-1.5 rounded border-l-2 border-accent bg-accent-soft/50 px-2 py-1 text-xs">
        <Quote size={12} className="mt-0.5 shrink-0 text-accent" aria-hidden />
        <span className="line-clamp-3 min-w-0 break-words italic">{draft.anchor.quote}</span>
      </div>
      {suggest ? (
        <div className="space-y-1.5">
          <label className="block text-xs font-medium text-muted">
            Replace with
            <textarea
              value={replacement}
              onChange={(e) => setReplacement(e.target.value)}
              rows={Math.min(6, Math.max(2, Math.ceil(replacement.length / 40)))}
              autoFocus
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                  e.preventDefault();
                  submit();
                }
                if (e.key === "Escape") onDone();
              }}
              className="mt-1 block w-full resize-y rounded-md border border-line bg-surface px-2.5 py-1.5 text-sm text-fg focus:border-accent focus:outline-none"
            />
          </label>
          {changed && (
            <p className="text-xs break-words">
              <del className="rounded bg-danger-soft px-0.5 text-danger">{draft.anchor.quote}</del>
              <ArrowRight size={12} className="mx-1 inline text-muted" aria-label="becomes" />
              {replacement ? <ins className="rounded bg-ok-soft px-0.5 text-ok no-underline">{replacement}</ins> : <span className="text-muted italic">(delete)</span>}
            </p>
          )}
          <CommentInput projectSlug={projectSlug} guest={guest} value={text} onChange={setText} onSubmit={submit} onCancel={() => onDone()} placeholder="Why? (optional)" label="Reason for the edit" rows={2} />
        </div>
      ) : (
        <div className="space-y-1.5">
          {guest && <GuestName value={name} onChange={setName} />}
          <CommentInput
            projectSlug={projectSlug}
            guest={guest}
            value={text}
            onChange={setText}
            onSubmit={submit}
            onCancel={() => onDone()}
            placeholder={guest ? `Write a ${noun}…` : noun === "note" ? "Write a note… @mention people, [[link]] things." : "Comment… @mention people, [[link]] things."}
            label={noun === "note" ? "New note" : "New comment"}
            rows={3}
            autoFocus
          />
        </div>
      )}
      {add.error && <p className="mt-1.5 text-xs text-danger">{errorMessage(add.error)}</p>}
      <div className="mt-2 flex items-center justify-end gap-1.5">
        <span className="mr-auto hidden text-meta text-muted sm:inline">Ctrl/⌘ + Enter</span>
        <Button size="sm" variant="ghost" onClick={() => onDone()}>
          Cancel
        </Button>
        <Button size="sm" variant="primary" loading={add.isPending} disabled={!ok} onClick={submit}>
          {suggest ? "Suggest" : noun === "note" ? "Add note" : "Comment"}
        </Button>
      </div>
    </div>
  );
});
