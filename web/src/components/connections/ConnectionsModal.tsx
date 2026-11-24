/**
 * Connections in a full-screen dialog: the same view, bigger. Opened by the Expand button of the
 * links panel, the trust chip's "How do we know this?", the issue page's "What does this break?"
 * and the command palette's "Connections of …". Load it with React.lazy (see `LazyConnectionsModal`).
 */
import { X } from "lucide-react";
import { useEffect, useId, useRef } from "react";
import { createPortal } from "react-dom";
import type { ConnMode } from "@/api/connections";
import { useFocusTrap } from "../focusTrap";
import { Connections } from "./Connections";

export type ConnectionsModalProps = {
  open: boolean;
  onClose: () => void;
  projectSlug: string;
  type: string;
  id: string;
  mode?: ConnMode;
  /** the dialog title, e.g. "How do we know this?" */
  title?: string;
};

export default function ConnectionsModal({ open, onClose, projectSlug, type, id, mode, title = "Connections" }: ConnectionsModalProps) {
  const panel = useRef<HTMLDivElement>(null);
  const titleId = useId();
  useFocusTrap(panel, open, { onEscape: onClose });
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
    <div ref={panel} role="dialog" aria-modal="true" aria-labelledby={titleId} className="fixed inset-0 z-50 flex flex-col bg-bg p-4 outline-none sm:p-6" tabIndex={-1}>
      <Connections
        projectSlug={projectSlug}
        type={type}
        id={id}
        size="full"
        initialMode={mode}
        heading={
          <h2 id={titleId} className="text-section text-fg">
            {title}
          </h2>
        }
        actions={
          <button type="button" onClick={onClose} className="ml-1 rounded-control p-1.5 text-muted hover:bg-subtle hover:text-fg focus-visible:outline-2 focus-visible:outline-accent" aria-label="Close">
            <X size={16} />
          </button>
        }
      />
    </div>,
    document.body,
  );
}
