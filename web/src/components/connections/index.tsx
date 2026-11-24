/**
 * Small, always-loaded entry points to Connections. The view itself (and React Flow) loads only
 * when it opens.
 *
 *   <ConnectionsButton projectSlug={slug} type="finding" id={id} mode="up" label="How do we know this?" />
 *   <LazyConnectionsModal open={open} onClose={…} projectSlug={slug} type="issue" id={id} mode="down" />
 */
import clsx from "clsx";
import { lazy, Suspense, useState, type ReactNode } from "react";
import type { ConnMode } from "@/api/connections";
import type { ConnectionsModalProps } from "./ConnectionsModal";

const ConnectionsModal = lazy(() => import("./ConnectionsModal"));

export function LazyConnectionsModal(props: ConnectionsModalProps) {
  if (!props.open) return null;
  return (
    <Suspense fallback={null}>
      <ConnectionsModal {...props} />
    </Suspense>
  );
}

/** A button that opens the connections of one item full screen, on one question. */
export function ConnectionsButton({
  projectSlug,
  type,
  id,
  mode,
  label,
  title,
  icon,
  className,
}: {
  projectSlug: string;
  type: string;
  id: string;
  mode?: ConnMode;
  label: ReactNode;
  /** the dialog title (defaults to the label) */
  title?: string;
  icon?: ReactNode;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)} aria-haspopup="dialog" className={clsx("inline-flex items-center gap-1 focus-visible:outline-2 focus-visible:outline-accent", className)}>
        {icon}
        {label}
      </button>
      <LazyConnectionsModal open={open} onClose={() => setOpen(false)} projectSlug={projectSlug} type={type} id={id} mode={mode} title={title ?? (typeof label === "string" ? label : undefined)} />
    </>
  );
}
