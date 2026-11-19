import clsx from "clsx";
import type { ReactNode } from "react";

/** Friendly empty state: icon, title, one sentence, optional action button. */
export function EmptyState({ icon, title, children, action, className }: { icon?: ReactNode; title: ReactNode; children?: ReactNode; action?: ReactNode; className?: string }) {
  return (
    <div className={clsx("flex flex-col items-center justify-center rounded-lg border border-dashed border-line px-6 py-12 text-center", className)}>
      {icon && <div className="mb-3 text-muted [&>svg]:h-8 [&>svg]:w-8">{icon}</div>}
      <h2 className="text-sm font-semibold text-fg">{title}</h2>
      {children && <p className="mt-1 max-w-md text-sm text-muted">{children}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}
