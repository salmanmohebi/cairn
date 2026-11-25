import clsx from "clsx";
import { PanelLeftClose, PanelLeftOpen } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link, useLocation } from "react-router";
import type { ProjectV2 } from "@/api/sharing";
import { useLite } from "./lite";
import { LiteSwitch } from "./LiteSwitch";
import { navItemActive, relPath, visibleFooter, visibleNav, type NavItem } from "./nav";

type Tip = { label: string; top: number; left: number } | null;

/**
 * The project navigation: one flat list of rows (layout/nav.ts NAV), 8 in Cairn Lite and 12 in
 * Full Cairn. `collapsed` shows only icons (an icon rail, with tooltips); `onToggle` shows the
 * collapse button (wide screens only; phones use a drawer). The footer holds Settings, Agents
 * and the "Cairn Lite" switch: the only place where the switch is.
 */
export function Sidebar({
  project,
  onNavigate,
  collapsed = false,
  onToggle,
  controls,
}: {
  project: ProjectV2;
  onNavigate?: () => void;
  collapsed?: boolean;
  onToggle?: () => void;
  /** id of the element the collapse button changes (aria-controls) */
  controls?: string;
}) {
  const base = `/p/${project.slug}`;
  const rel = relPath(useLocation().pathname, base);
  const [lite] = useLite();
  const [tip, setTip] = useState<Tip>(null);
  const showTip = (label: string) => (e: React.MouseEvent<HTMLElement> | React.FocusEvent<HTMLElement>) => {
    if (!collapsed) return;
    const r = e.currentTarget.getBoundingClientRect();
    setTip({ label, top: r.top + r.height / 2, left: r.right + 8 });
  };
  const hideTip = () => setTip(null);
  const tipProps = (label: string) => ({ onMouseEnter: showTip(label), onMouseLeave: hideTip, onFocus: showTip(label), onBlur: hideTip });
  // the nav list can be taller than a short screen: a fade at the bottom shows there is more
  const scroller = useRef<HTMLDivElement>(null);
  const [more, setMore] = useState(false);
  const checkMore = useCallback(() => {
    const el = scroller.current;
    setMore(!!el && el.scrollHeight - el.scrollTop - el.clientHeight > 4);
  }, []);
  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    checkMore();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(checkMore);
    ro.observe(el);
    return () => ro.disconnect();
  }, [checkMore, collapsed]);

  const row = (item: NavItem) => {
    const active = navItemActive(item, rel, lite);
    const hint = item.key ? `${item.label} (G ${item.key.toUpperCase()})` : item.label;
    return (
      <li key={item.label}>
        <Link
          to={item.path ? `${base}/${item.path}` : base}
          onClick={() => {
            hideTip();
            onNavigate?.();
          }}
          aria-current={active ? "page" : undefined}
          aria-label={collapsed ? item.label : undefined}
          aria-keyshortcuts={item.key ? `g ${item.key}` : undefined}
          title={collapsed ? undefined : hint}
          {...tipProps(hint)}
          className={clsx(
            "flex items-center rounded-md text-sm transition-colors",
            collapsed ? "h-8 w-8 justify-center" : "gap-2.5 px-2 py-1.5",
            active ? "bg-accent-soft font-medium text-accent" : "text-muted hover:bg-subtle hover:text-fg",
          )}
        >
          <item.icon size={16} aria-hidden className="shrink-0" />
          {!collapsed && item.label}
        </Link>
      </li>
    );
  };

  const toggleLabel = collapsed ? "Expand sidebar" : "Collapse sidebar";
  const toggle = onToggle && (
    <button
      type="button"
      onClick={() => {
        hideTip();
        onToggle();
      }}
      className={clsx("flex shrink-0 items-center justify-center rounded-md text-muted hover:bg-subtle hover:text-fg", collapsed ? "h-9 w-9" : "h-7 w-7")}
      aria-label={`${toggleLabel} ([)`}
      aria-expanded={!collapsed}
      aria-controls={controls}
      title={collapsed ? undefined : `${toggleLabel} ([)`}
      {...tipProps(`${toggleLabel} ([)`)}
    >
      {collapsed ? <PanelLeftOpen size={16} aria-hidden /> : <PanelLeftClose size={16} aria-hidden />}
    </button>
  );

  const footer = visibleFooter(project);
  return (
    <nav className={clsx("flex h-full flex-col", collapsed ? "items-center px-2 py-3" : "px-3 py-3")} aria-label="Project">
      {toggle && <div className={clsx("mb-1 flex", !collapsed && "justify-end px-2")}>{toggle}</div>}
      <div className={clsx("relative flex min-h-0 flex-1 flex-col", collapsed && "w-full items-center")}>
        <div
          ref={scroller}
          className="min-h-0 flex-1 overflow-y-auto"
          onScroll={() => {
            hideTip();
            checkMore();
          }}
        >
          <ul className={collapsed ? "space-y-1.5" : "space-y-0.5"}>{visibleNav(project, lite).map(row)}</ul>
        </div>
        {more && <div className="pointer-events-none absolute inset-x-0 bottom-0 h-8 bg-gradient-to-t from-surface to-transparent" aria-hidden />}
      </div>
      {/* the footer: Settings and Agents & tokens with their names (icons only in the rail),
          then the Cairn Lite switch */}
      <div className={clsx("mt-2 flex flex-col border-t border-line pt-2", collapsed ? "items-center gap-0.5" : "gap-0.5")}>
        {footer.length > 0 && (
          <ul className={clsx("flex flex-col", collapsed ? "items-center gap-0.5" : "space-y-0.5")} aria-label="Project settings">
            {footer.map((item) => {
              const active = navItemActive(item, rel, lite);
              return (
                <li key={item.label}>
                  <Link
                    to={`${base}/${item.path}`}
                    onClick={() => {
                      hideTip();
                      onNavigate?.();
                    }}
                    aria-current={active ? "page" : undefined}
                    aria-label={item.label}
                    {...tipProps(item.label)}
                    className={clsx(
                      "flex items-center rounded-md text-sm transition-colors",
                      collapsed ? "h-9 w-9 justify-center" : "gap-2.5 px-2 py-1.5",
                      active ? "bg-accent-soft font-medium text-accent" : "text-muted hover:bg-subtle hover:text-fg",
                    )}
                  >
                    <item.icon size={16} aria-hidden className="shrink-0" />
                    {!collapsed && item.label}
                  </Link>
                </li>
              );
            })}
          </ul>
        )}
        <LiteSwitch compact={collapsed} className={collapsed ? undefined : "self-start"} />
      </div>
      {tip &&
        createPortal(
          <div role="tooltip" className="pointer-events-none fixed z-50 -translate-y-1/2 rounded-md bg-fg px-2 py-1 text-xs font-medium whitespace-nowrap text-bg shadow-md" style={{ top: tip.top, left: tip.left }}>
            {tip.label}
          </div>,
          document.body,
        )}
    </nav>
  );
}
