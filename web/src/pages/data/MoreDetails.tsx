/**
 * Form helpers (PLAN B5): the fields people rarely need go into a "More details" section that is
 * closed by default, and the form footer shows "Cancel", the main button and the
 * "Ctrl/Cmd + Enter" hint.
 */
import { ChevronRight } from "lucide-react";
import type { KeyboardEvent, ReactNode } from "react";
import { Button } from "@/components";

/** A closed-by-default section of a form. `count`: how many of its fields have a value. */
export function MoreDetails({ children, defaultOpen = false, count = 0, label = "More details" }: { children: ReactNode; defaultOpen?: boolean; count?: number; label?: string }) {
  return (
    <details className="group rounded-card border border-line" open={defaultOpen || undefined}>
      <summary className="flex cursor-pointer list-none items-center gap-1.5 rounded-card px-3 py-2 text-sm font-medium text-fg select-none hover:bg-subtle [&::-webkit-details-marker]:hidden">
        <ChevronRight size={15} className="text-muted transition-transform group-open:rotate-90" aria-hidden />
        {label}
        {count > 0 && <span className="text-meta font-normal text-muted">({count} set)</span>}
      </summary>
      <div className="space-y-4 border-t border-line px-3 pt-3 pb-4">{children}</div>
    </details>
  );
}

/** True for Ctrl+Enter / Cmd+Enter. Use in onKeyDown of a form to submit it. */
export function isSubmitShortcut(e: KeyboardEvent): boolean {
  return e.key === "Enter" && (e.metaKey || e.ctrlKey);
}

/** "Cancel" (ghost) + main button, with the keyboard hint on the left. */
export function FormFooter({ onCancel, submitLabel, onSubmit, loading, disabled }: { onCancel: () => void; submitLabel: ReactNode; onSubmit: () => void; loading?: boolean; disabled?: boolean }) {
  return (
    <div className="flex w-full items-center gap-2">
      <span className="mr-auto hidden text-meta text-muted sm:inline">
        <kbd className="font-sans">Ctrl/⌘ + Enter</kbd> to save
      </span>
      <Button variant="ghost" onClick={onCancel}>
        Cancel
      </Button>
      <Button variant="primary" onClick={onSubmit} loading={loading} disabled={disabled}>
        {submitLabel}
      </Button>
    </div>
  );
}
