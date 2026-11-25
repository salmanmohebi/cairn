import { AlertTriangle, Bug, Check, Columns3, Download, ExternalLink, Pencil, Plus, Repeat, Target, Trash, X } from "lucide-react";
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
import { compareUrl, useSetBaseline, type DataUse, type ProRunDetail, type Reproduction, type RunFile } from "@/api/runs";
import { ActorBadge, Button, DocumentView, EntityPageShell, ErrorBox, FixedIssuesAlert, formatDate, Modal, PageSpinner, StatusBadge, TimeAgo, type MenuItem } from "@/components";
import { TrustChip, useTrust, type Trust } from "@/components/TrustChip";
import type { PropertiesPanelProps } from "@/components/PropertiesPanel";
import { PointersPanel } from "@/pages/data/PointersPanel";
import { openReportIssue } from "@/layout/reportIssue";
import { RunState } from "../experiments/RunTable";
import { fmtFor } from "../experiments/format";
import { OutputTail, RerunSection } from "./Reproduce";
import { RunFormModal } from "./RunForm";
import { JsonView, LogStepModal, formatDuration, formatValue } from "./shared";
import { WandbRunPanel } from "@/components/slots/WandbRunPanel";

function EntityList({ items, trust }: { items: EntityInfo[]; trust?: Record<string, Trust> }) {
  return (
    <ul className="space-y-1">
      {items.map((i) => {
        // results: the one trust chip (the same words as the result page), not the raw status
        const chip = trust?.[`${i.type}:${i.id}`];
        return (
          <li key={`${i.type}:${i.id}`} className="flex items-center gap-2 text-sm">
            <Link to={i.url} className="min-w-0 truncate text-accent hover:underline">
              {i.title}
            </Link>
            {chip ? <TrustChip trust={chip} short /> : i.status && <StatusBadge status={i.status} />}
          </li>
        );
      })}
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

/** "Data used: Snow daily v3", with "changed since" when the data has a new version now. */
function DataUsed({ items }: { items: DataUse[] }) {
  return (
    <ul className="space-y-1">
      {items.map((u) => (
        <li key={`${u.type}:${u.id}`} className="flex flex-wrap items-baseline gap-x-2 text-sm">
          {u.url ? (
            <Link to={u.url} className="min-w-0 truncate text-accent hover:underline">
              {u.title}
            </Link>
          ) : (
            <span className="text-muted">{u.title}</span>
          )}
          {u.version && <span className="font-mono text-xs text-fg">{u.version}</span>}
          {u.changed ? (
            <span className="inline-flex items-center gap-1 text-meta text-warn">
              <AlertTriangle size={12} aria-hidden />
              {u.note || "changed since"}
            </span>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

/** One quiet line each: why the run ended early, and data that changed since it ran. */
function TrustNotes({ run }: { run: ProRunDetail }) {
  const changed = (run.data_used ?? []).filter((u) => u.changed);
  const lines: { key: string; text: React.ReactNode }[] = [];
  if (run.end_reason)
    lines.push({
      key: "end",
      text: run.end_reason.startsWith("exit code") ? <>Failed with {run.end_reason}. The metrics written before are kept.</> : <>Ended early: {run.end_reason}. The metrics written before are kept.</>,
    });
  if (run.lost)
    lines.push({
      key: "lost",
      text: <>Lost? Still “running”, but no sign of life since {run.heartbeat_at || run.updated_at ? <TimeAgo date={(run.heartbeat_at || run.updated_at) as string} /> : "a long time"}. It may have crashed or been killed; set the status when you know.</>,
    });
  if (changed.length)
    lines.push({
      key: "data",
      text: (
        <>
          Data changed since this run: {changed.map((u, i) => (
            <span key={u.id}>
              {u.title} ({u.note}){i < changed.length - 1 && ", "}
            </span>
          ))}
          . A rerun uses the new data.
        </>
      ),
    });
  if (!lines.length) return null;
  return (
    <div className="space-y-1">
      {lines.map((l) => (
        <p key={l.key} role="note" className="flex items-start gap-1.5 text-sm text-muted">
          <AlertTriangle size={14} className="mt-0.5 shrink-0 text-warn" aria-hidden />
          <span>{l.text}</span>
        </p>
      ))}
    </div>
  );
}

function size(bytes: number): string {
  return bytes < 1024 ? `${bytes} B` : bytes < 1024 * 1024 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** The files the run made or keeps (`cairn run --save`, upload URLs): name, size, short hash,
 * Download. Images also show a small preview. */
function RunFiles({ files }: { files: RunFile[] }) {
  if (files.length === 0) return null;
  const images = files.filter((f) => f.preview);
  return (
    <PlainSection title={`Files (${files.length})`}>
      {images.length > 0 && (
        <div className="mb-3 flex flex-wrap gap-3">
          {images.slice(0, 6).map((f) => (
            <a key={f.id} href={f.url} target="_blank" rel="noopener noreferrer" className="block" title={f.name}>
              <img src={f.url} alt={f.name} loading="lazy" className="h-28 max-w-56 rounded border border-line object-contain" />
            </a>
          ))}
        </div>
      )}
      <ul className="space-y-1">
        {files.map((f) => (
          <li key={f.id} className="flex flex-wrap items-baseline gap-x-3 text-sm">
            <span className="min-w-0 truncate font-mono text-xs text-fg">{f.name}</span>
            <span className="text-meta text-muted">{size(f.size)}</span>
            <span className="font-mono text-meta text-muted" title={`sha256 ${f.sha256}`}>
              {f.sha256.slice(0, 10)}
            </span>
            <a href={`${f.url}?download=1`} download className="inline-flex items-center gap-1 text-meta text-accent hover:underline">
              <Download size={12} aria-hidden />
              Download
            </a>
          </li>
        ))}
      </ul>
    </PlainSection>
  );
}

function day(at: string | null): string {
  return at ? formatDate(at, "d MMM") : "";
}

function VerdictLine({ v }: { v: Reproduction }) {
  const who = v.by?.user?.name ?? "someone";
  const link = v.new_run ? (
    <Link to={v.new_run.url} className="text-accent hover:underline">
      {v.new_run.title}
    </Link>
  ) : null;
  if (v.verdict === "reproduced")
    return (
      <>
        <Check size={14} className="mt-0.5 shrink-0 text-ok" aria-hidden />
        <span>
          Reproduced by {who} ({day(v.at)}) in {link}
        </span>
      </>
    );
  return (
    <>
      <X size={14} className="mt-0.5 shrink-0 text-warn" aria-hidden />
      <span>
        {v.verdict === "differs" ? "Did not reproduce" : v.verdict === "could_not_run" ? "The rerun failed" : "Not comparable"} ({day(v.at)}): {link}
        {v.verdict === "differs" && <span className="text-muted"> · {v.text.replace(/^differs: /, "")}</span>}
      </span>
    </>
  );
}

/** Under "How to rerun": the run this one redoes or reproduces, the reruns of this run, and
 * the reproduction verdicts. Quiet lines, no new section. */
function RerunNotes({ run }: { run: ProRunDetail }) {
  const verdicts = run.reproductions ?? [];
  const judged = new Set(verdicts.map((v) => v.new_run_id));
  const reruns = (run.reruns ?? []).filter((r) => !judged.has(r.run.id));
  if (!run.rerun_of && verdicts.length === 0 && reruns.length === 0) return null;
  return (
    <div className="space-y-1 text-sm text-fg">
      {run.rerun_of && (
        <p className="flex items-start gap-1.5">
          <Repeat size={14} className="mt-0.5 shrink-0 text-muted" aria-hidden />
          <span>
            {run.rerun_kind === "reproduce" ? "Reproduces" : "Redoes"}{" "}
            <Link to={run.rerun_of.url} className="text-accent hover:underline">
              {run.rerun_of.title}
            </Link>
          </span>
        </p>
      )}
      {verdicts.map((v) => (
        <p key={v.new_run_id} className="flex items-start gap-1.5">
          <VerdictLine v={v} />
        </p>
      ))}
      {reruns.map((r) => (
        <p key={r.run.id} className="flex items-start gap-1.5 text-muted">
          <Repeat size={14} className="mt-0.5 shrink-0" aria-hidden />
          <span>
            {r.kind === "reproduce" ? "Reproduced in" : "Redone in"}{" "}
            <Link to={r.run.url} className="text-accent hover:underline">
              {r.run.title}
            </Link>{" "}
            ({r.status})
          </span>
        </p>
      ))}
    </div>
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
  const { data: runData, isLoading, error } = useRun(slug, runId);
  const run = runData as ProRunDetail | undefined;
  const setBaseline = useSetBaseline(slug);
  const trust = useTrust(slug, runId ? [`run:${runId}`, ...(runData?.results ?? []).filter((r) => r.type === "finding").map((r) => `finding:${r.id}`)] : []);
  const groups = useRunGroups(slug);
  const update = useUpdateRun(slug, runId);
  const del = useDeleteRun(slug);
  const [editing, setEditing] = useState(false);
  const [loggingStep, setLoggingStep] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  if (isLoading) return <PageSpinner />;
  if (error || !run) return <ErrorBox error={error ?? "Run not found"} />;

  const tracker = /^https?:\/\//i.test(run.tracker_url) ? run.tracker_url : null;
  const compareWith = run.baseline_id && run.baseline_id !== run.id ? [run.baseline_id, run.id] : null;
  const menu: MenuItem[] = [
    compareWith
      ? { label: "Compare with the baseline", icon: <Columns3 size={14} />, to: compareUrl(slug, compareWith) }
      : { label: "Compare with…", icon: <Columns3 size={14} />, to: `/p/${slug}/runs?${run.group ? `group=${encodeURIComponent(run.group)}&` : ""}pick=${run.id}` },
    ...(compareWith ? [{ label: "Compare with…", icon: <Columns3 size={14} />, to: `/p/${slug}/runs?${run.group ? `group=${encodeURIComponent(run.group)}&` : ""}pick=${run.id}` }] : []),
    ...(tracker ? [{ label: "Open in the tracker", icon: <ExternalLink size={14} />, onClick: () => window.open(tracker, "_blank", "noopener,noreferrer") }] : []),
    ...(canWrite
      ? [
          { label: "Log a step for this run", icon: <Plus size={14} />, onClick: () => setLoggingStep(true) },
          ...(run.group
            ? [
                run.is_baseline
                  ? { label: `Stop using as the baseline of ${run.group}`, icon: <Target size={14} />, onClick: () => setBaseline.mutate({ id: run.id, clear: true }) }
                  : { label: `Set as baseline for ${run.group}`, icon: <Target size={14} />, onClick: () => setBaseline.mutate({ id: run.id }) },
              ]
            : []),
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
        value: run.lost ? <RunState run={run} /> : <StatusBadge status={run.status} />,
        edit: { type: "select", value: run.status, options: RUN_STATUSES.map((st) => ({ value: st, label: st })), onChange: (v) => update.mutate({ status: v as RunStatus }) },
      },
      { label: "Group", inline: true, hidden: !run.group, value: run.is_baseline ? `${run.group} (baseline)` : run.group },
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
      // the "Started" row says when; a run that never started says when it was added
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="inline-flex flex-wrap items-center gap-1.5">
            By <ActorBadge actor={run.created_by} size="sm" />
            {!run.started_at && (
              <>
                · added <TimeAgo date={run.created_at} />
              </>
            )}
          </span>
          {run.status === "running" && run.started_at && !run.lost && <span>Running for {fmtFor((Date.now() - new Date(run.started_at).getTime()) / 1000)}</span>}
          {/* nothing to review while it runs; a failed run is not a claim */}
          {run.status === "done" && <TrustChip trust={trust[`run:${run.id}`]} trace={{ projectSlug: slug, type: "run", id: run.id }} />}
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
      <TrustNotes run={run} />
      {setBaseline.error && <ErrorBox error={errorMessage(setBaseline.error)} />}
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
        <RunFiles files={run.files ?? []} />
        {run.model_summary && (
          <PlainSection title="Model">
            <p className="text-sm whitespace-pre-wrap text-fg">{run.model_summary}</p>
          </PlainSection>
        )}
        {(run.data_used ?? []).length > 0 && (
          <PlainSection title="Data used">
            <DataUsed items={run.data_used ?? []} />
          </PlainSection>
        )}
        {run.inputs.filter((i) => !(run.data_used ?? []).some((u) => u.type === i.type && u.id === i.id)).length > 0 && (
          <PlainSection title="Made from">
            <EntityList items={run.inputs.filter((i) => !(run.data_used ?? []).some((u) => u.type === i.type && u.id === i.id))} />
          </PlainSection>
        )}
        {run.results.length > 0 && (
          <PlainSection title="Results">
            <EntityList items={run.results} trust={trust} />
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
        <div className="space-y-3">
          <RerunSection slug={slug} run={run} />
          <RerunNotes run={run} />
          <OutputTail text={run.output_tail ?? ""} />
        </div>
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
