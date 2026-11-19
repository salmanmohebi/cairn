import clsx from "clsx";
import { ArrowLeft, Check, Copy, Download, FileText, FolderTree } from "lucide-react";
import { useState } from "react";
import { Link, Navigate, useLocation, useParams, useSearchParams } from "react-router";
import { useProjectSlug } from "@/api/core";
import { exportZipUrl, fileUrl, useFileTree } from "@/api/files";
import { buttonClass, EmptyState, ErrorBox, PageHeader, PageSpinner } from "@/components";
import { FileTree } from "./FileTree";
import { FileView } from "./FileView";

/** Files (module S): the project folder. Every item is a Markdown file; open one to read it,
 * comment on it, edit its source or see its history. */
export default function FilesPage() {
  const slug = useProjectSlug();
  const params = useParams();
  const path = decodePath(params["*"]);
  const tree = useFileTree(slug);
  const [search] = useSearchParams();
  const location = useLocation();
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
        description="Every item of this project is a plain Markdown file. You can also open the folder in Obsidian or any editor."
        actions={
          <a href={exportZipUrl(slug)} className={buttonClass("secondary", "md")} download>
            <Download size={16} aria-hidden />
            Download .zip
          </a>
        }
      />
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
              <FileTree key={slug} slug={slug} items={tree.data.items} selected={path} />
              {tree.data.folder && <FolderPath folder={tree.data.folder} />}
            </div>
          </aside>
          <section className={clsx("min-w-0", path ? "block" : "hidden md:block")} aria-label="File">
            {path ? (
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
