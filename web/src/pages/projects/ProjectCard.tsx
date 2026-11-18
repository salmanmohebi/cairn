import clsx from "clsx";
import { Archive, Globe, Lock, Star, Users } from "lucide-react";
import { Link } from "react-router";
import type { Project } from "@/api/core";
import { ROLE_INFO, usePinProject, type ProjectV2 } from "@/api/sharing";
import { Badge } from "@/components/Badge";
import { TimeAgo } from "@/components/TimeAgo";

/** A project in a list: name, description, visibility, my role, pin (star). */
export function ProjectCard({ project, canPin }: { project: Project | ProjectV2; canPin?: boolean }) {
  const p = project as ProjectV2;
  const pin = usePinProject();
  const pinned = !!p.pinned;
  const archived = !!p.archived_at;
  return (
    <div className={clsx("group relative flex flex-col rounded-lg border bg-surface p-4 shadow-xs transition hover:shadow-sm", pinned ? "border-accent/40" : "border-line hover:border-line-strong", archived && "opacity-80")}>
      <div className="flex items-start justify-between gap-2">
        <h3 className="min-w-0 font-semibold text-fg group-hover:text-accent">
          {/* the whole card is the link (stretched); the star stays clickable above it */}
          <Link to={`/p/${p.slug}`} className="after:absolute after:inset-0 after:rounded-lg focus-visible:outline-none">
            {p.name}
          </Link>
        </h3>
        <div className="relative z-10 flex shrink-0 items-center gap-1">
          {archived && <Badge icon={<Archive size={11} />}>archived</Badge>}
          {p.visibility === "public" ? <Badge icon={<Globe size={11} />}>public</Badge> : <Badge icon={<Lock size={11} />}>private</Badge>}
          {canPin && (
            <button
              type="button"
              onClick={() => pin.mutate({ slug: p.slug, pinned: !pinned })}
              disabled={pin.isPending}
              aria-pressed={pinned}
              aria-label={pinned ? `Unpin ${p.name}` : `Pin ${p.name}`}
              title={pinned ? "Unpin" : "Pin to the top"}
              className={clsx("rounded p-1 transition hover:bg-subtle", pinned ? "text-warn" : "text-muted opacity-60 group-hover:opacity-100 focus-visible:opacity-100")}
            >
              <Star size={15} fill={pinned ? "currentColor" : "none"} />
            </button>
          )}
        </div>
      </div>
      <p className="mt-1 line-clamp-2 flex-1 text-sm text-muted">{p.description || "No description yet."}</p>
      <div className="mt-3 flex items-center gap-3 text-xs text-muted">
        <span className="inline-flex items-center gap-1">
          <Users size={12} /> {p.member_count}
        </span>
        {p.my_role && (
          <Badge tone={p.my_role === "owner" ? "accent" : p.my_role === "guest" ? "violet" : "neutral"} title={ROLE_INFO[p.my_role]?.help}>
            {ROLE_INFO[p.my_role]?.label.toLowerCase() ?? p.my_role}
          </Badge>
        )}
        <span className="ml-auto">
          updated <TimeAgo date={p.updated_at} />
        </span>
      </div>
    </div>
  );
}
