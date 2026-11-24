import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Bug, ExternalLink, GitBranch, Pencil, Plus, Trash } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { api, errorMessage } from "@/api/client";
import { ENTITY_LABELS, useCanWrite, useProjectSlug, type EntityInfo, type ImpactItem, type Page } from "@/api/core";
import {
  RUN_STATUSES,
  useDeleteRun,
  useLogMetrics,
  useRun,
  useRunGroups,
  useUpdateRun,
  type RunDetail,
  type RunStatus,
} from "@/api/log";
import {
  Badge,
  Button,
  DocumentView,
  EmptyState,
  EntityPageShell,
  FixedIssueBadge,
  FixedIssuesAlert,
  IssueBadge,
  ErrorBox,
  Modal,
  PageSpinner,
  SideProp,
  StageBadge,
  StatusBadge,
  Tabs,
  Textarea,
  TimeAgo,
  formatDate,
  useTabParam,
  type MenuItem,
} from "@/components";
import { useLite } from "@/layout/lite";
import type { PropertiesPanelProps } from "@/components/PropertiesPanel";
import { AnnotationsPanel } from "@/pages/data/AnnotationsPanel";
import { PointersPanel } from "@/pages/data/PointersPanel";
import { openReportIssue } from "@/layout/reportIssue";
import { ReproduceCard } from "./Reproduce";
import { RunFormModal } from "./RunForm";
import { JsonView, LogStepModal, Section, formatDuration, formatValue, parseJsonObject } from "./shared";
import { WandbRunPanel } from "@/components/slots/WandbRunPanel";

function EntityList({ items, empty, lite }: { items: EntityInfo[]; empty: string; lite?: boolean }) {
  if (items.length === 0) return <p className="text-sm text-muted">{empty}</p>;
  // Lite: plain links, no box and no stage chip
  if (lite)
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
  return (
    <ul className="divide-y divide-line rounded-lg border border-line bg-surface">
      {items.map((i) => (
        <li key={`${i.type}:${i.id}`} className="flex items-center gap-2 px-3 py-2 text-sm">
          <span className="w-16 shrink-0 text-xs text-muted">{ENTITY_LABELS[i.type] ?? i.type}</span>
          <Link to={i.url} className="min-w-0 flex-1 truncate font-medium text-accent hover:underline">
            {i.title}
          </Link>
          {i.stage && <StageBadge stage={i.stage} />}
          {i.status && <StatusBadge status={i.status} />}
        </li>
      ))}
    </ul>
  );
}

function MetricsTable({ metrics, lite }: { metrics: Record<string, unknown>; lite?: boolean }) {
  const entries = Object.entries(metrics ?? {});
  if (entries.length === 0) return <p className="text-sm text-muted">No metrics yet.</p>;
  const simple = entries.filter(([, v]) => typeof v !== "object" || v === null);
  const nested = Object.fromEntries(entries.filter(([, v]) => typeof v === "object" && v !== null));
  // Lite: one simple row of name / value pairs, no boxes
  if (lite)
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
  return (
    <div className="space-y-3">
      {simple.length > 0 && (
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {simple.map(([k, v]) => (
            <div key={k} className="rounded-lg border border-line bg-surface px-3 py-2">
              <div className="truncate font-mono text-xs text-muted" title={k}>
                {k}
              </div>
              <div className="mt-0.5 font-mono text-lg font-semibold text-fg">{formatValue(v)}</div>
            </div>
          ))}
        </div>
      )}
      {Object.keys(nested).length > 0 && <JsonView value={nested} />}
    </div>
  );
}

function LogMetricsForm({ slug, runId }: { slug: string; runId: string }) {
  const m = useLogMetrics(slug, runId);
  const [text, setText] = useState("");
  const [value, err] = parseJsonObject(text);
  return (
    <form
      className="space-y-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (value && Object.keys(value).length) m.mutate(value, { onSuccess: () => setText("") });
      }}
    >
      <Textarea label="Add or update metrics (JSON)" rows={3} value={text} onChange={(e) => setText(e.target.value)} placeholder='{"val_rmse": 0.38, "test_rmse": 0.41}' className="font-mono text-xs" error={text.trim() ? (err ?? undefined) : undefined} />
      <ErrorBox error={m.error} />
      <Button type="submit" size="sm" loading={m.isPending} disabled={!value || !Object.keys(value).length}>
        Save metrics
      </Button>
    </form>
  );
}

function Pointers({ slug, runId }: { slug: string; runId: string }) {
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted">Where the outputs of this run live (checkpoints, predictions, logs). Cairn stores only the path, never the data.</p>
      <PointersPanel projectSlug={slug} ownerType="run" ownerId={runId} />
    </div>
  );
}

function Downstream({ slug, runId }: { slug: string; runId: string }) {
  const { data, isLoading, error } = useQuery({
    queryKey: ["project", slug, "log", "impact", "run", runId],
    queryFn: () => api.get<Page<ImpactItem>>(`/projects/${slug}/impact/run/${runId}`),
  });
  if (isLoading) return <p className="text-sm text-muted">Loading…</p>;
  if (error) return <ErrorBox error={error} />;
  const items = data?.items ?? [];
  if (items.length === 0) return <p className="text-sm text-muted">Nothing uses this run yet.</p>;
  return (
    <ul className="divide-y divide-line rounded-lg border border-line bg-surface">
      {items.map((i) => (
        <li key={`${i.type}:${i.id}`} className="flex items-center gap-2 px-3 py-2 text-sm">
          <span className="w-16 shrink-0 text-xs text-muted">{ENTITY_LABELS[i.type] ?? i.type}</span>
          <Link to={i.url} className="min-w-0 flex-1 truncate font-medium text-accent hover:underline">
            {i.title}
          </Link>
          <span className="text-xs text-muted">{i.via.replace("_", " ")}</span>
        </li>
      ))}
    </ul>
  );
}

/** Known issues that may affect this run. Issues marked fixed are left out here: the ones fixed
 * after the run was made are shown by FixedIssuesAlert, and older fixes do not affect it. */
function IssuesAlert({ run, lite }: { run: RunDetail; lite?: boolean }) {
  const issues = run.issues.filter((h) => h.issue.status !== "fixed");
  if (issues.length === 0) return null;
  // Lite: one quiet line with the links
  if (lite)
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
  return (
    <div role="alert" className="rounded-lg border border-warn/40 bg-warn-soft px-4 py-3 text-sm">
      <div className="mb-1 flex items-center gap-2 font-medium text-warn">
        <AlertTriangle size={15} />
        {issues.length === 1 ? "1 known issue may affect this run" : `${issues.length} known issues may affect this run`}
      </div>
      <ul className="space-y-1">
        {issues.map((h) => (
          <li key={h.issue.id} className="flex flex-wrap items-center gap-1.5 text-fg">
            <Link to={h.issue.url} className="font-medium text-accent hover:underline">
              {h.issue.title}
            </Link>
            {h.issue.status && <StatusBadge status={h.issue.status} />}
            <span className="text-muted">
              {h.depth === 0 ? "affects this run directly" : (
                <>
                  via {ENTITY_LABELS[h.via.type] ?? h.via.type}{" "}
                  <Link to={h.via.url} className="hover:underline">
                    {h.via.title}
                  </Link>
                </>
              )}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Lite: a short section with a quiet heading. */
function LiteSection({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section>
      <h2 className="mb-2 text-sm font-semibold text-muted">{title}</h2>
      {children}
    </section>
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
  const [tab, setTab] = useTabParam("overview");
  const [editing, setEditing] = useState(false);
  const [loggingStep, setLoggingStep] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [lite] = useLite();

  if (isLoading) return <PageSpinner />;
  if (error || !run) return <ErrorBox error={error ?? "Run not found"} />;

  const statusItems: MenuItem[] = [
    { heading: "Set status" },
    ...RUN_STATUSES.filter((s) => s !== run.status).map((s) => ({ label: s, onClick: () => update.mutate({ status: s as RunStatus }) })),
    { divider: true },
    { label: "Log a step for this run", icon: <Plus size={14} />, onClick: () => setLoggingStep(true) },
    { label: "Report an issue", icon: <Bug size={14} />, onClick: () => openReportIssue({ affects: [{ type: "run", id: run.id, title: run.name }] }) },
    { divider: true },
    { label: "Delete run", icon: <Trash size={14} />, danger: true, onClick: () => setConfirmDelete(true) },
  ];

  // Full: tabs (Lite shows one page, see below)
  const tabs = [
    { id: "overview", label: "Overview" },
    { id: "config", label: "Config", count: Object.keys(run.config ?? {}).length || undefined },
    { id: "metrics", label: "Metrics", count: Object.keys(run.metrics ?? {}).length || undefined },
    { id: "lineage", label: "Lineage" },
    { id: "pointers", label: "Pointers" },
    { id: "annotations", label: "Annotations" },
    { id: "steps", label: "Steps", count: run.steps.length || undefined },
  ];
  const tracker = /^https?:\/\//i.test(run.tracker_url) ? run.tracker_url : null;
  // Lite: the properties under the title (status in the header) instead of the side column
  const liteProperties: PropertiesPanelProps = {
    title: "Run properties",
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
      breadcrumbs={
        lite
          ? [{ label: "Experiments", to: `/p/${slug}/experiments` }, { label: run.name }]
          : [{ label: "Runs", to: `/p/${slug}/runs` }, ...(run.group ? [{ label: run.group, to: `/p/${slug}/runs?group=${encodeURIComponent(run.group)}` }] : [])]
      }
      title={<span className="break-all">{run.name}</span>}
      badges={
        <>
          <StatusBadge status={run.status} />
          {run.group && <Badge tone="accent">{run.group}</Badge>}
          <IssueBadge hits={run.open_issues} />
          <FixedIssueBadge hits={run.fixed_issues} />
        </>
      }
      subtitle={
        <>
          Registered <TimeAgo date={run.created_at} />
        </>
      }
      actions={
        <>
          {/^https?:\/\//i.test(run.tracker_url) && (
            <a href={run.tracker_url} target="_blank" rel="noreferrer noopener" className="inline-flex h-9 items-center gap-1.5 rounded-md border border-line px-3 text-sm text-fg hover:bg-subtle">
              <ExternalLink size={14} /> Tracker
            </a>
          )}
          {canWrite && (
            <>
              <Button icon={<Pencil size={14} />} onClick={() => setEditing(true)}>
                Edit
              </Button>
            </>
          )}
        </>
      }
      moreItems={canWrite ? (lite ? statusItems.slice(RUN_STATUSES.length) : statusItems) : undefined}
      liteActions={
        canWrite && (
          <Button icon={<Pencil size={15} />} onClick={() => setEditing(true)}>
            Edit
          </Button>
        )
      }
      liteMoreItems={tracker ? [{ label: "Open in the tracker", icon: <ExternalLink size={14} />, onClick: () => window.open(tracker, "_blank", "noopener,noreferrer") }] : undefined}
      properties={lite ? liteProperties : undefined}
      side={
        lite ? (
          <WandbRunPanel projectSlug={slug} runId={run.id} />
        ) : (
        <>
        <section className="space-y-0.5">
          <SideProp label="Status">
            <StatusBadge status={run.status} />
          </SideProp>
          <SideProp label="Group">{run.group || <span className="text-muted">—</span>}</SideProp>
          <SideProp label="Started">{run.started_at ? formatDate(run.started_at, "d MMM yyyy HH:mm") : <span className="text-muted">—</span>}</SideProp>
          <SideProp label="Ended">{run.ended_at ? formatDate(run.ended_at, "d MMM yyyy HH:mm") : <span className="text-muted">—</span>}</SideProp>
          {run.duration_s !== null && <SideProp label="Duration">{formatDuration(run.duration_s)}</SideProp>}
          {run.compare_runs.length > 0 && (
            <SideProp label="Compare to">
              <span className="flex flex-col items-end gap-0.5">
                {run.compare_runs.map((c) => (
                  <Link key={c.id} to={c.url} className="text-accent hover:underline">
                    {c.title}
                  </Link>
                ))}
                <Link to={`/p/${slug}/runs?compare=${[run.id, ...run.compare_to.slice(0, 2)].join(",")}`} className="text-xs text-muted hover:text-fg">
                  side by side
                </Link>
              </span>
            </SideProp>
          )}
        </section>
        <WandbRunPanel projectSlug={slug} runId={run.id} />
        </>
        )
      }
    >
      <IssuesAlert run={run} lite={lite} />
      <FixedIssuesAlert hits={run.fixed_issues} noun="run" />
      {update.error && <ErrorBox error={errorMessage(update.error)} />}
      {lite ? (
        // Lite: one calm page, no tabs (Config, Lineage, Pointers and Annotations stay in Full)
        <div className="space-y-8">
          <DocumentView
            projectSlug={slug}
            markdown=""
            target={{ type: "run", id: run.id }}
            variant="plain"
            editable={canWrite}
            showEdit={false}
            lite
            sections={[
              {
                title: <h2 className="mb-2 text-sm font-semibold text-muted">Why this run exists</h2>,
                markdown: run.intent,
                onEdit: (intent: string) => update.mutateAsync({ intent }),
                empty: <p className="text-sm text-muted">No intent written yet. {canWrite && "Edit the run to say what question it answers."}</p>,
              },
            ]}
          />
          <LiteSection title="Metrics">
            <MetricsTable metrics={run.metrics} lite />
          </LiteSection>
          {run.model_summary && (
            <LiteSection title="Model">
              <p className="text-sm whitespace-pre-wrap text-fg">{run.model_summary}</p>
            </LiteSection>
          )}
          {run.inputs.length > 0 && (
            <LiteSection title="Made from">
              <EntityList items={run.inputs} empty="" lite />
            </LiteSection>
          )}
          {run.results.length > 0 && (
            <LiteSection title="Results">
              <EntityList items={run.results} empty="" lite />
            </LiteSection>
          )}
          {run.steps.length > 0 && (
            <LiteSection title="Steps">
              <ul className="space-y-1">
                {run.steps.map((s) => (
                  <li key={s.id} className="flex items-center gap-2 text-sm">
                    <Link to={`/p/${slug}/steps/${s.id}`} className="min-w-0 truncate text-accent hover:underline">
                      {s.title}
                    </Link>
                    <span className="shrink-0 text-xs text-muted">
                      <TimeAgo date={s.started_at ?? s.created_at} />
                    </span>
                  </li>
                ))}
              </ul>
            </LiteSection>
          )}
          {Object.keys(run.config ?? {}).length > 0 && (
            <details className="group text-sm">
              <summary className="inline-flex cursor-pointer list-none items-center gap-1.5 text-muted select-none hover:text-fg [&::-webkit-details-marker]:hidden">
                Config ({Object.keys(run.config).length})
                <span className="text-accent group-open:hidden">Show</span>
                <span className="hidden text-accent group-open:inline">Hide</span>
              </summary>
              <div className="mt-3">
                <JsonView value={run.config} empty="No config recorded." />
              </div>
            </details>
          )}
          <ReproduceCard run={run} lite />
        </div>
      ) : (
        <Tabs tabs={tabs} value={tab} onChange={setTab} />
      )}

      {!lite && tab === "overview" && (
        <div className="space-y-6">
          <Section title="Why this run exists">
            {run.intent ? (
              <DocumentView
                projectSlug={slug}
                markdown={run.intent}
                target={{ type: "run", id: run.id }}
                variant="plain"
                editable={canWrite}
                onEdit={(intent) => update.mutateAsync({ intent })}
                showEdit={false}
              />
            ) : (
              <p className="text-sm text-muted">No intent written yet. {canWrite && "Edit the run to say what question it answers."}</p>
            )}
          </Section>
          <Section title="Metrics">
            <MetricsTable metrics={run.metrics} />
          </Section>
          <ReproduceCard run={run} />
          {run.model_summary && (
            <Section title="Model">
              <p className="text-sm whitespace-pre-wrap text-fg">{run.model_summary}</p>
            </Section>
          )}
          <Section title="Made from">
            <EntityList items={run.inputs} empty="No inputs linked yet." />
          </Section>
          <Section title="Results that use this run">
            <EntityList items={run.results} empty="No result points to this run yet." />
          </Section>
        </div>
      )}

      {!lite && tab === "config" && <JsonView value={run.config} empty="No config recorded." />}

      {!lite && tab === "metrics" && (
        <div className="space-y-6">
          <MetricsTable metrics={run.metrics} />
          {canWrite && <LogMetricsForm slug={slug} runId={run.id} />}
        </div>
      )}

      {!lite && tab === "lineage" && (
        <div className="space-y-6">
          <Section title="Made from (direct inputs)">
            <EntityList items={run.inputs} empty="No inputs linked." />
          </Section>
          <Section title={<span className="inline-flex items-center gap-1"><GitBranch size={12} /> Full upstream</span>}>
            <EntityList items={run.upstream} empty="Nothing upstream." />
          </Section>
          <Section title="Downstream (what uses this run)">
            <Downstream slug={slug} runId={run.id} />
          </Section>
          <p className="text-sm text-muted">
            See all links on the <Link to={`/p/${slug}/graph?focus=run:${run.id}`} className="text-accent hover:underline">map</Link>.
          </p>
        </div>
      )}

      {!lite && tab === "pointers" && <Pointers slug={slug} runId={run.id} />}

      {!lite && tab === "annotations" && <AnnotationsPanel projectSlug={slug} targetType="run" targetId={run.id} />}

      {!lite && tab === "steps" && (
        <div className="space-y-3">
          {run.steps.length === 0 ? (
            <EmptyState title="No steps for this run" action={canWrite && <Button size="sm" icon={<Plus size={14} />} onClick={() => setLoggingStep(true)}>Log a step</Button>}>
              Steps say what was done for this run, why and how.
            </EmptyState>
          ) : (
            <>
              <ul className="divide-y divide-line rounded-lg border border-line bg-surface">
                {run.steps.map((s) => (
                  <li key={s.id} className="flex flex-wrap items-center gap-2 px-3 py-2 text-sm">
                    <StageBadge stage={s.stage} />
                    <Link to={`/p/${slug}/steps/${s.id}`} className="min-w-0 flex-1 truncate font-medium text-accent hover:underline">
                      {s.title}
                    </Link>
                    <StatusBadge status={s.status} />
                    <span className="text-xs text-muted">
                      <TimeAgo date={s.started_at ?? s.created_at} />
                    </span>
                  </li>
                ))}
              </ul>
              {canWrite && (
                <Button size="sm" icon={<Plus size={14} />} onClick={() => setLoggingStep(true)}>
                  Log a step
                </Button>
              )}
            </>
          )}
        </div>
      )}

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
            <Button variant="danger" loading={del.isPending} onClick={() => del.mutate(run.id, { onSuccess: () => navigate(`/p/${slug}/runs`) })}>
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
