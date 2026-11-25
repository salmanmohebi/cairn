import clsx from "clsx";
import { ArrowLeft, ArrowUpRight, Download, FilePen, FileText, Hash, History, Link2, Pencil, Plus, RotateCcw, Snowflake, Trash2 } from "lucide-react";
import { lazy, Suspense, useCallback, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { ApiError, errorMessage } from "@/api/client";
import { ENTITY_LABELS, useCanWrite, useProjectSlug, type EntityType } from "@/api/core";
import { conflictOf, useBacklinks, useDeleteDoc, useDoc, useDocVersion, useDocVersions, useSaveDoc, type Doc, type DocVersion } from "@/api/docs";
import { ActorBadge, actorName, Badge, Button, ButtonLink, DocumentView, EmptyState, EntityPageShell, ErrorBox, Markdown, PageSpinner, SideProp, Spinner, TimeAgo, useTabParam, type MenuItem } from "@/components";
import { EditorFallback } from "@/components/LazyMarkdownEditor";
import { HAS_LIVE } from "@/components/docview/LiveNumbers";
import { showUndoToast } from "@/components/UndoToast";
import { CheckNumbersModal } from "./numbers";
import { useFreezeNumbers } from "./proApi";
import { NewDocModal } from "./DocsPage";
import { ConfirmDialog, DiffView, KindBadge, KIND_LABELS, Segmented } from "./shared";

/** The source-mode editor (CodeMirror) loads only when someone opens it (PLAN A14). */
const DocEditor = lazy(() => import("./DocEditor").then((m) => ({ default: m.DocEditor })));

export default function DocPage() {
  const slug = useProjectSlug();
  const { docId } = useParams();
  const { data: doc, isLoading, error } = useDoc(slug, docId);
  const canWrite = useCanWrite(slug);
  const [tab, setTab] = useTabParam("read");

  if (isLoading) return <PageSpinner />;
  if (error || !doc) {
    if (error instanceof ApiError && error.status === 404)
      return (
        <EmptyState icon={<FileText />} title="Doc not found" action={<ButtonLink to={`/p/${slug}/docs`}>All docs</ButtonLink>}>
          This doc does not exist or was deleted.
        </EmptyState>
      );
    return <ErrorBox error={error ?? "Could not load this doc."} />;
  }
  if (tab === "edit" && canWrite)
    return (
      <Suspense fallback={<EditorFallback minHeight="60vh" />}>
        <DocEditor key={doc.id} doc={doc} projectSlug={slug} onClose={() => setTab("read")} />
      </Suspense>
    );
  return <DocView doc={doc} slug={slug} tab={tab === "history" ? "history" : "read"} setTab={setTab} canWrite={canWrite} />;
}

function DocView({ doc, slug, tab, setTab, canWrite }: { doc: Doc; slug: string; tab: "read" | "history"; setTab: (t: string) => void; canWrite: boolean }) {
  const navigate = useNavigate();
  const del = useDeleteDoc(slug);
  const save = useSaveDoc(slug, doc.id);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [checking, setChecking] = useState(false);
  const freeze = useFreezeNumbers(slug, doc.id);
  const [copied, setCopied] = useState(false);
  // the header's Edit button opens the in-place editor of the document view
  const [editing, setEditing] = useState(false);
  const target = useMemo(() => ({ type: "doc", id: doc.id }), [doc.id]);

  const copy = (text: string) => {
    navigator.clipboard?.writeText(text).then(
      () => {
        setCopied(true);
        window.setTimeout(() => setCopied(false), 1500);
      },
      () => undefined,
    );
  };

  // In-place edits (live editor, task boxes) save a new version with the version we read.
  const onEdit = useCallback(
    async (body: string) => {
      try {
        await save.mutateAsync({ base_version: doc.version, body, message: "" });
      } catch (err) {
        if (conflictOf(err)) throw new Error("Someone saved a new version meanwhile. Your text is not saved: use Source mode to combine both versions.");
        throw err;
      }
    },
    [save, doc.version],
  );

  const menuItems: MenuItem[] = [
    tab === "history"
      ? { label: "Back to the document", icon: <ArrowLeft size={14} />, onClick: () => setTab("read") }
      : { label: "History", icon: <History size={14} />, onClick: () => setTab("history") },
    { label: "Copy a link to paste in other docs", icon: <Link2 size={14} />, onClick: () => copy(`[[${doc.title}]]`) },
    // D5: numbers in the text that no run or result backs; freeze live numbers for a paper
    { label: "Check this doc", icon: <Hash size={14} />, onClick: () => setChecking(true) },
    // item 10: LaTeX macros of the live numbers, for the paper (stale ones are marked)
    ...(HAS_LIVE.test(doc.body)
      ? [
          {
            label: "Download numbers.tex",
            icon: <Download size={14} />,
            onClick: () => window.location.assign(`/api/projects/${slug}/numbers.tex?doc=${encodeURIComponent(doc.id)}`),
          },
        ]
      : []),
    ...(canWrite && HAS_LIVE.test(doc.body)
      ? [
          {
            label: "Freeze numbers",
            icon: <Snowflake size={14} />,
            onClick: () => {
              const before = { body: doc.body, version: doc.version };
              freeze.mutate(doc.version, {
                onSuccess: (r) =>
                  showUndoToast({
                    message: r.frozen ? `Froze ${r.frozen} live number${r.frozen === 1 ? "" : "s"}` : "No live numbers to freeze",
                    undo: r.frozen ? () => save.mutateAsync({ base_version: r.doc.version, body: before.body, message: `Undid freezing (back to version ${before.version})` }) : undefined,
                  }),
              });
            },
          },
        ]
      : []),
    ...(canWrite
      ? [
          { label: "Rename or change the kind", icon: <FilePen size={14} />, onClick: () => setTab("edit") },
          { label: "Delete doc", icon: <Trash2 size={14} />, danger: true, onClick: () => setConfirmDelete(true) },
        ]
      : []),
  ];

  return (
    <EntityPageShell
      projectSlug={slug}
      targetType="doc"
      targetId={doc.id}
      title={doc.title}
      badges={<KindBadge kind={doc.kind} />}
      subtitle={
        <span>
          Edited <TimeAgo date={doc.updated_at} />
          {doc.last_edited_by && <> by {actorName(doc.last_edited_by)}</>} · {doc.words.toLocaleString()} words
          {copied && <span className="ml-2 text-ok">Copied</span>}
        </span>
      }
      breadcrumbs={[{ label: "Docs", to: `/p/${slug}/docs` }, { label: doc.title }]}
      actions={
        canWrite &&
        tab === "read" &&
        !editing && (
          <Button icon={<Pencil size={15} />} onClick={() => setEditing(true)}>
            Edit
          </Button>
        )
      }
      moreItems={menuItems}
      side={<DocSide doc={doc} slug={slug} canWrite={canWrite} />}
    >
      {tab === "history" ? (
        <>
          {/* one way in ("…" > History), one way back */}
          <div className="flex flex-wrap items-center gap-2 border-b border-line pb-3">
            <History size={16} className="text-muted" aria-hidden />
            <h2 className="text-sm font-semibold text-fg">History · {doc.version === 1 ? "1 version" : `${doc.version} versions`}</h2>
            <Button size="sm" variant="ghost" icon={<ArrowLeft size={14} />} className="ml-auto" onClick={() => setTab("read")}>
              Back to the document
            </Button>
          </div>
          <DocHistory doc={doc} slug={slug} canWrite={canWrite} onRestored={() => setTab("read")} />
        </>
      ) : (
        <DocumentView
          projectSlug={slug}
          markdown={doc.body}
          target={target}
          editable={canWrite}
          onEdit={onEdit}
          title={doc.title}
          onSourceMode={() => setTab("edit")}
          showEdit={false}
          editing={editing}
          onEditingChange={setEditing}
          empty={
            <EmptyState icon={<FileText />} title="This doc is empty">
              {canWrite ? "Press Edit to start writing. " : ""}Write in Markdown. Link other docs with [[Title]] and other things with [[issue:12]] or [[run:name]].
            </EmptyState>
          }
        />
      )}

      {freeze.error && <ErrorBox error={freeze.error} />}
      <CheckNumbersModal open={checking} onClose={() => setChecking(false)} slug={slug} docId={doc.id} />
      <ConfirmDialog
        open={confirmDelete}
        title={`Delete "${doc.title}"?`}
        loading={del.isPending}
        error={del.error}
        onClose={() => setConfirmDelete(false)}
        onConfirm={() => del.mutate(doc.id, { onSuccess: () => navigate(`/p/${slug}/docs`, { replace: true }) })}
      >
        The doc, its {doc.version} version{doc.version === 1 ? "" : "s"} and its comments will be deleted. Links from other pages to it will stop working. This cannot be undone.
      </ConfirmDialog>
    </EntityPageShell>
  );
}

// ---------------------------------------------------------------- side column

function DocSide({ doc, slug, canWrite }: { doc: Doc; slug: string; canWrite: boolean }) {
  const { data, isLoading } = useBacklinks(slug, doc.id);
  const [newTitle, setNewTitle] = useState<string | null>(null);
  const missing = (data?.outgoing ?? []).filter((o) => !o.resolved);
  return (
    <>
      <section>
        <SideProp label="Kind">{KIND_LABELS[doc.kind]}</SideProp>
        <SideProp label="Version">{doc.version}</SideProp>
        <SideProp label="Words">{doc.words.toLocaleString()}</SideProp>
        <SideProp label="Created">
          <TimeAgo date={doc.created_at} />
        </SideProp>
        <SideProp label="By">
          <ActorBadge actor={doc.created_by} size="sm" />
        </SideProp>
        <SideProp label="Link with">
          <code className="rounded bg-subtle px-1 text-xs break-all">[[{doc.title}]]</code>
        </SideProp>
      </section>

      <section>
        <h3 className="mb-1.5 flex items-center gap-1.5 text-sm font-semibold text-muted">
          <ArrowUpRight size={13} className="rotate-180" aria-hidden /> Backlinks
        </h3>
        {isLoading ? (
          <Spinner size={14} />
        ) : !data?.backlinks.length ? (
          <p className="text-sm text-muted">No page links here yet. Write [[{doc.title}]] in another doc, a meeting or a comment.</p>
        ) : (
          <ul className="space-y-1">
            {data.backlinks.map((b) => (
              <li key={b.link_id} className="flex items-baseline gap-1.5 text-sm">
                <span className="shrink-0 text-xs text-muted">{ENTITY_LABELS[b.type as EntityType] ?? b.type}</span>
                <Link to={b.url} className="min-w-0 truncate font-medium text-accent hover:underline" title={b.title}>
                  {b.title}
                </Link>
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* Links that point to other items are in the Links panel below (B4). Only links to docs that
          do not exist yet stay here, so you can create them. */}
      {missing.length > 0 && (
        <section>
          <h3 className="mb-1.5 flex items-center gap-1.5 text-sm font-semibold text-muted">
            <Link2 size={13} aria-hidden /> Missing pages
          </h3>
          <ul className="space-y-1">
            {missing.map((o) => (
              <li key={o.raw} className="flex items-center gap-1.5 text-sm">
                <span className="min-w-0 truncate text-muted line-through decoration-muted/50" title="Not found in this project">
                  {o.type === "doc" ? o.key : `${o.type}:${o.key}`}
                </span>
                {canWrite && o.type === "doc" && (
                  <button type="button" onClick={() => setNewTitle(o.key)} className="ml-auto inline-flex shrink-0 items-center gap-0.5 text-xs font-medium text-accent hover:underline">
                    <Plus size={12} aria-hidden /> Create
                  </button>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
      {newTitle !== null && <NewDocModal key={newTitle} open onClose={() => setNewTitle(null)} slug={slug} initialTitle={newTitle} />}
    </>
  );
}

// ---------------------------------------------------------------- history

function DocHistory({ doc, slug, canWrite, onRestored }: { doc: Doc; slug: string; canWrite: boolean; onRestored: () => void }) {
  const { data, isLoading, error } = useDocVersions(slug, doc.id);
  const [selected, setSelected] = useState<number>(doc.version);
  const [mode, setMode] = useState<"changes" | "text">("changes");
  const [against, setAgainst] = useState<"previous" | "current">("previous");
  const sel = useDocVersion(slug, doc.id, selected);
  const otherN = against === "previous" ? selected - 1 : doc.version;
  const other = useDocVersion(slug, doc.id, otherN >= 1 && otherN !== selected ? otherN : null);
  const restore = useSaveDoc(slug, doc.id);
  const [confirm, setConfirm] = useState(false);
  const versions = data?.items ?? [];

  if (isLoading) return <Spinner label="Loading history" />;
  if (error) return <ErrorBox error={error} />;

  const meta = versions.find((v) => v.version === selected);
  const restoreError = restore.error ? (conflictOf(restore.error) ? "Someone saved a new version meanwhile. Reload the page and try again." : errorMessage(restore.error)) : null;

  return (
    <div className="grid gap-4 lg:grid-cols-[13rem_minmax(0,1fr)]">
      <ol className="max-h-56 space-y-1 overflow-y-auto rounded-lg border border-line bg-surface p-1 lg:max-h-[70vh]" aria-label="Versions">
        {versions.map((v, i) => (
          <li key={v.id}>
            <VersionButton v={v} prev={versions[i + 1]} active={v.version === selected} current={v.version === doc.version} onClick={() => setSelected(v.version)} />
          </li>
        ))}
      </ol>

      <div className="min-w-0 space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-sm font-semibold">
            Version {selected}
            {selected === doc.version && <span className="font-normal text-muted"> (current)</span>}
          </h3>
          {meta && (
            <span className="text-xs text-muted">
              {actorName(meta.author)} · <TimeAgo date={meta.created_at} />
            </span>
          )}
          <div className="ml-auto flex flex-wrap items-center gap-2">
            <Segmented
              label="Show"
              value={mode}
              onChange={setMode}
              options={[
                { id: "changes", label: "Changes" },
                { id: "text", label: "Text" },
              ]}
            />
            {canWrite && selected !== doc.version && (
              <Button size="sm" icon={<RotateCcw size={13} />} onClick={() => setConfirm(true)} disabled={!sel.data}>
                Restore
              </Button>
            )}
          </div>
        </div>
        {meta?.message && <p className="rounded-md bg-subtle px-3 py-1.5 text-sm text-fg">“{meta.message}”</p>}

        {sel.isLoading ? (
          <Spinner />
        ) : sel.error ? (
          <ErrorBox error={sel.error} />
        ) : sel.data && mode === "text" ? (
          <div className="rounded-lg border border-line bg-surface px-4 py-3 sm:px-6">
            {sel.data.title !== doc.title && <p className="mb-2 text-xs text-muted">Title then: {sel.data.title}</p>}
            {sel.data.body.trim() ? <Markdown projectSlug={slug}>{sel.data.body}</Markdown> : <p className="text-sm text-muted">Empty.</p>}
          </div>
        ) : sel.data ? (
          <>
            {selected !== doc.version && (
              <Segmented
                label="Compare with"
                value={against}
                onChange={setAgainst}
                options={[
                  { id: "previous", label: "vs previous version" },
                  { id: "current", label: "vs current version" },
                ]}
              />
            )}
            {otherN < 1 ? (
              <DiffView from="" to={sel.data.body} fromLabel="(nothing)" toLabel={`version ${selected}`} />
            ) : other.isLoading ? (
              <Spinner />
            ) : other.data ? (
              against === "previous" || selected === doc.version ? (
                <DiffView from={other.data.body} to={sel.data.body} fromLabel={`version ${other.data.version}`} toLabel={`version ${selected}`} />
              ) : (
                <DiffView from={sel.data.body} to={other.data.body} fromLabel={`version ${selected}`} toLabel={`current (version ${doc.version})`} />
              )
            ) : (
              <p className="text-sm text-muted">This is the current version.</p>
            )}
          </>
        ) : null}
      </div>

      <ConfirmDialog
        open={confirm}
        title={`Restore version ${selected}?`}
        confirmLabel="Restore"
        danger={false}
        loading={restore.isPending}
        error={restoreError}
        onClose={() => setConfirm(false)}
        onConfirm={() =>
          sel.data &&
          restore.mutate(
            { base_version: doc.version, body: sel.data.body, title: sel.data.title, kind: sel.data.kind, message: `Restored version ${selected}` },
            {
              onSuccess: () => {
                setConfirm(false);
                onRestored();
              },
            },
          )
        }
      >
        This saves the text of version {selected} as a new version ({doc.version + 1}). Nothing is lost: the history keeps every version.
      </ConfirmDialog>
    </div>
  );
}

function VersionButton({ v, prev, active, current, onClick }: { v: DocVersion; prev?: DocVersion; active: boolean; current: boolean; onClick: () => void }) {
  const delta = prev ? v.words - prev.words : v.words;
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={active ? "true" : undefined}
      className={clsx("w-full rounded-md px-2.5 py-1.5 text-left text-sm", active ? "bg-accent-soft text-fg" : "hover:bg-subtle")}
    >
      <span className="flex items-center gap-1.5">
        <span className="font-medium">v{v.version}</span>
        {current && <Badge tone="accent">current</Badge>}
        <span className={clsx("ml-auto text-xs tabular-nums", delta > 0 ? "text-ok" : delta < 0 ? "text-danger" : "text-muted")}>
          {delta > 0 ? `+${delta}` : delta} w
        </span>
      </span>
      <span className="block truncate text-xs text-muted">
        {actorName(v.author)} · <TimeAgo date={v.created_at} />
      </span>
      {v.message && <span className="block truncate text-xs text-muted italic">{v.message}</span>}
    </button>
  );
}
