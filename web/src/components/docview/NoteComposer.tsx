/**
 * A new note (comment) on the whole page, with no selected text: Cairn Lite's "Add a note".
 */
import { errorMessage } from "@/api/client";
import { useState } from "react";
import { Button } from "../Button";
import { useAddDocComment, type DocComment } from "./api";
import { CommentInput } from "./CommentCard";

export function NoteComposer({ projectSlug, target, noun, onDone }: { projectSlug: string; target: { type: string; id: string }; noun: "comment" | "note"; onDone: (created?: DocComment) => void }) {
  const [text, setText] = useState("");
  const add = useAddDocComment(projectSlug, target.type, target.id);
  const ok = !!text.trim();
  const submit = () => {
    if (!ok || add.isPending) return;
    add.mutate({ body: text }, { onSuccess: (c) => (setText(""), onDone(c)) });
  };
  const word = noun === "note" ? "note" : "comment";
  return (
    <div className="docview-card space-y-2 rounded-lg border border-accent bg-surface p-3 text-sm shadow-md ring-2 ring-accent/20" role="dialog" aria-label={`New ${word} on the whole page`} onClick={(e) => e.stopPropagation()}>
      <p className="text-xs text-muted">On the whole page</p>
      <CommentInput
        projectSlug={projectSlug}
        guest={false}
        value={text}
        onChange={setText}
        onSubmit={submit}
        onCancel={() => onDone()}
        placeholder={`Write a ${word}… @mention people, [[link]] things.`}
        label={`New ${word}`}
        rows={3}
        autoFocus
      />
      {add.error && <p className="text-xs text-danger">{errorMessage(add.error)}</p>}
      <div className="flex items-center justify-end gap-1.5">
        <Button size="sm" variant="ghost" onClick={() => onDone()}>
          Cancel
        </Button>
        <Button size="sm" variant="primary" loading={add.isPending} disabled={!ok} onClick={submit}>
          {noun === "note" ? "Add note" : "Comment"}
        </Button>
      </div>
    </div>
  );
}
