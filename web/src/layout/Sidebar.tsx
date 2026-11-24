import clsx from "clsx";
import { Bot, ChevronDown, Download, Globe, Lock, PanelLeftClose, PanelLeftOpen, Settings, Users } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link, useLocation } from "react-router";
import { exportZipUrl } from "@/api/files";
import type { ProjectV2 } from "@/api/sharing";
import { Menu, type MenuItem } from "@/components/Menu";
import { useLite } from "./lite";
import { LiteSwitch } from "./LiteSwitch";
import { navItemActive, relPath, visibleFooter, visibleLiteNav, visibleNav, type NavItem } from "./nav";

type Tip = { label: string; top: number; left: number } | null;

/**
 * The project navigation (SPEC-V2 U.3). `collapsed` shows only icons (an icon rail, with
 * tooltips); `onToggle` shows the collapse button (wide screens only; phones use a drawer).
 * Cairn Lite (layout/lite.ts): 8 flat rows (LITE_NAV) instead of the groups. The footer has the
 * "Cairn Lite" switch in both modes.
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
  // the nav list can be taller than the screen (17 rows): a fade at the bottom shows there is more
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
      {collapsed ? (
        <div className="mb-2">{toggle}</div>
      ) : (
        <div className={clsx("flex items-start gap-1 px-2", lite ? "mb-1 justify-end" : "mb-3")}>
          {/* Lite: the project name and switcher are only in the top bar (one place, like Linear) */}
          {!lite && (
            <div className="min-w-0 flex-1">
              <ProjectHeader project={project} base={base} onNavigate={onNavigate} />
            </div>
          )}
          {toggle}
        </div>
      )}
      <div className={clsx("relative flex min-h-0 flex-1 flex-col", collapsed && "w-full items-center")}>
        <div
          ref={scroller}
          className={clsx("min-h-0 flex-1 overflow-y-auto", collapsed ? "space-y-1.5" : "space-y-3")}
          onScroll={() => {
            hideTip();
            checkMore();
          }}
        >
          {lite ? (
            <ul className="space-y-0.5">{visibleLiteNav(project).map(row)}</ul>
          ) : visibleNav(project).map((group, gi) => (
            <div key={gi}>
              {group.title &&
                (collapsed ? (
                  <hr className="mx-auto mb-1.5 w-6 border-line" aria-hidden />
                ) : (
                  <p className="mb-1 px-2 text-xs font-semibold uppercase tracking-wider text-muted">{group.title}</p>
                ))}
              <ul className="space-y-0.5">{group.items.map(row)}</ul>
            </div>
          ))}
        </div>
        {more && <div className="pointer-events-none absolute inset-x-0 bottom-0 h-8 bg-gradient-to-t from-surface to-transparent" aria-hidden />}
      </div>
      <div className={clsx("mt-2 flex border-t border-line pt-2", collapsed ? "flex-col items-center gap-0.5" : "items-center gap-1 px-1")}>
        {footer.length > 0 && (
          <ul className={clsx("flex", collapsed ? "flex-col items-center gap-0.5" : "gap-1")} aria-label="Project settings">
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
        <LiteSwitch compact={collapsed} className={collapsed ? undefined : "ml-auto"} />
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

/** The project name at the top of the sidebar. For members it is a menu (PLAN B1): Settings,
 * Members and sharing, Agents, Export. */
function ProjectHeader({ project, base, onNavigate }: { project: ProjectV2; base: string; onNavigate?: () => void }) {
  const info = (
    <span className="block min-w-0 text-left">
      <span className="flex items-center gap-1">
        <span className="truncate text-sm font-semibold text-fg" title={project.name}>
          {project.name}
        </span>
      </span>
      <span className="mt-0.5 flex items-center gap-1 text-xs text-muted">
        {project.visibility === "public" ? <Globe size={12} aria-hidden /> : <Lock size={12} aria-hidden />}
        {project.visibility === "public" ? "Public" : "Private"}
        {project.my_role && <span>· {project.my_role}</span>}
      </span>
    </span>
  );
  const member = !!project.my_role && project.my_role !== "guest";
  if (!member) return info;
  const items: MenuItem[] = [
    { label: "Project settings", icon: <Settings size={15} />, to: `${base}/settings` },
    { label: "Members and sharing", icon: <Users size={15} />, to: `${base}/settings/sharing` },
    { label: "Agents", icon: <Bot size={15} />, to: `${base}/agents` },
    { divider: true },
    {
      label: "Export the project (.zip)",
      icon: <Download size={15} />,
      onClick: () => {
        window.location.href = exportZipUrl(project.slug);
      },
    },
  ];
  return (
    <div onClick={(e) => (e.target as HTMLElement).closest("[role=menuitem]") && onNavigate?.()}>
      <Menu
        align="left"
        label={`${project.name}: project menu`}
        className="min-w-0"
        items={items}
        trigger={
          <span className="flex min-w-0 items-start gap-1 rounded-md py-0.5 hover:bg-subtle">
            {info}
            <ChevronDown size={14} className="mt-0.5 shrink-0 text-muted" aria-hidden />
          </span>
        }
      />
    </div>
  );
}
