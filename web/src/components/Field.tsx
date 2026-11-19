import clsx from "clsx";
import type { ReactNode } from "react";

export type FieldProps = { label?: ReactNode; hint?: ReactNode; error?: ReactNode; htmlFor?: string; className?: string; children: ReactNode };

/** Label + control + hint/error. Input, Textarea and Select use it when you pass `label`. */
export function Field({ label, hint, error, htmlFor, className, children }: FieldProps) {
  return (
    <div className={clsx("flex flex-col gap-1.5", className)}>
      {label && (
        <label htmlFor={htmlFor} className="text-sm font-medium text-fg">
          {label}
        </label>
      )}
      {children}
      {error ? <p className="text-xs text-danger">{error}</p> : hint ? <p className="text-xs text-muted">{hint}</p> : null}
    </div>
  );
}

export const controlClass =
  "w-full rounded-control border border-line bg-surface px-3 text-sm text-fg placeholder:text-muted shadow-xs transition-colors " +
  "focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20 disabled:opacity-60";
