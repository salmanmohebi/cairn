import clsx from "clsx";
import { Globe, Lock, PanelLeftClose, PanelLeftOpen } from "lucide-react";
import { useState } from "react";
import { createPortal } from "react-dom";
import { Link, useLocation } from "react-router";
import type { ProjectV2 } from "@/api/sharing";
import { navItemActive, relPath, visibleFooter, visibleNav, type NavItem } from "./nav";

type Tip = { label: string; top: number; left: number } | null;

/**
 * The project navigation (SPEC-V2 U.3). `collapsed` shows only icons (an icon rail, with
 * tooltips); `onToggle` shows the collapse button (wide screens only; phones use a drawer).
 */
export function Sidebar({ project, onNavigate, collapsed = false, onToggle }: { project: ProjectV2; onNavigate?: () => void; collapsed?: boolean; onToggle?: () => void }) {
  const base = `/p/${project.slug}`;
  const rel = relPath(useLocation().pathname, base);
  const [tip, setTip] = useState<Tip>(null);
  const showTip = (label: string) => (e: React.MouseEvent<HTMLElement> | React.FocusEvent<HTMLElement>) => {
    if (!collapsed) return;
    const r = e.currentTarget.getBoundingClientRect();
    setTip({ label, top: r.top + r.height / 2, left: r.right + 8 });
  };
  const hideTip = () => setTip(null);
  const tipProps = (label: string) => ({ onMouseEnter: showTip(label), onMouseLeave: hideTip, onFocus: showTip(label), onBlur: hideTip });

  const row = (item: NavItem) => {
    const active = navItemActive(item, rel);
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
      title={collapsed ? undefined : `${toggleLabel} ([)`}
      {...tipProps(`${toggleLabel} ([)`)}
    >
      {collapsed ? <PanelLeftOpen size={16} aria-hidden /> : <PanelLeftClose size={16} aria-hidden />}
    </button>
  );

  const footer = visibleFooter(project);
  return (
    <nav className={clsx("flex h-full flex-col", collapsed ? "items-center px-2 py-3" : "px-3 py-4")} aria-label="Project">
      {collapsed ? (
        <div className="mb-2">{toggle}</div>
      ) : (
        <div className="mb-4 flex items-start gap-1 px-2">
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-semibold text-fg" title={project.name}>
              {project.name}
            </p>
            <p className="mt-0.5 flex items-center gap-1 text-xs text-muted">
              {project.visibility === "public" ? <Globe size={12} /> : <Lock size={12} />}
              {project.visibility === "public" ? "Public" : "Private"}
              {project.my_role && <span>· {project.my_role}</span>}
            </p>
          </div>
          {toggle}
        </div>
      )}
      <div className={clsx("min-h-0 flex-1 overflow-y-auto", collapsed ? "space-y-2" : "space-y-4")} onScroll={hideTip}>
        {visibleNav(project).map((group, gi) => (
          <div key={gi}>
            {group.title &&
              (collapsed ? (
                <hr className="mx-auto mb-2 w-6 border-line" aria-hidden />
              ) : (
                <p className="mb-1 px-2 text-[11px] font-semibold uppercase tracking-wider text-muted/80">{group.title}</p>
              ))}
            <ul className="space-y-0.5">{group.items.map(row)}</ul>
          </div>
        ))}
      </div>
      {footer.length > 0 && (
        <ul className={clsx("mt-3 flex border-t border-line pt-3", collapsed ? "flex-col items-center gap-0.5" : "gap-1 px-1")} aria-label="Project settings">
          {footer.map((item) => {
            const active = navItemActive(item, rel);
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
                  title={collapsed ? undefined : item.label}
                  {...tipProps(item.label)}
                  className={clsx(
                    "flex h-9 w-9 items-center justify-center rounded-md transition-colors",
                    active ? "bg-accent-soft text-accent" : "text-muted hover:bg-subtle hover:text-fg",
                  )}
                >
                  <item.icon size={16} aria-hidden />
                </Link>
              </li>
            );
          })}
        </ul>
      )}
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
