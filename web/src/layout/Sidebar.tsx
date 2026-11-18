import clsx from "clsx";
import { Globe, Lock } from "lucide-react";
import { NavLink } from "react-router";
import type { ProjectV2 } from "@/api/sharing";
import { visibleNav } from "./nav";

export function Sidebar({ project, onNavigate }: { project: ProjectV2; onNavigate?: () => void }) {
  const base = `/p/${project.slug}`;
  return (
    <nav className="flex h-full flex-col gap-4 overflow-y-auto px-3 py-4" aria-label="Project">
      <div className="px-2">
        <p className="truncate text-sm font-semibold text-fg" title={project.name}>
          {project.name}
        </p>
        <p className="mt-0.5 flex items-center gap-1 text-xs text-muted">
          {project.visibility === "public" ? <Globe size={12} /> : <Lock size={12} />}
          {project.visibility === "public" ? "Public" : "Private"}
          {project.my_role && <span>· {project.my_role}</span>}
        </p>
      </div>
      {visibleNav(project).map((group, gi) => (
        <div key={gi}>
          {group.title && <p className="mb-1 px-2 text-[11px] font-semibold uppercase tracking-wider text-muted/80">{group.title}</p>}
          <ul className="space-y-0.5">
            {group.items.map((item) => (
              <li key={item.path}>
                <NavLink
                  to={item.path ? `${base}/${item.path}` : base}
                  end={item.end}
                  onClick={onNavigate}
                  className={({ isActive }) =>
                    clsx(
                      "flex items-center gap-2.5 rounded-md px-2 py-1.5 text-sm transition-colors",
                      isActive ? "bg-accent-soft font-medium text-accent" : "text-muted hover:bg-subtle hover:text-fg",
                    )
                  }
                >
                  <item.icon size={16} aria-hidden />
                  {item.label}
                </NavLink>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </nav>
  );
}
