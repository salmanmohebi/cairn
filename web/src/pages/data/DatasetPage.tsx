import { Bug, Database, ExternalLink, FileStack, Footprints, MessageSquare, MoreHorizontal, Pencil, Plus, ScrollText, StickyNote, Trash, TriangleAlert, Workflow } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { ApiError } from "@/api/client";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { DATASET_ROLES, DATASET_STATUSES, useDataset, useDeleteDataset, useIssues, useUpdateDataset, type Dataset, type DatasetRole, type DatasetStatus } from "@/api/data";
import {
  ActorBadge,
  Badge,
  Button,
  ButtonLink,
  CommentsPanel,
  EmptyState,
  EntityPageShell,
  IssuesAlert,
  ErrorBox,
  Menu,
  PageSpinner,
  StatusBadge,
  Tabs,
  TimeAgo,
  useTabParam,
  uniqueIssues,
} from "@/components";
import { openLogStep } from "@/layout/logStep";
import { PropertiesPanel } from "@/components/PropertiesPanel";
import { AnnotationsPanel } from "./AnnotationsPanel";
import { DatasetCardEditor, DatasetCardView } from "./DatasetCard";
import { DatasetFormModal } from "./DatasetForm";
import { IssueFormModal } from "./IssueForm";
import { IssueList } from "./IssuesPage";
import { PipelineGraph } from "./PipelineGraph";
import { PointersPanel, PointerStatusSummary } from "./PointersPanel";

function IssuesTab({ slug, dataset, canWrite }: { slug: string; dataset: Dataset; canWrite: boolean }) {
  const [showClosed, setShowClosed] = useState(false);
  const [reporting, setReporting] = useState(false);
  const { data, isLoading, error } = useIssues(slug, { affects_type: "dataset", affects_id: dataset.id, status: showClosed ? undefined : "active" });
  const items = data?.items ?? [];
  const upstream = uniqueIssues(dataset.open_issues).filter((h) => h.depth > 0);
  return (
    <div className="space-y-3">
      <IssuesAlert hits={upstream} noun="dataset" />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <label className="inline-flex items-center gap-2 text-sm text-muted">
          <input type="checkbox" checked={showClosed} onChange={(e) => setShowClosed(e.target.checked)} className="accent-[var(--color-accent)]" />
          Show fixed and closed issues
        </label>
        {canWrite && (
          <Button size="sm" variant="primary" icon={<Plus size={14} />} onClick={() => setReporting(true)}>
            Report an issue
          </Button>
        )}
      </div>
      {error ? (
        <ErrorBox error={error} />
      ) : isLoading ? (
        <PageSpinner />
      ) : items.length === 0 ? (
        <EmptyState icon={<Bug />} title={showClosed ? "No issues" : upstream.length > 0 ? "No open issues on this dataset itself" : "No open issues"}>
          Issues listed here affect this dataset or one of its pointers. Found something wrong in the data? Report it, so others know.
        </EmptyState>
      ) : (
        <IssueList slug={slug} issues={items} />
      )}
      <IssueFormModal open={reporting} onClose={() => setReporting(false)} projectSlug={slug} affects={[{ type: "dataset", id: dataset.id, title: dataset.name }]} />
    </div>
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
  const [tab, setTab] = useTabParam("card");
  const [editing, setEditing] = useState(false);
  const [editingCard, setEditingCard] = useState(false);

  if (isLoading) return <PageSpinner />;
  if (error || !ds)
    return (
      <div className="space-y-4">
        <ErrorBox error={error ?? "Dataset not found"} title={error instanceof ApiError && error.status === 404 ? "This dataset does not exist or was removed" : undefined} />
        <ButtonLink to={`/p/${slug}/datasets`}>Back to data</ButtonLink>
      </div>
    );

  const tabs = [
    { id: "card", label: "Card", icon: <ScrollText size={14} /> },
    { id: "pointers", label: "Pointers", icon: <FileStack size={14} />, count: ds.pointer_count },
    { id: "pipeline", label: "Pipeline", icon: <Workflow size={14} /> },
    { id: "issues", label: "Issues", icon: <Bug size={14} />, count: ds.open_issue_count || undefined },
    { id: "annotations", label: "Annotations", icon: <StickyNote size={14} />, count: ds.annotation_count || undefined },
    { id: "comments", label: "Comments", icon: <MessageSquare size={14} /> },
  ];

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
      breadcrumbs={[{ label: "Data", to: `/p/${slug}/datasets` }, { label: ds.slug }]}
      badges={
        <>
          <Badge tone="info">{ds.role}</Badge>
          <StatusBadge status={ds.status} />
          {ds.version && <Badge>{ds.version}</Badge>}
          {ds.open_issue_count > 0 && (
            <button type="button" onClick={() => setTab("issues")}>
              <Badge tone="danger" icon={<Bug size={11} />}>
                {ds.open_issue_count} open issue{ds.open_issue_count === 1 ? "" : "s"}
              </Badge>
            </button>
          )}
        </>
      }
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-1">
          Added by <ActorBadge actor={ds.created_by} size="sm" /> <TimeAgo date={ds.created_at} />
        </span>
      }
      actions={
        canWrite && (
          <>
            <Button icon={<Pencil size={14} />} onClick={() => setEditing(true)}>
              Edit
            </Button>
            <Menu
              label="More actions"
              trigger={
                <span className="inline-flex h-9 w-9 items-center justify-center rounded-md border border-line bg-surface text-muted hover:bg-subtle">
                  <MoreHorizontal size={16} />
                </span>
              }
              items={[
                { label: "Edit card", icon: <ScrollText size={14} />, onClick: () => (setTab("card"), setEditingCard(true)) },
                { label: "Log a step that used it", icon: <Footprints size={14} />, onClick: () => openLogStep({ stage: "data", inputs: [{ type: "dataset", id: ds.id, title: ds.name }] }) },
                { divider: true },
                {
                  label: "Delete dataset",
                  icon: <Trash size={14} />,
                  danger: true,
                  onClick: () =>
                    window.confirm(`Delete "${ds.name}" with its ${ds.pointer_count} pointers and annotations? The data itself is not touched. The log keeps a record.`) &&
                    del.mutate(ds.id, { onSuccess: () => navigate(`/p/${slug}/datasets`) }),
                },
              ]}
            />
          </>
        )
      }
      showComments={false}
      side={
        <>
          <PropertiesPanel
            title="Dataset properties"
            canEdit={canWrite}
            saving={update.isPending}
            rows={[
              { label: "Short name", value: <code className="font-mono text-meta">{ds.slug}</code> },
              { label: "Role", value: ds.role, edit: { type: "select", value: ds.role, options: DATASET_ROLES.map((r) => ({ value: r, label: r })), onChange: (v) => update.mutate({ role: v as DatasetRole }) } },
              { label: "Status", value: <StatusBadge status={ds.status} />, edit: { type: "select", value: ds.status, options: DATASET_STATUSES.map((st) => ({ value: st, label: st })), onChange: (v) => update.mutate({ status: v as DatasetStatus }) } },
              { label: "License", hidden: !ds.license && !canWrite, edit: { type: "text", value: ds.license, placeholder: "e.g. CC-BY-4.0", onChange: (v) => update.mutate({ license: v.trim() }) } },
              { label: "Version", hidden: !ds.version && !canWrite, edit: { type: "text", value: ds.version, placeholder: "e.g. v2.1", onChange: (v) => update.mutate({ version: v.trim() }) } },
              {
                label: "Source",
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
              {
                label: "Pointers",
                value: (
                  <button type="button" onClick={() => setTab("pointers")} className="text-left">
                    <PointerStatusSummary counts={ds.pointer_status} />
                  </button>
                ),
              },
              { label: "Updated", value: <TimeAgo date={ds.updated_at} /> },
            ]}
          />
          {(del.error || update.error) && <ErrorBox error={del.error ?? update.error} className="mt-2" />}
        </>
      }
    >
      {ds.status === "deprecated" && (
        <div className="flex items-start gap-2 rounded-lg border border-danger/30 bg-danger-soft p-3 text-sm text-danger">
          <TriangleAlert size={16} className="mt-0.5 shrink-0" aria-hidden />
          <p>This dataset is deprecated. Do not use it for new work. Check the issues and comments to see what replaced it.</p>
        </div>
      )}
      {tab !== "issues" && <IssuesAlert hits={uniqueIssues(ds.open_issues).filter((h) => h.depth > 0)} noun="dataset" />}
      <Tabs tabs={tabs} value={tab} onChange={(t) => (setTab(t), setEditingCard(false))} />
      <div className="pt-1">
        {tab === "card" &&
          (editingCard ? (
            <DatasetCardEditor dataset={ds} projectSlug={slug} onDone={() => setEditingCard(false)} />
          ) : (
            <DatasetCardView dataset={ds} projectSlug={slug} canWrite={canWrite} onEdit={() => setEditingCard(true)} />
          ))}
        {tab === "pointers" && <PointersPanel projectSlug={slug} ownerType="dataset" ownerId={ds.id} />}
        {tab === "pipeline" && (
          <div className="space-y-3">
            {canWrite && (
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-sm text-muted">Steps that made or used this dataset. Log yours so others can follow the trail.</p>
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" icon={<Footprints size={14} />} onClick={() => openLogStep({ stage: "data", outputs: [{ type: "dataset", id: ds.id, title: ds.name }] })}>
                    Log a step that made it
                  </Button>
                  <Button size="sm" variant="primary" icon={<Plus size={14} />} onClick={() => openLogStep({ inputs: [{ type: "dataset", id: ds.id, title: ds.name }] })}>
                    Log a step that used it
                  </Button>
                </div>
              </div>
            )}
            <PipelineGraph projectSlug={slug} datasetId={ds.id} />
          </div>
        )}
        {tab === "issues" && <IssuesTab slug={slug} dataset={ds} canWrite={canWrite} />}
        {tab === "annotations" && <AnnotationsPanel projectSlug={slug} targetType="dataset" targetId={ds.id} includePointers />}
        {tab === "comments" && <CommentsPanel projectSlug={slug} targetType="dataset" targetId={ds.id} />}
        {!["card", "pointers", "pipeline", "issues", "annotations", "comments"].includes(tab) && (
          <p className="text-sm text-muted">
            Unknown tab. <Link to={`/p/${slug}/datasets/${ds.id}`} className="text-accent hover:underline">Show the card</Link>.
          </p>
        )}
      </div>
      <DatasetFormModal open={editing} onClose={() => setEditing(false)} projectSlug={slug} dataset={ds} />
    </EntityPageShell>
  );
}
