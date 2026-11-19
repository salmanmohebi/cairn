import clsx from "clsx";
import { X } from "lucide-react";
import { useEffect, useId, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useFocusTrap } from "./focusTrap";

export type ModalProps = {
  open: boolean;
  onClose: () => void;
  title?: ReactNode;
  children: ReactNode;
  /** buttons at the bottom right */
  footer?: ReactNode;
  size?: "sm" | "md" | "lg" | "xl";
  /** label for screen readers when there is no visible title */
  ariaLabel?: string;
};

const widths = { sm: "max-w-sm", md: "max-w-lg", lg: "max-w-2xl", xl: "max-w-4xl" };

/**
 * A dialog (PLAN A13). While it is open: Tab and Shift+Tab stay inside it, Escape closes it,
 * the first field of the body gets the focus (or the element with `autoFocus`), not the close
 * button, and when it closes the focus goes back to the element that opened it. The dialog is
 * named by its title (`aria-labelledby`).
 */
export function Modal({ open, onClose, title, children, footer, size = "md", ariaLabel }: ModalProps) {
  const panel = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const titleId = useId();
  useFocusTrap(panel, open, { onEscape: onClose, bodyRef: body });
  useEffect(() => {
    if (!open) return;
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prev;
    };
  }, [open]);
  if (!open) return null;
  return createPortal(
    <div className="fixed inset-0 z-50 flex items-end justify-center p-0 sm:items-start sm:p-4 sm:pt-[10vh]">
      <div className="absolute inset-0 bg-black/40 backdrop-blur-[1px]" onClick={onClose} aria-hidden />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={title ? titleId : undefined}
        aria-label={title ? undefined : ariaLabel}
        className={clsx("relative flex max-h-[90vh] w-full flex-col rounded-t-xl border border-line bg-surface shadow-xl outline-none sm:rounded-xl", widths[size])}
      >
        <div className="flex items-center justify-between gap-4 border-b border-line px-5 py-3">
          <h2 id={titleId} className="text-base font-semibold">
            {title}
          </h2>
          <button type="button" onClick={onClose} className="rounded p-1 text-muted hover:bg-subtle hover:text-fg" aria-label="Close">
            <X size={18} aria-hidden />
          </button>
        </div>
        <div ref={body} className="overflow-y-auto px-5 py-4">
          {children}
        </div>
        {footer && <div className="flex justify-end gap-2 border-t border-line px-5 py-3">{footer}</div>}
      </div>
    </div>,
    document.body,
  );
}
