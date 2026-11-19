import clsx from "clsx";
import type { HTMLAttributes, ReactNode } from "react";

export type CardProps = Omit<HTMLAttributes<HTMLDivElement>, "title"> & {
  title?: ReactNode;
  /** right side of the card header (buttons, links) */
  actions?: ReactNode;
  /** no inner padding (for tables and lists) */
  flush?: boolean;
};

export function Card({ title, actions, flush, className, children, ...rest }: CardProps) {
  return (
    <div className={clsx("rounded-card border border-line bg-surface shadow-xs", className)} {...rest}>
      {(title || actions) && (
        <div className="flex items-center justify-between gap-3 border-b border-line px-4 py-2.5">
          {/* h2: cards sit right under the page title (h1), so the heading order has no gap (A13) */}
          <h2 className="text-sm font-semibold text-fg">{title}</h2>
          {actions && <div className="flex items-center gap-2">{actions}</div>}
        </div>
      )}
      <div className={clsx(!flush && "p-4")}>{children}</div>
    </div>
  );
}
