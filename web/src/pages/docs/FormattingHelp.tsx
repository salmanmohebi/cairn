/**
 * "Formatting help" (PLAN B4): a small button that opens a popover with the Markdown and link
 * syntax. It replaces the [[issue:12]] hints that used to sit in page descriptions and field hints.
 * Built from spans only, so it can sit inside a paragraph or a field hint.
 */
import clsx from "clsx";
import { CircleHelp } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";

const ROWS: [string, string][] = [
  ["**bold**  *italic*  `code`", "Text styles"],
  ["# Heading", "A heading (## for a smaller one)"],
  ["- item   1. item   - [ ] to do", "Lists and check boxes"],
  ["[[Doc title]]", "Link to a doc"],
  ["[[issue:12]]  [[run:name]]  [[dataset:short-name]]", "Link to any item: type, colon, number or name"],
  ["@name", "Mention a member (they get a notification)"],
  ["$x^2$   $$ … $$", "Math"],
  ["| a | b |", "A table"],
];

export function FormattingHelp({ className, label = "Formatting help" }: { className?: string; label?: string }) {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLSpanElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const id = useId();
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => !wrap.current?.contains(e.target as Node) && setOpen(false);
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      e.stopPropagation();
      setOpen(false);
      button.current?.focus();
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey, true);
    };
  }, [open]);
  return (
    <span ref={wrap} className={clsx("relative inline-block align-baseline", className)}>
      <button
        ref={button}
        type="button"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((o) => !o)}
        className="inline-flex items-center gap-1 rounded-control text-meta font-medium text-muted underline decoration-dotted underline-offset-2 hover:text-fg"
      >
        <CircleHelp size={13} aria-hidden />
        {label}
      </button>
      {open && (
        <span id={id} role="dialog" aria-label="Formatting help" className="absolute left-0 z-40 mt-1.5 block w-[min(24rem,calc(100vw-2rem))] rounded-card border border-line bg-surface p-3 text-left shadow-lg">
          <span className="mb-2 block text-sm font-semibold text-fg">Markdown and links</span>
          <span className="block divide-y divide-line">
            {ROWS.map(([code, what]) => (
              <span key={code} className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)] gap-3 py-1.5">
                <code className="font-mono text-meta break-words text-fg">{code}</code>
                <span className="text-meta text-muted">{what}</span>
              </span>
            ))}
          </span>
          <span className="mt-2 block text-meta text-muted">In editors, type [[ to search for the item to link.</span>
        </span>
      )}
    </span>
  );
}
