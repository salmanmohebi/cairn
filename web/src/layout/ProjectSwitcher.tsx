import { ChevronsUpDown, FolderOpen, Globe, Lock, Plus } from "lucide-react";
import { useParams } from "react-router";
import { useMe, useProject, useProjects } from "@/api/core";
import { Menu, type MenuItem } from "@/components/Menu";

export function ProjectSwitcher() {
  const { slug } = useParams();
  const { data: me } = useMe();
  const { data: current } = useProject(slug);
  const { data: mine } = useProjects(me?.user ? "mine" : "public");
  const items: MenuItem[] = [
    { heading: me?.user ? "Your projects" : "Public projects" },
    ...(mine?.items ?? []).slice(0, 12).map((p) => ({
      label: p.name,
      icon: p.visibility === "public" ? <Globe size={14} className="text-muted" /> : <Lock size={14} className="text-muted" />,
      to: `/p/${p.slug}`,
    })),
    { divider: true },
    { label: me?.user ? "All projects" : "Public projects", icon: <FolderOpen size={15} />, to: "/" },
    ...(me?.user ? [{ label: "New project", icon: <Plus size={15} />, to: "/new" }] : []),
  ];
  return (
    <Menu
      align="left"
      className="min-w-0"
      label={`${current?.name ?? "Projects"}: switch project`}
      items={items}
      trigger={
        <span className="flex max-w-[40vw] min-w-0 items-center gap-1.5 rounded-md px-2 py-1.5 text-sm font-medium text-fg hover:bg-subtle sm:max-w-xs">
          <span className="truncate">{current?.name ?? "Projects"}</span>
          <ChevronsUpDown size={14} className="shrink-0 text-muted" />
        </span>
      }
    />
  );
}
