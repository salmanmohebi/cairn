import { AlertTriangle, Bug, ExternalLink, Pencil, Plus, Trash } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { errorMessage } from "@/api/client";
import { useCanWrite, useProjectSlug, type EntityInfo } from "@/api/core";
import {
  RUN_STATUSES,
  useDeleteRun,
  useRun,
  useRunGroups,
  useUpdateRun,
  type RunDetail,
  type RunStatus,
} from "@/api/log";
import { Button, DocumentView, EntityPageShell, ErrorBox, FixedIssueBadge, FixedIssuesAlert, formatDate, IssueBadge, Modal, PageSpinner, StatusBadge, TimeAgo, type MenuItem } from "@/components";
import type { PropertiesPanelProps } from "@/components/PropertiesPanel";
import { PointersPanel } from "@/pages/data/PointersPanel";
import { openReportIssue } from "@/layout/reportIssue";
import { ReproduceCard } from "./Reproduce";
import { RunFormModal } from "./RunForm";
import { JsonView, LogStepModal, formatDuration, formatValue } from "./shared";
import { WandbRunPanel } from "@/components/slots/WandbRunPanel";

function EntityList({ items }: { items: EntityInfo[] }) {
  return (
    <ul className="space-y-1">
      {items.map((i) => (
        <li key={`${i.type}:${i.id}`} className="flex items-center gap-2 text-sm">
          <Link to={i.url} className="min-w-0 truncate text-accent hover:underline">
            {i.title}
          </Link>
          {i.status && <StatusBadge status={i.status} />}
        </li>
      ))}
    </ul>
  );
}

/** One simple row of name / value pairs, no boxes. */
function MetricsTable({ metrics }: { metrics: Record<string, unknown> }) {
  const entries = Object.entries(metrics ?? {});
  if (entries.length === 0) return <p className="text-sm text-muted">No metrics yet.</p>;
  const simple = entries.filter(([, v]) => typeof v !== "object" || v === null);
  const nested = Object.fromEntries(entries.filter(([, v]) => typeof v === "object" && v !== null));
  return (
    <div className="space-y-3">
      {simple.length > 0 && (
        <dl className="flex flex-wrap gap-x-8 gap-y-2">
          {simple.map(([k, v]) => (
            <div key={k}>
              <dt className="font-mono text-xs text-muted">{k}</dt>
              <dd className="font-mono text-base font-semibold text-fg tabular-nums">{formatValue(v)}</dd>
            </div>
          ))}
        </dl>
      )}
      {Object.keys(nested).length > 0 && <JsonView value={nested} />}
    </div>
  );
}

/** Known issues that may affect this run, as one quiet line with the links. Issues marked fixed
 * are left out here: the ones fixed after the run was made are shown by FixedIssuesAlert, and
 * older fixes do not affect it. */
function IssuesAlert({ run }: { run: RunDetail }) {
  const issues = run.issues.filter((h) => h.issue.status !== "fixed");
  if (issues.length === 0) return null;
  return (
    <p role="note" className="flex flex-wrap items-center gap-x-1.5 text-sm text-muted">
      <AlertTriangle size={14} className="text-warn" aria-hidden />
      {issues.length === 1 ? "A known issue may affect this run:" : `${issues.length} known issues may affect this run:`}
      {issues.map((h, i) => (
        <span key={h.issue.id}>
          <Link to={h.issue.url} className="text-accent hover:underline">
            {h.issue.title}
          </Link>
          {i < issues.length - 1 && ","}
        </span>
      ))}
    </p>
  );
}

/** A short section with a quiet heading. */
function PlainSection({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section>
      <h2 className="mb-2 text-sm font-semibold text-muted">{title}</h2>
      {children}
    </section>
  );
}

/** A part of the page that opens on demand. */
function More({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <details className="group text-sm">
      <summary className="inline-flex cursor-pointer list-none items-center gap-1.5 text-muted select-none hover:text-fg [&::-webkit-details-marker]:hidden">
        {title}
        <span className="text-accent group-open:hidden">Show</span>
        <span className="hidden text-accent group-open:inline">Hide</span>
      </summary>
      <div className="mt-3">{children}</div>
    </details>
  );
}

export default function RunPage() {
  const slug = useProjectSlug();
  const { runId = "" } = useParams();
  const navigate = useNavigate();
  const canWrite = useCanWrite(slug);
  const { data: run, isLoading, error } = useRun(slug, runId);
  const groups = useRunGroups(slug);
  const update = useUpdateRun(slug, runId);
  const del = useDeleteRun(slug);
  const [editing, setEditing] = useState(false);
  const [loggingStep, setLoggingStep] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  if (isLoading) return <PageSpinner />;
  if (error || !run) return <ErrorBox error={error ?? "Run not found"} />;

  const tracker = /^https?:\/\//i.test(run.tracker_url) ? run.tracker_url : null;
  const menu: MenuItem[] = [
    ...(tracker ? [{ label: "Open in the tracker", icon: <ExternalLink size={14} />, onClick: () => window.open(tracker, "_blank", "noopener,noreferrer") }] : []),
    ...(canWrite
      ? [
          { label: "Log a step for this run", icon: <Plus size={14} />, onClick: () => setLoggingStep(true) },
          { label: "Report an issue", icon: <Bug size={14} />, onClick: () => openReportIssue({ affects: [{ type: "run", id: run.id, title: run.name }] }) },
          { label: "Delete run", icon: <Trash size={14} />, danger: true, onClick: () => setConfirmDelete(true) },
        ]
      : []),
  ];
  const properties: PropertiesPanelProps = {
    canEdit: canWrite,
    saving: update.isPending,
    rows: [
      {
        label: "Status",
        value: <StatusBadge status={run.status} />,
        edit: { type: "select", value: run.status, options: RUN_STATUSES.map((st) => ({ value: st, label: st })), onChange: (v) => update.mutate({ status: v as RunStatus }) },
      },
      { label: "Group", inline: true, hidden: !run.group, value: run.group },
      { label: "Started", inline: true, value: run.started_at ? formatDate(run.started_at, "d MMM yyyy HH:mm") : undefined },
      { label: "Duration", inline: true, hidden: run.duration_s === null, value: run.duration_s !== null ? formatDuration(run.duration_s) : undefined },
      { label: "Ended", value: run.ended_at ? formatDate(run.ended_at, "d MMM yyyy HH:mm") : undefined },
      {
        label: "Compare to",
        hidden: run.compare_runs.length === 0,
        value: (
          <span className="flex flex-wrap gap-x-2">
            {run.compare_runs.map((c) => (
              <Link key={c.id} to={c.url} className="text-accent hover:underline">
                {c.title}
              </Link>
            ))}
          </span>
        ),
      },
    ],
  };

  return (
    <EntityPageShell
      projectSlug={slug}
      targetType="run"
      targetId={run.id}
      breadcrumbs={[{ label: "Experiments", to: `/p/${slug}/experiments` }, { label: run.name }]}
      title={<span className="break-all">{run.name}</span>}
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-1.5">
          Registered <TimeAgo date={run.created_at} />
          <IssueBadge hits={run.open_issues} />
          <FixedIssueBadge hits={run.fixed_issues} />
        </span>
      }
      actions={
        canWrite && (
          <Button icon={<Pencil size={15} />} onClick={() => setEditing(true)}>
            Edit
          </Button>
        )
      }
      moreItems={menu.length ? menu : undefined}
      properties={properties}
      side={<WandbRunPanel projectSlug={slug} runId={run.id} />}
    >
      <IssuesAlert run={run} />
      <FixedIssuesAlert hits={run.fixed_issues} noun="run" />
      {update.error && <ErrorBox error={errorMessage(update.error)} />}
      <div className="space-y-8">
        <DocumentView
          projectSlug={slug}
          markdown=""
          target={{ type: "run", id: run.id }}
          variant="plain"
          editable={canWrite}
          showEdit={false}
          sections={[
            {
              title: <h2 className="mb-2 text-sm font-semibold text-muted">Why this run exists</h2>,
              markdown: run.intent,
              onEdit: (intent: string) => update.mutateAsync({ intent }),
              empty: <p className="text-sm text-muted">No intent written yet. {canWrite && "Edit the run to say what question it answers."}</p>,
            },
          ]}
        />
        <PlainSection title="Metrics">
          <MetricsTable metrics={run.metrics} />
        </PlainSection>
        {run.model_summary && (
          <PlainSection title="Model">
            <p className="text-sm whitespace-pre-wrap text-fg">{run.model_summary}</p>
          </PlainSection>
        )}
        {run.inputs.length > 0 && (
          <PlainSection title="Made from">
            <EntityList items={run.inputs} />
          </PlainSection>
        )}
        {run.results.length > 0 && (
          <PlainSection title="Results">
            <EntityList items={run.results} />
          </PlainSection>
        )}
        {run.steps.length > 0 && (
          <PlainSection title="Steps">
            <ul className="space-y-1">
              {run.steps.map((s) => (
                <li key={s.id} className="flex items-center gap-2 text-sm">
                  <Link to={`/p/${slug}/steps/${s.id}`} className="min-w-0 truncate text-accent hover:underline">
                    {s.title}
                  </Link>
                  {s.status !== "done" && <StatusBadge status={s.status} />}
                  <span className="shrink-0 text-xs text-muted">
                    <TimeAgo date={s.started_at ?? s.created_at} />
                  </span>
                </li>
              ))}
            </ul>
          </PlainSection>
        )}
        <div className="space-y-3">
          {Object.keys(run.config ?? {}).length > 0 && (
            <More title={`Config (${Object.keys(run.config).length})`}>
              <JsonView value={run.config} empty="No config recorded." />
            </More>
          )}
          <More title="Where the outputs live">
            <p className="mb-3 text-sm text-muted">Checkpoints, predictions and logs of this run. Cairn stores only the path, never the data.</p>
            <PointersPanel projectSlug={slug} ownerType="run" ownerId={run.id} />
          </More>
        </div>
        <ReproduceCard run={run} />
      </div>

      <RunFormModal projectSlug={slug} open={editing} onClose={() => setEditing(false)} run={run} groups={(groups.data ?? []).map((g) => g.group)} />
      <LogStepModal projectSlug={slug} open={loggingStep} onClose={() => setLoggingStep(false)} defaults={{ stage: "train", run_id: run.id }} />
      <Modal
        open={confirmDelete}
        onClose={() => setConfirmDelete(false)}
        title="Delete this run?"
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirmDelete(false)}>
              Cancel
            </Button>
            <Button variant="danger" loading={del.isPending} onClick={() => del.mutate(run.id, { onSuccess: () => navigate(`/p/${slug}/experiments`) })}>
              Delete
            </Button>
          </>
        }
      >
        <p className="text-sm text-muted">Its links are removed too. The project log keeps a record that it existed. Setting the status to "discarded" is often better.</p>
        <ErrorBox error={del.error} />
      </Modal>
    </EntityPageShell>
  );
}
