import clsx from "clsx";
import type { ReactNode } from "react";

/**
 * An empty place: one sentence and the one action that fills it (P1 day one).
 *
 * - `variant="box"` (default): a centered block for a whole empty page (icon, title, sentence,
 *   action).
 * - `variant="list"`: a calm line inside a list section (no box), the same look as the lists:
 *   thin lines above and below, the sentence, the action next to it.
 * - `example`: one greyed example row, so people see what will be here ("Example: Train the
 *   baseline · 2 h ago"). It is marked as an example for screen readers.
 */
export function EmptyState({
  icon,
  title,
  children,
  action,
  example,
  variant = "box",
  className,
}: {
  icon?: ReactNode;
  title?: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
  example?: ReactNode;
  variant?: "box" | "list";
  className?: string;
}) {
  const sample = example && (
    <div className="mb-3 flex items-center gap-2 rounded-control border border-dashed border-line px-3 py-2 text-left text-sm text-muted select-none">
      <span className="shrink-0 text-meta font-medium uppercase">Example</span>
      <span className="min-w-0 truncate">{example}</span>
    </div>
  );
  if (variant === "list") {
    return (
      <div className={clsx("border-y border-line py-4", className)}>
        {sample}
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <p className="text-sm text-muted">
            {title && <span className="font-medium text-fg">{title} </span>}
            {children}
          </p>
          {action && <div className="shrink-0">{action}</div>}
        </div>
      </div>
    );
  }
  return (
    <div className={clsx("flex flex-col items-center justify-center rounded-lg border border-dashed border-line px-6 py-12 text-center", className)}>
      {icon && <div className="mb-3 text-muted [&>svg]:h-8 [&>svg]:w-8">{icon}</div>}
      {sample && <div className="mb-1 w-full max-w-md">{sample}</div>}
      {title && <h2 className="text-sm font-semibold text-fg">{title}</h2>}
      {children && <p className="mt-1 max-w-md text-sm text-muted">{children}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}
