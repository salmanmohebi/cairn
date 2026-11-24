/**
 * The small toolbar shown above selected text: Comment (Lite: "Add note"), Suggest edit, Copy link to here.
 */
import { Check, Link2, MessageSquarePlus, PenLine } from "lucide-react";
import { useState } from "react";

export type ToolbarProps = {
  top: number;
  left: number;
  canComment: boolean;
  canSuggest: boolean;
  onComment: () => void;
  onSuggest: () => void;
  onCopyLink: () => Promise<void> | void;
  /** "note" in Lite mode ("Add note"), "comment" otherwise */
  noun?: "comment" | "note";
};

export function SelectionToolbar({ top, left, canComment, canSuggest, onComment, onSuggest, onCopyLink, noun = "comment" }: ToolbarProps) {
  const [copied, setCopied] = useState(false);
  const btn = "inline-flex items-center gap-1.5 rounded px-2 py-1.5 text-xs font-medium text-bg hover:bg-white/15 focus-visible:outline-2";
  return (
    <div
      role="toolbar"
      aria-label="Selected text"
      className="docview-noprint absolute z-30 flex -translate-x-1/2 -translate-y-full items-center gap-0.5 rounded-lg bg-fg p-0.5 shadow-lg"
      style={{ top, left }}
      onMouseDown={(e) => e.preventDefault()}
    >
      {canComment && (
        <button type="button" className={btn} onClick={onComment}>
          <MessageSquarePlus size={14} aria-hidden /> {noun === "note" ? "Add a note" : "Comment"}
        </button>
      )}
      {canSuggest && (
        <button type="button" className={btn} onClick={onSuggest}>
          <PenLine size={14} aria-hidden /> Suggest edit
        </button>
      )}
      <button
        type="button"
        className={btn}
        onClick={async () => {
          await onCopyLink();
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1400);
        }}
      >
        {copied ? <Check size={14} aria-hidden /> : <Link2 size={14} aria-hidden />}
        {copied ? "Copied" : "Copy link to here"}
      </button>
    </div>
  );
}
