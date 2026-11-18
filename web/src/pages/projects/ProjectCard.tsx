import { Globe, Lock, Users } from "lucide-react";
import { Link } from "react-router";
import type { Project } from "@/api/core";
import { Badge } from "@/components/Badge";
import { TimeAgo } from "@/components/TimeAgo";

export function ProjectCard({ project }: { project: Project }) {
  return (
    <Link to={`/p/${project.slug}`} className="group flex flex-col rounded-lg border border-line bg-surface p-4 shadow-xs transition hover:border-line-strong hover:shadow-sm">
      <div className="flex items-start justify-between gap-2">
        <h3 className="font-semibold text-fg group-hover:text-accent">{project.name}</h3>
        {project.visibility === "public" ? (
          <Badge icon={<Globe size={11} />}>public</Badge>
        ) : (
          <Badge icon={<Lock size={11} />}>private</Badge>
        )}
      </div>
      <p className="mt-1 line-clamp-2 flex-1 text-sm text-muted">{project.description || "No description yet."}</p>
      <div className="mt-3 flex items-center gap-3 text-xs text-muted">
        <span className="inline-flex items-center gap-1">
          <Users size={12} /> {project.member_count}
        </span>
        {project.my_role && <span>{project.my_role}</span>}
        <span className="ml-auto">
          updated <TimeAgo date={project.updated_at} />
        </span>
      </div>
    </Link>
  );
}
