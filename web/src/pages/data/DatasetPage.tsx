import { Bug, Database, ExternalLink, FileStack, Footprints, MessageSquare, Pencil, Plus, ScrollText, StickyNote, Trash, TriangleAlert, Workflow } from "lucide-react";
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
  DocumentView,
  EmptyState,
  EntityPageShell,
  IssuesAlert,
  ErrorBox,
  PageSpinner,
  StatusBadge,
  Tabs,
  TimeAgo,
  useTabParam,
  uniqueIssues,
} from "@/components";
import { openLogStep } from "@/layout/logStep";
import { openReportIssue } from "@/layout/reportIssue";
import { useLite } from "@/layout/lite";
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

/** Lite: one calm page (no tabs): the description with notes in the margin, the card as plain
 * rows, where the data lives, open issues; the pipeline and marked parts open on demand. */
function LiteDataset({ slug, ds, canWrite, editingCard, setEditingCard, onSave }: { slug: string; ds: Dataset; canWrite: boolean; editingCard: boolean; setEditingCard: (on: boolean) => void; onSave: (description: string) => Promise<unknown> }) {
  const own = uniqueIssues(ds.open_issues).filter((h) => h.depth === 0);
  if (editingCard) return <DatasetCardEditor dataset={ds} projectSlug={slug} onDone={() => setEditingCard(false)} />;
  return (
    <div className="space-y-8">
      <DocumentView
        projectSlug={slug}
        markdown=""
        target={{ type: "dataset", id: ds.id }}
        variant="plain"
        editable={canWrite}
        showEdit={false}
        lite
        sections={[{ markdown: ds.description, onEdit: onSave, empty: <p className="text-sm text-muted italic">No description yet.</p> }]}
      />
      <DatasetCardView dataset={{ ...ds, description: "" }} projectSlug={slug} canWrite={canWrite} onEdit={() => setEditingCard(true)} lite />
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
      <LiteMore title={`Where the data lives (${ds.pointer_count} ${ds.pointer_count === 1 ? "place" : "places"})`}>
        <PointersPanel projectSlug={slug} ownerType="dataset" ownerId={ds.id} />
      </LiteMore>
      <LiteMore title="Pipeline">
        <PipelineGraph projectSlug={slug} datasetId={ds.id} />
      </LiteMore>
      {ds.annotation_count > 0 && (
        <LiteMore title={`Marked parts of the data (${ds.annotation_count})`}>
          <AnnotationsPanel projectSlug={slug} targetType="dataset" targetId={ds.id} includePointers />
        </LiteMore>
      )}
    </div>
  );
}

/** Lite: a part of the page that opens on demand. */
function LiteMore({ title, children }: { title: string; children: React.ReactNode }) {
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
  const [tab, setTab] = useTabParam("card");
  const [editing, setEditing] = useState(false);
  const [editingCard, setEditingCard] = useState(false);
  const [lite] = useLite();

  if (isLoading) return <PageSpinner />;
  if (error || !ds)
    return (
      <div className="space-y-4">
        <ErrorBox error={error ?? "Dataset not found"} title={error instanceof ApiError && error.status === 404 ? "This dataset does not exist or was removed" : undefined} />
        <ButtonLink to={`/p/${slug}/datasets`}>Back to data</ButtonLink>
      </div>
    );

  // Full: tabs (Lite shows one page, see LiteDataset)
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
      breadcrumbs={[{ label: "Data", to: `/p/${slug}/datasets` }, { label: lite ? ds.name : ds.slug }]}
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
            <Button icon={<Bug size={14} />} onClick={() => openReportIssue({ affects: [{ type: "dataset", id: ds.id, title: ds.name }] })}>
              Report an issue
            </Button>
            <Button icon={<Pencil size={14} />} onClick={() => setEditing(true)}>
              Edit
            </Button>
          </>
        )
      }
      moreItems={
        canWrite
          ? [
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
            ]
          : undefined
      }
      showComments={lite}
      liteActions={
        canWrite && (
          <Button icon={<Pencil size={15} />} onClick={() => setEditing(true)}>
            Edit
          </Button>
        )
      }
      liteMoreItems={
        canWrite
          ? [
              { label: "Edit the card", icon: <ScrollText size={14} />, onClick: () => setEditingCard(true) },
              { label: "Report an issue", icon: <Bug size={14} />, onClick: () => openReportIssue({ affects: [{ type: "dataset", id: ds.id, title: ds.name }] }) },
            ]
          : undefined
      }
      properties={{
            title: "Dataset properties",
            canEdit: canWrite,
            saving: update.isPending,
            rows: [
              { label: "Short name", value: <code className="font-mono text-meta">{ds.slug}</code> },
              { label: "Role", inline: true, value: ds.role, edit: { type: "select", value: ds.role, options: DATASET_ROLES.map((r) => ({ value: r, label: r })), onChange: (v) => update.mutate({ role: v as DatasetRole }) } },
              { label: "Status", value: <StatusBadge status={ds.status} />, edit: { type: "select", value: ds.status, options: DATASET_STATUSES.map((st) => ({ value: st, label: st })), onChange: (v) => update.mutate({ status: v as DatasetStatus }) } },
              { label: "License", hidden: !ds.license && !canWrite, edit: { type: "text", value: ds.license, placeholder: "e.g. CC-BY-4.0", onChange: (v) => update.mutate({ license: v.trim() }) } },
              { label: "Version", inline: true, hidden: !ds.version && !canWrite, edit: { type: "text", value: ds.version, placeholder: "e.g. v2.1", onChange: (v) => update.mutate({ version: v.trim() }) } },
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
              {
                label: "Pointers",
                value: lite ? (
                  <PointerStatusSummary counts={ds.pointer_status} />
                ) : (
                  <button type="button" onClick={() => setTab("pointers")} className="text-left">
                    <PointerStatusSummary counts={ds.pointer_status} />
                  </button>
                ),
              },
              { label: "Updated", value: <TimeAgo date={ds.updated_at} /> },
            ],
      }}
      side={(del.error || update.error) && !lite ? <ErrorBox error={del.error ?? update.error} className="mt-2" /> : undefined}
    >
      {lite && (del.error || update.error) && <ErrorBox error={del.error ?? update.error} />}
      {ds.status === "deprecated" && (
        <div className="flex items-start gap-2 rounded-lg border border-danger/30 bg-danger-soft p-3 text-sm text-danger">
          <TriangleAlert size={16} className="mt-0.5 shrink-0" aria-hidden />
          <p>This dataset is deprecated. Do not use it for new work. Check the issues and comments to see what replaced it.</p>
        </div>
      )}
      {(lite || tab !== "issues") && <IssuesAlert hits={uniqueIssues(ds.open_issues).filter((h) => h.depth > 0)} noun="dataset" />}
      {lite ? (
        <LiteDataset slug={slug} ds={ds} canWrite={canWrite} editingCard={editingCard} setEditingCard={setEditingCard} onSave={(description) => update.mutateAsync({ description })} />
      ) : (
      <>
      <Tabs tabs={tabs} value={tab} onChange={(t) => (setTab(t), setEditingCard(false))} />
      <div className="pt-1">
        {tab === "card" &&
          (editingCard ? (
            <DatasetCardEditor dataset={ds} projectSlug={slug} onDone={() => setEditingCard(false)} />
          ) : (
            <div className="space-y-6">
              {/* the description is a document view: notes in the margin */}
              {ds.description.trim() && (
                <DocumentView
                  projectSlug={slug}
                  markdown={ds.description}
                  target={{ type: "dataset", id: ds.id }}
                  variant="plain"
                  editable={canWrite}
                  onEdit={(description) => update.mutateAsync({ description })}
                  showEdit={false}
                />
              )}
              <DatasetCardView dataset={{ ...ds, description: "" }} projectSlug={slug} canWrite={canWrite} onEdit={() => setEditingCard(true)} />
            </div>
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
      </>
      )}
      <DatasetFormModal open={editing} onClose={() => setEditing(false)} projectSlug={slug} dataset={ds} />
    </EntityPageShell>
  );
}
