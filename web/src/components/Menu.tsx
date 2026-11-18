import clsx from "clsx";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router";

export type MenuItem =
  | { label: ReactNode; icon?: ReactNode; to: string; danger?: boolean }
  | { label: ReactNode; icon?: ReactNode; onClick: () => void; danger?: boolean }
  | { divider: true }
  | { heading: ReactNode };

/** Small dropdown menu. `trigger` is rendered inside a button. */
export function Menu({ trigger, items, align = "right", className, label, children }: { trigger: ReactNode; items?: MenuItem[]; align?: "left" | "right"; className?: string; label?: string; children?: ReactNode }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);
  const itemClass = (danger?: boolean) =>
    clsx("flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left text-sm", danger ? "text-danger hover:bg-danger-soft" : "text-fg hover:bg-subtle");
  return (
    <div ref={ref} className={clsx("relative", className)}>
      <button type="button" aria-haspopup="menu" aria-expanded={open} aria-label={label} onClick={() => setOpen((o) => !o)} className="flex items-center">
        {trigger}
      </button>
      {open && (
        <div role="menu" className={clsx("absolute z-40 mt-1.5 min-w-52 max-w-80 rounded-lg border border-line bg-surface p-1 shadow-lg", align === "right" ? "right-0" : "left-0")}>
          {children}
          {items?.map((item, i) => {
            if ("divider" in item) return <div key={i} className="my-1 h-px bg-line" />;
            if ("heading" in item)
              return (
                <div key={i} className="px-2.5 pt-2 pb-1 text-[11px] font-semibold uppercase tracking-wide text-muted">
                  {item.heading}
                </div>
              );
            if ("to" in item)
              return (
                <Link key={i} role="menuitem" to={item.to} onClick={() => setOpen(false)} className={itemClass(item.danger)}>
                  {item.icon}
                  <span className="truncate">{item.label}</span>
                </Link>
              );
            return (
              <button
                key={i}
                role="menuitem"
                type="button"
                onClick={() => {
                  setOpen(false);
                  item.onClick();
                }}
                className={itemClass(item.danger)}
              >
                {item.icon}
                <span className="truncate">{item.label}</span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
