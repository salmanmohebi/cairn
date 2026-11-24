import { Bug, Database, ExternalLink, Footprints, Pencil, Trash, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { ApiError } from "@/api/client";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { DATASET_ROLES, DATASET_STATUSES, useDataset, useDeleteDataset, useUpdateDataset, type Dataset, type DatasetRole, type DatasetStatus } from "@/api/data";
import { ActorBadge, Button, ButtonLink, ConfirmDialog, DocumentView, EntityPageShell, ErrorBox, IssuesAlert, PageSpinner, StatusBadge, TimeAgo, uniqueIssues } from "@/components";
import { openLogStep } from "@/layout/logStep";
import { openReportIssue } from "@/layout/reportIssue";
import { DataChain } from "./DataChain";
import { DatasetCardEditor, DatasetCardView } from "./DatasetCard";
import { DatasetFormModal } from "./DatasetForm";
import { PipelineGraph } from "./PipelineGraph";
import { PointersPanel, PointerStatusSummary } from "./PointersPanel";

/** One calm page (no tabs): the description with comments in the margin, the card details as
 * plain rows, open issues; where the data lives and the pipeline open on demand. */
function DatasetBody({ slug, ds, canWrite, editingCard, setEditingCard, onSave }: { slug: string; ds: Dataset; canWrite: boolean; editingCard: boolean; setEditingCard: (on: boolean) => void; onSave: (description: string) => Promise<unknown> }) {
  const own = uniqueIssues(ds.open_issues).filter((h) => h.depth === 0);
  if (editingCard) return <DatasetCardEditor dataset={ds} projectSlug={slug} onDone={() => setEditingCard(false)} />;
  return (
    <div className="space-y-8">
      {/* the one text body: the description (the card summary when there is no description) */}
      <DocumentView
        projectSlug={slug}
        markdown=""
        target={{ type: "dataset", id: ds.id }}
        variant="plain"
        editable={canWrite}
        showEdit={false}
        sections={[{ markdown: ds.description, onEdit: onSave, empty: <p className="text-sm text-muted italic">{ds.card?.summary?.trim() ? ds.card.summary : "No description yet."}</p> }]}
      />
      <DatasetCardView dataset={ds} projectSlug={slug} />
      {own.length > 0 && (
        <section>
          <h2 className="mb-2 text-sm font-semibold text-muted">Open issues</h2>
          <ul className="space-y-1">
            {own.map((h) => (
              <li key={h.issue.id} className="flex items-center gap-2 text-sm">
                <Link to={h.issue.url} className="min-w-0 truncate text-accent hover:underline">
                  {h.issue.title}
                </Link>
                {h.issue.status && <StatusBadge status={h.issue.status} />}
              </li>
            ))}
          </ul>
        </section>
      )}
      {/* the chain data -> runs -> results */}
      <DataChain slug={slug} datasetId={ds.id} />
      <More title={`Where the data lives (${ds.pointer_count})`}>
        <PointersPanel projectSlug={slug} ownerType="dataset" ownerId={ds.id} />
      </More>
      <More title="Pipeline">
        <PipelineGraph projectSlug={slug} datasetId={ds.id} />
      </More>
    </div>
  );
}

/** A part of the page that opens on demand. */
function More({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <details className="group">
      <summary className="inline-flex cursor-pointer list-none items-center gap-1.5 text-sm font-semibold text-muted select-none hover:text-fg [&::-webkit-details-marker]:hidden">
        {title}
        <span className="font-normal text-accent group-open:hidden">Show</span>
        <span className="hidden font-normal text-accent group-open:inline">Hide</span>
      </summary>
      <div className="mt-3">{children}</div>
    </details>
  );
}

export default function DatasetPage() {
  const slug = useProjectSlug();
  const { datasetId } = useParams();
  const navigate = useNavigate();
  const canWrite = useCanWrite(slug);
  const { data: ds, isLoading, error } = useDataset(slug, datasetId);
  const del = useDeleteDataset(slug);
  const update = useUpdateDataset(slug, ds?.id ?? datasetId ?? "");
  const [editing, setEditing] = useState(false);
  const [editingCard, setEditingCard] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  if (isLoading) return <PageSpinner />;
  if (error || !ds)
    return (
      <div className="space-y-4">
        <ErrorBox error={error ?? "Dataset not found"} title={error instanceof ApiError && error.status === 404 ? "This dataset does not exist or was removed" : undefined} />
        <ButtonLink to={`/p/${slug}/datasets`}>Back to data</ButtonLink>
      </div>
    );

  return (
    <EntityPageShell
      projectSlug={slug}
      targetType="dataset"
      targetId={ds.id}
      title={
        <span className="inline-flex items-center gap-2">
          <Database size={20} className="shrink-0 text-muted" aria-hidden />
          {ds.name}
        </span>
      }
      breadcrumbs={[{ label: "Data", to: `/p/${slug}/datasets` }, { label: ds.name }]}
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-1">
          Added by <ActorBadge actor={ds.created_by} size="sm" /> <TimeAgo date={ds.created_at} />
        </span>
      }
      actions={
        canWrite && (
          <Button icon={<Pencil size={15} />} onClick={() => setEditing(true)}>
            Edit
          </Button>
        )
      }
      moreItems={
        canWrite
          ? [
              { label: "Report an issue", icon: <Bug size={14} />, onClick: () => openReportIssue({ affects: [{ type: "dataset", id: ds.id, title: ds.name }] }) },
              { label: "Log a step that used it", icon: <Footprints size={14} />, onClick: () => openLogStep({ stage: "data", inputs: [{ type: "dataset", id: ds.id, title: ds.name }] }) },
              { label: "Delete dataset", icon: <Trash size={14} />, danger: true, onClick: () => setConfirmDelete(true) },
            ]
          : undefined
      }
      properties={{
        canEdit: canWrite,
        saving: update.isPending,
        rows: [
          { label: "Short name", value: <code className="font-mono text-meta">{ds.slug}</code> },
          { label: "Role", inline: true, value: ds.role, edit: { type: "select", value: ds.role, options: DATASET_ROLES.map((r) => ({ value: r, label: r })), onChange: (v) => update.mutate({ role: v as DatasetRole }) } },
          { label: "Status", value: <StatusBadge status={ds.status} />, edit: { type: "select", value: ds.status, options: DATASET_STATUSES.map((st) => ({ value: st, label: st })), onChange: (v) => update.mutate({ status: v as DatasetStatus }) } },
          { label: "License", hidden: !ds.license && !canWrite, value: ds.license || undefined, edit: { type: "text", value: ds.license, placeholder: "e.g. CC-BY-4.0", onChange: (v) => update.mutate({ license: v.trim() }) } },
          { label: "Version", inline: true, hidden: !ds.version && !canWrite, value: ds.version || undefined, edit: { type: "text", value: ds.version, placeholder: "e.g. v2.1", onChange: (v) => update.mutate({ version: v.trim() }) } },
          {
            label: "Source",
            inline: true,
            hidden: !ds.source_url,
            value: /^https?:\/\//.test(ds.source_url) ? (
              <a href={ds.source_url} target="_blank" rel="noreferrer noopener" className="inline-flex max-w-full items-center gap-1 text-accent hover:underline">
                <span className="truncate">{ds.source_url.replace(/^https?:\/\//, "")}</span>
                <ExternalLink size={12} className="shrink-0" aria-hidden />
              </a>
            ) : (
              <span className="break-all">{ds.source_url}</span>
            ),
          },
          { label: "Paths", value: <PointerStatusSummary counts={ds.pointer_status} /> },
          { label: "Updated", value: <TimeAgo date={ds.updated_at} /> },
        ],
      }}
    >
      {update.error && <ErrorBox error={update.error} />}
      {ds.status === "deprecated" && (
        <div className="flex items-start gap-2 rounded-lg border border-danger/30 bg-danger-soft p-3 text-sm text-danger">
          <TriangleAlert size={16} className="mt-0.5 shrink-0" aria-hidden />
          <p>This dataset is deprecated. Do not use it for new work. Check the issues and comments to see what replaced it.</p>
        </div>
      )}
      <IssuesAlert hits={uniqueIssues(ds.open_issues).filter((h) => h.depth > 0)} noun="dataset" />
      <DatasetBody slug={slug} ds={ds} canWrite={canWrite} editingCard={editingCard} setEditingCard={setEditingCard} onSave={(description) => update.mutateAsync({ description })} />
      <DatasetFormModal open={editing} onClose={() => setEditing(false)} projectSlug={slug} dataset={ds} onEditCard={() => setEditingCard(true)} />
      <ConfirmDialog
        open={confirmDelete}
        title="Delete this dataset?"
        loading={del.isPending}
        error={del.error}
        onConfirm={() => del.mutate(ds.id, { onSuccess: () => navigate(`/p/${slug}/datasets`) })}
        onClose={() => setConfirmDelete(false)}
      >
        “{ds.name}” and its {ds.pointer_count} paths are removed from Cairn. The data itself is not touched, and the log keeps a record.
      </ConfirmDialog>
    </EntityPageShell>
  );
}
