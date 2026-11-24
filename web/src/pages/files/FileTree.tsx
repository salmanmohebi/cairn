import clsx from "clsx";
import { Braces, ChevronDown, ChevronRight, File, FileText, Folder, FolderOpen, Image, LayoutGrid, Search, TriangleAlert } from "lucide-react";
import { useMemo, useState } from "react";
import { Link } from "react-router";
import { fileUrl, type TreeItem } from "@/api/files";

type Node = { name: string; path: string; dirs: Node[]; files: TreeItem[] };

/** Folder names in the order people meet them (the rest follow alphabetically). */
const FOLDER_ORDER = ["ideas", "boards", "discussions", "literature", "results", "tasks", "meetings", "decisions", "docs", "story", "datasets", "locations", "issues", "annotations", "runs", "steps", "repos", "submissions", "shares", "comments", "attachments"];

function build(items: TreeItem[]): Node {
  const root: Node = { name: "", path: "", dirs: [], files: [] };
  const index = new Map<string, Node>([["", root]]);
  const dirOf = (path: string): Node => {
    const hit = index.get(path);
    if (hit) return hit;
    const cut = path.lastIndexOf("/");
    const parent = dirOf(cut < 0 ? "" : path.slice(0, cut));
    const node: Node = { name: path.slice(cut + 1), path, dirs: [], files: [] };
    parent.dirs.push(node);
    index.set(path, node);
    return node;
  };
  for (const it of items) {
    if (it.kind === "dir") dirOf(it.path);
    else {
      const cut = it.path.lastIndexOf("/");
      dirOf(cut < 0 ? "" : it.path.slice(0, cut)).files.push(it);
    }
  }
  const rank = (n: Node) => {
    const i = FOLDER_ORDER.indexOf(n.path);
    return i < 0 ? 100 : i;
  };
  const sort = (n: Node) => {
    n.dirs.sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name));
    n.files.sort((a, b) => fileRank(a) - fileRank(b) || a.name.localeCompare(b.name));
    n.dirs.forEach(sort);
  };
  sort(root);
  return root;
}

function fileRank(f: TreeItem): number {
  if (f.path === "project.md") return 0;
  if (f.path === "README.md") return 1;
  return 2;
}

export function fileIcon(path: string, size = 15) {
  const p = path.toLowerCase();
  if (p.endsWith(".md")) return <FileText size={size} />;
  if (p.endsWith(".canvas")) return <LayoutGrid size={size} />;
  if (/\.(ya?ml|json|jsonl)$/.test(p)) return <Braces size={size} />;
  if (/\.(png|jpe?g|gif|webp|svg|pdf)$/.test(p)) return <Image size={size} />;
  return <File size={size} />;
}

/** Label of a file: the item's title when it holds one, else the file name. */
export function fileLabel(f: TreeItem): string {
  if (f.path === "project.md") return "Project (project.md)";
  const t = f.entity?.title;
  return t && f.entity?.type !== "project" ? t : f.name;
}

export function FileTree({ slug, items, selected, onPick }: { slug: string; items: TreeItem[]; selected: string | null; onPick?: () => void }) {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<Set<string>>(() => {
    const s = new Set<string>();
    if (selected) {
      const parts = selected.split("/");
      // the folders above it (and the selected path itself, when it is a folder)
      for (let i = 1; i <= parts.length; i++) s.add(parts.slice(0, i).join("/"));
    }
    return s;
  });
  const needle = q.trim().toLowerCase();
  const shown = useMemo(() => {
    if (!needle) return items;
    const hits = items.filter((it) => it.kind === "file" && (it.path.toLowerCase().includes(needle) || (it.entity?.title ?? "").toLowerCase().includes(needle)));
    return hits;
  }, [items, needle]);
  const root = useMemo(() => build(shown), [shown]);
  const toggle = (path: string) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });

  const renderDir = (node: Node, depth: number) => (
    <ul role={depth === 0 ? "tree" : "group"} aria-label={depth === 0 ? "Project files" : undefined} className="space-y-px">
      {node.dirs.map((d) => {
        const isOpen = !!needle || open.has(d.path);
        const count = countFiles(d);
        return (
          <li key={d.path} role="treeitem" aria-expanded={isOpen} aria-selected={false}>
            <button
              type="button"
              onClick={() => toggle(d.path)}
              className="flex w-full items-center gap-1.5 rounded-md px-1.5 py-1 text-left text-sm text-fg hover:bg-subtle focus-visible:outline-2 focus-visible:outline-accent"
              style={{ paddingLeft: 6 + depth * 14 }}
            >
              {isOpen ? <ChevronDown size={14} className="shrink-0 text-muted" /> : <ChevronRight size={14} className="shrink-0 text-muted" />}
              {isOpen ? <FolderOpen size={15} className="shrink-0 text-accent" /> : <Folder size={15} className="shrink-0 text-accent" />}
              <span className="min-w-0 flex-1 truncate">{d.name}</span>
              <span className="text-xs text-muted tabular-nums">{count}</span>
            </button>
            {isOpen && renderDir(d, depth + 1)}
          </li>
        );
      })}
      {node.files.map((f) => {
        const active = f.path === selected;
        const label = fileLabel(f);
        return (
          <li key={f.path} role="treeitem" aria-selected={active}>
            <Link
              to={fileUrl(slug, f.path)}
              onClick={onPick}
              title={f.path}
              className={clsx(
                "flex items-center gap-1.5 rounded-md px-1.5 py-1 text-sm focus-visible:outline-2 focus-visible:outline-accent",
                active ? "bg-accent-soft font-medium text-fg" : "text-fg hover:bg-subtle",
              )}
              style={{ paddingLeft: 6 + depth * 14 + 18 }}
            >
              <span className={clsx("shrink-0", active ? "text-accent" : "text-muted")}>{fileIcon(f.path)}</span>
              <span className="min-w-0 flex-1 truncate">{label}</span>
              {f.problem && <TriangleAlert size={14} className="shrink-0 text-warn" aria-label="This file has a problem" />}
            </Link>
          </li>
        );
      })}
    </ul>
  );

  return (
    <div className="flex min-h-0 flex-col gap-2">
      <label className="relative block">
        <span className="sr-only">Filter files</span>
        <Search size={14} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted" aria-hidden />
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Filter files"
          className="h-8 w-full rounded-md border border-line bg-surface pr-2 pl-8 text-sm text-fg placeholder:text-muted focus:border-accent focus:outline-none"
        />
      </label>
      {shown.length === 0 ? <p className="px-2 py-4 text-sm text-muted">No file matches “{q}”.</p> : renderDir(root, 0)}
    </div>
  );
}

function countFiles(n: Node): number {
  return n.files.length + n.dirs.reduce((s, d) => s + countFiles(d), 0);
}
