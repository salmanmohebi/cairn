import { ArrowUpRight, Code2, Eye, FileWarning, History, Save, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { ApiError, errorMessage } from "@/api/client";
import { ENTITY_LABELS, type EntityType } from "@/api/core";
import { useRawFile, useSaveFile, type RawFile } from "@/api/files";
import { Badge, Button, ButtonLink, DocumentView, EmptyState, ErrorBox, PageSpinner, Tabs, useTabParam } from "@/components";
import { MarkdownEditor } from "@/pages/docs/MarkdownEditor";
import { HistoryPanel } from "./HistoryPanel";
import { fileIcon } from "./FileTree";
import { joinFrontMatter, MACHINE_KEYS, properties, splitFrontMatter } from "./frontMatter";

type Tab = "read" | "source" | "history";

/** One file of the project folder: Read (document view), Source (raw Markdown) and History. */
export function FileView({ slug, path }: { slug: string; path: string }) {
  const raw = useRawFile(slug, path);
  const [tab, setTab] = useTabParam("read");

  if (raw.isLoading) return <PageSpinner />;
  if (raw.error) {
    const err = raw.error;
    if (err instanceof ApiError && err.status === 404)
      return (
        <EmptyState icon={<FileWarning />} title="File not found">
          This file does not exist (any more). Pick another file on the left.
        </EmptyState>
      );
    if (err instanceof ApiError && err.status === 415)
      return (
        <EmptyState icon={fileIcon(path, 32)} title="Not a text file">
          This file cannot be shown here. Download the project as a .zip to open it.
        </EmptyState>
      );
    return <ErrorBox error={err} />;
  }
  const file = raw.data!;
  const isMd = /\.(md|markdown)$/i.test(path);
  const current = (["read", "source", "history"] as const).includes(tab as Tab) ? (tab as Tab) : "read";

  return (
    <div className="min-w-0 space-y-4">
      <FileHeader file={file} />
      {file.problem && (
        <div role="alert" className="flex gap-2.5 rounded-md border border-warn/30 bg-warn-soft px-3 py-2.5 text-sm text-warn">
          <FileWarning size={16} className="mt-0.5 shrink-0" aria-hidden />
          <p className="min-w-0 break-words">{file.problem}</p>
        </div>
      )}
      <Tabs
        value={current}
        onChange={setTab}
        tabs={[
          { id: "read", label: "Read", icon: <Eye size={14} /> },
          { id: "source", label: file.editable ? "Edit source" : "Source", icon: <Code2 size={14} /> },
          { id: "history", label: "History", icon: <History size={14} /> },
        ]}
      />
      {current === "history" ? (
        <HistoryPanel slug={slug} path={file.path} canRestore={file.editable} />
      ) : current === "source" ? (
        <SourceEditor key={file.sha256} slug={slug} file={file} onDone={() => setTab("read")} />
      ) : isMd ? (
        <ReadMarkdown slug={slug} file={file} />
      ) : (
        <pre className="overflow-x-auto rounded-md border border-line bg-surface p-4 font-mono text-xs leading-5 text-fg">{prettyText(file)}</pre>
      )}
    </div>
  );
}

function prettyText(file: RawFile): string {
  if (file.path.endsWith(".canvas") || file.path.endsWith(".json")) {
    try {
      return JSON.stringify(JSON.parse(file.content), null, 2);
    } catch {
      return file.content;
    }
  }
  return file.content;
}

function FileHeader({ file }: { file: RawFile }) {
  const parts = file.path.split("/");
  const e = file.entity;
  const label = e && e.type in ENTITY_LABELS ? ENTITY_LABELS[e.type as EntityType] : e?.type;
  return (
    <header className="space-y-2">
      <nav aria-label="File path" className="flex flex-wrap items-center gap-1 font-mono text-xs text-muted">
        {parts.map((p, i) => (
          <span key={i} className="inline-flex items-center gap-1">
            {i > 0 && <span aria-hidden>/</span>}
            <span className={i === parts.length - 1 ? "text-fg" : undefined}>{p}</span>
          </span>
        ))}
      </nav>
      <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
        <h2 className="min-w-0 text-lg font-semibold break-words text-fg">{e?.title && e.type !== "project" ? e.title : parts[parts.length - 1]}</h2>
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {e ? <Badge tone="accent">{label}</Badge> : file.free ? <Badge tone="info">Free note</Badge> : null}
          {e?.url && (
            <ButtonLink to={e.url} size="sm" icon={<ArrowUpRight size={14} />}>
              Open item
            </ButtonLink>
          )}
        </div>
      </div>
    </header>
  );
}

function ReadMarkdown({ slug, file }: { slug: string; file: RawFile }) {
  const { yaml, head, body } = useMemo(() => splitFrontMatter(file.content), [file.content]);
  const save = useSaveFile(slug);
  const props = useMemo(() => (yaml ? properties(yaml) : []), [yaml]);
  const target = file.entity && file.entity.type !== "project" ? { type: file.entity.type, id: file.entity.id } : { path: file.path };
  return (
    <div className="space-y-4">
      {props.length > 0 && <Properties items={props} />}
      <DocumentView
        projectSlug={slug}
        markdown={body}
        target={target}
        editable={file.editable}
        onEdit={(md) => save.mutateAsync({ path: file.path, content: joinFrontMatter(head, md), base_sha: file.sha256 })}
        historyHref={null}
        empty={<p className="text-sm text-muted">This file has no text yet.</p>}
      />
    </div>
  );
}

function Properties({ items }: { items: { key: string; value: string }[] }) {
  const human = items.filter((p) => !MACHINE_KEYS.has(p.key));
  const machine = items.filter((p) => MACHINE_KEYS.has(p.key));
  return (
    <details className="group rounded-md border border-line bg-surface" open={human.length <= 8}>
      <summary className="cursor-pointer px-3 py-2 text-xs font-medium text-muted select-none hover:text-fg">Properties ({items.length})</summary>
      <dl className="grid grid-cols-[minmax(6rem,auto)_minmax(0,1fr)] gap-x-4 gap-y-1 border-t border-line px-3 py-2 text-sm">
        {[...human, ...machine].map((p) => (
          <div key={p.key} className="contents">
            <dt className={MACHINE_KEYS.has(p.key) ? "text-xs text-muted" : "text-muted"}>{p.key}</dt>
            <dd className={MACHINE_KEYS.has(p.key) ? "font-mono text-xs break-all text-muted" : "break-words whitespace-pre-wrap text-fg"}>{p.value || "—"}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

function SourceEditor({ slug, file, onDone }: { slug: string; file: RawFile; onDone: () => void }) {
  const [text, setText] = useState(file.content);
  const save = useSaveFile(slug);
  const [warnings, setWarnings] = useState<string[]>([]);
  const dirty = text !== file.content;

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  if (!file.editable)
    return <pre className="overflow-x-auto rounded-md border border-line bg-surface p-4 font-mono text-xs leading-5 whitespace-pre-wrap text-fg">{file.content}</pre>;

  const onSave = () =>
    save.mutate(
      { path: file.path, content: text, base_sha: file.sha256 },
      {
        onSuccess: (r) => {
          setWarnings(r.warnings);
          if (!r.warnings.length) onDone();
        },
      },
    );
  const conflict = save.error instanceof ApiError && save.error.status === 409;
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted">
        The header between the <code>---</code> lines holds the properties. Keep the <code>id:</code> line. Cairn checks the file before it saves it.
      </p>
      <div className="overflow-hidden rounded-md border border-line">
        <MarkdownEditor value={text} onChange={setText} projectSlug={slug} onSave={onSave} minHeight="22rem" ariaLabel="File source" />
      </div>
      {save.error && (
        <div role="alert" className="rounded-md border border-danger/30 bg-danger-soft px-3 py-2 text-sm text-danger">
          {errorMessage(save.error)}
          {conflict && " Copy your text, then reload the page to see the new version."}
        </div>
      )}
      {warnings.length > 0 && (
        <div role="status" className="rounded-md border border-warn/30 bg-warn-soft px-3 py-2 text-sm text-warn">
          Saved, but: {warnings.join(" ")}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="primary" icon={<Save size={14} />} onClick={onSave} loading={save.isPending} disabled={!dirty}>
          Save
        </Button>
        <Button variant="ghost" icon={<X size={14} />} onClick={() => (dirty ? setText(file.content) : onDone())}>
          {dirty ? "Undo changes" : "Close"}
        </Button>
        {dirty && <span className="text-xs text-muted">Unsaved changes · Ctrl/Cmd+S saves</span>}
      </div>
    </div>
  );
}
