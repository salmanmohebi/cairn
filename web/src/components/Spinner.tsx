import clsx from "clsx";
import { LoaderCircle } from "lucide-react";

export function Spinner({ size = 16, className, label }: { size?: number; className?: string; label?: string }) {
  return (
    <span className={clsx("inline-flex items-center gap-2 text-muted", className)} role="status">
      <LoaderCircle size={size} className="animate-spin" aria-hidden />
      {label ? <span className="text-sm">{label}</span> : <span className="sr-only">Loading</span>}
    </span>
  );
}

/** Centered spinner for a page or panel that is loading. */
export function PageSpinner({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="flex justify-center py-16">
      <Spinner size={20} label={label} />
    </div>
  );
}
