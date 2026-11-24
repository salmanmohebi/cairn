import clsx from "clsx";
import { ArrowLeft, Check, Copy, Download, FilePlus, FileText, Folder, FolderTree } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Link, Navigate, useLocation, useNavigate, useParams, useSearchParams } from "react-router";
import { useCanWrite, useProject, useProjectSlug } from "@/api/core";
import { exportZipUrl, fileUrl, useFileTree, useSaveFile, type TreeItem } from "@/api/files";
import { Button, buttonClass, EmptyState, ErrorBox, Input, Modal, PageHeader, PageSpinner } from "@/components";
import { FileTree, fileIcon } from "./FileTree";
import { FileView } from "./FileView";

/** All files (Docs › All files): the project folder. Every item is a Markdown file; open one to
 * read it, comment on it, edit its source or see its history. Files of removed parts (story,
 * boards, presentations) stay here. The folder path on the server is shown to owners only. */
export default function FilesPage() {
  const slug = useProjectSlug();
  const params = useParams();
  const path = decodePath(params["*"]);
  const tree = useFileTree(slug);
  const [search] = useSearchParams();
  const location = useLocation();
  const canWrite = useCanWrite(slug);
  const isOwner = useProject(slug).data?.my_role === "owner";
  const [creating, setCreating] = useState(false);
  // /files/<folder> (also the old /presentations, /story and /boards links): open the folder,
  // not a file. A path is a folder when the tree has it as one, or when it has no extension.
  const items = tree.data?.items ?? [];
  const folder =
    path && (items.some((it) => it.kind === "dir" && it.path === path) || (!items.some((it) => it.path === path) && !/\.[A-Za-z0-9]+$/.test(path)))
      ? path.replace(/\/+$/, "")
      : null;
  const folderFiles = folder ? items.filter((it) => it.kind === "file" && it.path.startsWith(`${folder}/`)) : [];
  // old form /files?path=<path>&tab=history (links from the document view): go to /files/<path>
  const queryPath = search.get("path");
  if (!path && queryPath) {
    const tab = search.get("tab") === "history" ? "history" : undefined;
    return <Navigate replace to={fileUrl(slug, queryPath, tab)} state={location.state} />;
  }

  return (
    <div>
      <PageHeader
        title="All files"
        breadcrumbs={[{ label: "Docs", to: `/p/${slug}/docs` }, { label: "All files" }]}
        description="Every item of this project is a plain Markdown file. You can also open the folder in Obsidian or any editor."
        actions={
          <>
            {canWrite && (
              <Button icon={<FilePlus size={16} />} onClick={() => setCreating(true)}>
                New note
              </Button>
            )}
            <a href={exportZipUrl(slug)} className={buttonClass("secondary", "md")} download>
              <Download size={16} aria-hidden />
              Download .zip
            </a>
          </>
        }
      />
      {creating && <NewNoteModal slug={slug} onClose={() => setCreating(false)} />}
      {tree.isLoading ? (
        <PageSpinner />
      ) : tree.error ? (
        <ErrorBox error={tree.error} />
      ) : !tree.data?.exists || tree.data.items.length === 0 ? (
        <EmptyState icon={<FolderTree />} title="No files yet">
          The project folder is written when the project changes. Add an idea or a task and come back.
        </EmptyState>
      ) : (
        <div className="grid gap-6 md:grid-cols-[17rem_minmax(0,1fr)] xl:grid-cols-[19rem_minmax(0,1fr)]">
          <aside className={clsx("min-w-0 md:block", path ? "hidden" : "block")} aria-label="Folder">
            <div className="md:sticky md:top-4 md:max-h-[calc(100vh-6rem)] md:overflow-y-auto md:pr-1">
              <FileTree key={`${slug}:${folder ?? ""}`} slug={slug} items={tree.data.items} selected={path} />
              {isOwner && tree.data.folder && <FolderPath folder={tree.data.folder} />}
            </div>
          </aside>
          <section className={clsx("min-w-0", path ? "block" : "hidden md:block")} aria-label="File">
            {folder ? (
              <FolderView slug={slug} folder={folder} files={folderFiles} />
            ) : path ? (
              <>
                <Link to={`/p/${slug}/files`} className="mb-3 inline-flex items-center gap-1 text-sm text-muted hover:text-fg md:hidden">
                  <ArrowLeft size={14} aria-hidden />
                  All files
                </Link>
                <FileView key={path} slug={slug} path={path} />
              </>
            ) : (
              <EmptyState icon={<FileText />} title="Pick a file">
                Open a file on the left to read it, comment on it, or see who changed what.
              </EmptyState>
            )}
          </section>
        </div>
      )}
    </div>
  );
}

/** A folder: its files as a list (the tree on the left opens it too). */
function FolderView({ slug, folder, files }: { slug: string; folder: string; files: TreeItem[] }) {
  return (
    <div>
      <Link to={`/p/${slug}/files`} className="mb-3 inline-flex items-center gap-1 text-sm text-muted hover:text-fg md:hidden">
        <ArrowLeft size={14} aria-hidden />
        All files
      </Link>
      <h2 className="mb-1 flex items-center gap-2 text-base font-semibold text-fg">
        <Folder size={16} className="text-muted" aria-hidden />
        {folder}
      </h2>
      {files.length === 0 ? (
        <p className="text-sm text-muted">This folder is empty, or it does not exist in this project.</p>
      ) : (
        <>
          <p className="mb-3 text-sm text-muted">{files.length === 1 ? "1 file" : `${files.length} files`}</p>
          <ul className="divide-y divide-line border-y border-line">
            {files.map((f) => (
              <li key={f.path}>
                <Link to={fileUrl(slug, f.path)} className="flex items-center gap-2 py-2 text-sm text-fg hover:text-accent">
                  {fileIcon(f.path)}
                  <span className="min-w-0 truncate">{f.entity?.title || f.path.slice(folder.length + 1)}</span>
                </Link>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

/** "Field trip, 12 May" -> "field-trip-12-may" */
function slugify(text: string): string {
  return (
    text
      .toLowerCase()
      .normalize("NFKD")
      .replace(/[\u0300-\u036f]/g, "")
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 60) || "note"
  );
}

/** A free Markdown note (not an item): notes/<name>.md, with the title as its first heading. */
function NewNoteModal({ slug, onClose }: { slug: string; onClose: () => void }) {
  const save = useSaveFile(slug);
  const navigate = useNavigate();
  const [title, setTitle] = useState("");
  const [path, setPath] = useState("");
  const auto = `notes/${slugify(title)}.md`;
  const target = (path.trim() || auto).replace(/^\/+/, "");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const file = target.endsWith(".md") ? target : `${target}.md`;
    save.mutate({ path: file, content: `# ${title.trim() || "New note"}\n\n`, base_sha: null }, { onSuccess: () => navigate(fileUrl(slug, file)) });
  };
  return (
    <Modal open onClose={onClose} title="New note" size="md">
      <form onSubmit={submit} className="space-y-4">
        <p className="text-sm text-muted">
          A free Markdown file in the project folder, for notes that are not an idea, task or doc. It shows here, people can comment on it, and
          search finds it.
        </p>
        <Input label="Title" required autoFocus value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Field trip notes" />
        <Input label="File" value={path} onChange={(e) => setPath(e.target.value)} placeholder={auto} hint="Path inside the project folder. Leave empty to use the one shown." />
        <ErrorBox error={save.error} />
        <div className="flex justify-end gap-2">
          <Button type="button" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" loading={save.isPending}>
            Create
          </Button>
        </div>
      </form>
    </Modal>
  );
}

function decodePath(raw: string | undefined): string | null {
  if (!raw) return null;
  try {
    return raw
      .split("/")
      .map((p) => decodeURIComponent(p))
      .join("/");
  } catch {
    return raw;
  }
}

function FolderPath({ folder }: { folder: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="mt-4 rounded-md border border-line bg-subtle p-2.5 text-xs text-muted">
      <p className="mb-1 font-medium text-fg">Folder on the server</p>
      <div className="flex items-start gap-1.5">
        <code className="min-w-0 flex-1 font-mono break-all">{folder}</code>
        <button
          type="button"
          className="shrink-0 rounded p-0.5 hover:bg-surface hover:text-fg"
          aria-label="Copy the folder path"
          onClick={() => {
            void navigator.clipboard?.writeText(folder).then(() => {
              setCopied(true);
              setTimeout(() => setCopied(false), 1500);
            });
          }}
        >
          {copied ? <Check size={14} /> : <Copy size={14} />}
        </button>
      </div>
    </div>
  );
}
