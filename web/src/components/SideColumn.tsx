import clsx from "clsx";
import { PanelRightClose, PanelRightOpen } from "lucide-react";
import { useId, type ReactNode } from "react";
import { useCollapsed } from "./collapse";

/**
 * A page with a main column and a right side column that can collapse to a thin bar
 * (SPEC-V2 U.1). On wide screens the side column has a "Hide" button; collapsed, a thin bar
 * opens it again. The state is remembered per browser under `storageKey`. On small screens the
 * side column is always shown below the main column.
 */
export function SideColumnLayout({
  storageKey,
  label,
  main,
  side,
  width = "18rem",
  gap = "gap-8",
  sideClassName,
  sideSpace = "space-y-6",
  mainSpace = "space-y-6",
  className,
}: {
  storageKey: string;
  /** what the side column holds, e.g. "details" ("Hide details") */
  label: string;
  main: ReactNode;
  side: ReactNode;
  width?: "18rem" | "16rem";
  gap?: string;
  sideClassName?: string;
  sideSpace?: string;
  mainSpace?: string;
  className?: string;
}) {
  const [collapsed, setCollapsed] = useCollapsed(storageKey);
  const sideId = "side" + useId().replace(/[^a-zA-Z0-9]/g, "");
  return (
    <div
      className={clsx(
        "grid",
        gap,
        collapsed ? "lg:grid-cols-[minmax(0,1fr)_2.25rem]" : width === "16rem" ? "lg:grid-cols-[minmax(0,1fr)_16rem]" : "lg:grid-cols-[minmax(0,1fr)_18rem]",
        className,
      )}
    >
      <div className={clsx("min-w-0", mainSpace)}>{main}</div>
      {collapsed && (
        <div className="hidden lg:block">
          <button
            type="button"
            onClick={() => setCollapsed(false)}
            className="sticky top-20 flex w-9 flex-col items-center gap-2 rounded-lg border border-line bg-surface py-3 text-xs text-muted shadow-sm hover:text-fg"
            aria-label={`Show ${label}`}
            aria-expanded={false}
            aria-controls={sideId}
            title={`Show ${label}`}
          >
            <PanelRightOpen size={15} aria-hidden />
            <span className="[writing-mode:vertical-rl] rotate-180 whitespace-nowrap">{label[0].toUpperCase() + label.slice(1)}</span>
          </button>
        </div>
      )}
      <aside id={sideId} className={clsx("relative min-w-0", collapsed && "lg:hidden", sideClassName)} aria-label={label[0].toUpperCase() + label.slice(1)}>
        <div className="mb-2 hidden justify-end lg:flex">
          <button
            type="button"
            onClick={() => setCollapsed(true)}
            className="inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-xs text-muted hover:bg-subtle hover:text-fg"
            aria-label={`Hide ${label}`}
            aria-expanded
            aria-controls={sideId}
            title={`Hide ${label}`}
          >
            <PanelRightClose size={14} aria-hidden />
            Hide
          </button>
        </div>
        <div className={sideSpace}>{side}</div>
      </aside>
    </div>
  );
}
