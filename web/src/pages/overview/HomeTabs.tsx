import clsx from "clsx";
import { House, LayoutDashboard } from "lucide-react";
import { NavLink } from "react-router";

/**
 * "Home | Overview" tab row for the top of the project landing pages.
 * The Home feed (module J) can show it too: <HomeTabs projectSlug={slug} />.
 */
export function HomeTabs({ projectSlug, className }: { projectSlug: string; className?: string }) {
  const tabs = [
    { to: `/p/${projectSlug}`, label: "Home", icon: <House size={14} aria-hidden />, end: true },
    { to: `/p/${projectSlug}/overview`, label: "Overview", icon: <LayoutDashboard size={14} aria-hidden />, end: false },
  ];
  return (
    <nav aria-label="Project views" className={clsx("mb-6 flex gap-1 border-b border-line", className)}>
      {tabs.map((t) => (
        <NavLink
          key={t.to}
          to={t.to}
          end={t.end}
          className={({ isActive }) =>
            clsx(
              "-mb-px inline-flex items-center gap-1.5 border-b-2 px-3 py-2 text-sm whitespace-nowrap transition-colors",
              isActive ? "border-accent font-medium text-fg" : "border-transparent text-muted hover:text-fg",
            )
          }
        >
          {t.icon}
          {t.label}
        </NavLink>
      ))}
    </nav>
  );
}
