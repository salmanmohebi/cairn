import clsx from "clsx";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router";

export type MenuItem =
  | { label: ReactNode; icon?: ReactNode; to: string; danger?: boolean; shortcut?: string }
  | { label: ReactNode; icon?: ReactNode; onClick: () => void; danger?: boolean; shortcut?: string }
  | { divider: true }
  | { heading: ReactNode };

/** Small dropdown menu. `trigger` is rendered inside a button. */
export function Menu({
  trigger,
  items,
  align = "right",
  className,
  buttonClassName,
  label,
  children,
  onOpenChange,
}: {
  trigger: ReactNode;
  items?: MenuItem[];
  align?: "left" | "right";
  className?: string;
  /** extra classes for the trigger button (e.g. "w-full" for a trigger that should fill its box) */
  buttonClassName?: string;
  label?: string;
  children?: ReactNode;
  /** told when the menu opens or closes (e.g. to lift its box above neighbours) */
  onOpenChange?: (open: boolean) => void;
}) {
  const [open, setOpen] = useState(false);
  useEffect(() => onOpenChange?.(open), [open, onOpenChange]);
  const ref = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const viaKeyboard = useRef(false);
  useEffect(() => {
    if (!open) return;
    const items = () => [...(menu.current?.querySelectorAll<HTMLElement>("[role=menuitem]") ?? [])];
    if (viaKeyboard.current) items()[0]?.focus();
    const onDown = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    // capture phase + preventDefault: Escape closes only the menu, not a dialog around it
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        setOpen(false);
        button.current?.focus();
        return;
      }
      if (!menu.current?.contains(document.activeElement) && document.activeElement !== button.current) return;
      const list = items();
      const i = list.indexOf(document.activeElement as HTMLElement);
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const next = e.key === "ArrowDown" ? (i + 1) % list.length : (i - 1 + list.length) % list.length;
        list[i < 0 ? 0 : next]?.focus();
      } else if (e.key === "Home" || e.key === "End") {
        e.preventDefault();
        list[e.key === "Home" ? 0 : list.length - 1]?.focus();
      } else if (e.key === "Tab") {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey, true);
    };
  }, [open]);
  /** the keys of an item ("G T", "?"), right-aligned: menus show their shortcuts (P5) */
  const keys = (shortcut?: string) =>
    shortcut ? (
      <span className="ml-auto inline-flex shrink-0 items-center gap-1 pl-3" aria-hidden>
        {shortcut.split(" ").map((k, j) => (
          <kbd key={j} className="inline-flex min-w-5 items-center justify-center rounded border border-line bg-subtle px-1 font-sans text-meta text-muted">
            {k}
          </kbd>
        ))}
      </span>
    ) : null;
  const itemClass = (danger?: boolean) =>
    clsx("flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left text-sm", danger ? "text-danger hover:bg-danger-soft" : "text-fg hover:bg-subtle");
  return (
    <div ref={ref} className={clsx("relative", className)}>
      <button
        ref={button}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={label}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown" || e.key === "Enter" || e.key === " ") viaKeyboard.current = true;
          if (e.key === "ArrowDown" && !open) {
            e.preventDefault();
            setOpen(true);
          }
        }}
        onClick={(e) => {
          // a click from the keyboard (Enter/Space) has detail 0
          viaKeyboard.current = e.detail === 0;
          setOpen((o) => !o);
        }}
        // min-w-0 + max-w-full: a long trigger (e.g. a project name) truncates inside its box
        className={clsx("flex min-w-0 max-w-full items-center", buttonClassName)}
      >
        {trigger}
      </button>
      {open && (
        <div ref={menu} role="menu" aria-label={label} className={clsx("absolute z-40 mt-1.5 min-w-52 max-w-80 rounded-lg border border-line bg-surface p-1 shadow-lg", align === "right" ? "right-0" : "left-0")}>
          {children}
          {items?.map((item, i) => {
            if ("divider" in item) return <div key={i} className="my-1 h-px bg-line" />;
            if ("heading" in item)
              return (
                <div key={i} className="px-2.5 pt-2 pb-1 text-meta font-semibold uppercase tracking-wide text-muted">
                  {item.heading}
                </div>
              );
            if ("to" in item)
              return (
                <Link key={i} role="menuitem" to={item.to} onClick={() => setOpen(false)} className={itemClass(item.danger)} aria-keyshortcuts={item.shortcut?.replace(/ /g, "+")}>
                  {item.icon}
                  <span className="truncate">{item.label}</span>
                  {keys(item.shortcut)}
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
                aria-keyshortcuts={item.shortcut?.replace(/ /g, "+")}
              >
                {item.icon}
                <span className="truncate">{item.label}</span>
                {keys(item.shortcut)}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
