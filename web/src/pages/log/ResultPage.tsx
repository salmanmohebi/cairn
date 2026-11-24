import clsx from "clsx";
import { Bug, ChevronLeft, ChevronRight, FileText, Footprints, Pencil, Plus, Trash, X } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { ENTITY_LABELS, useAttachments, useCanWrite, useProjectSlug, type Attachment } from "@/api/core";
import {
  RESULT_STATUSES,
  RESULT_STATUS_HELP,
  useAddEvidence,
  useDeleteResult,
  useRemoveEvidence,
  useResult,
  useUpdateResult,
  type Result,
  type ResultStatus,
} from "@/api/log";
import {
  ActorBadge,
  Button,
  EntityPageShell,
  FixedIssueBadge,
  FixedIssuesAlert,
  IssueBadge,
  IssuesAlert,
  ErrorBox,
  DocumentView,
  Modal,
  PageSpinner,
  SideProp,
  StageBadge,
  StatusBadge,
  TimeAgo,
  formatDate,
  type MenuItem,
} from "@/components";
import { useLite } from "@/layout/lite";
import { openLogStep } from "@/layout/logStep";
import { openReportIssue } from "@/layout/reportIssue";
import { CheckModal, CheckPanel, LiteCheckLine, useCheckActions, useCheckBlocker } from "./ResultCheck";
import { ResultFormModal } from "./ResultForm";
import { RefPicker, Section, toRefs, type PickedRef } from "./shared";

function Figures({ slug, resultId }: { slug: string; resultId: string }) {
  const { data } = useAttachments(slug, "finding", resultId);
  const figs = data?.items ?? [];
  const [open, setOpen] = useState<number | null>(null);
  if (figs.length === 0) return null;
  const current: Attachment | null = open !== null ? figs[open] : null;
  return (
    <>
      <div className={clsx("grid gap-3", figs.length === 1 ? "grid-cols-1" : "sm:grid-cols-2")}>
        {figs.map((f, i) => (
          <figure key={f.id} className="overflow-hidden rounded-lg border border-line bg-surface">
            {f.content_type.startsWith("image/") ? (
              <button type="button" onClick={() => setOpen(i)} className="block w-full bg-subtle" title="Open large">
                <img src={f.url} alt={f.caption || f.filename} loading="lazy" className={clsx("mx-auto w-full object-contain", figs.length === 1 ? "max-h-[32rem]" : "h-56")} />
              </button>
            ) : (
              <a href={f.url} target="_blank" rel="noreferrer noopener" className="flex h-40 flex-col items-center justify-center gap-2 bg-subtle text-muted hover:text-accent">
                <FileText size={30} />
                <span className="text-sm">{f.filename}</span>
              </a>
            )}
            {(f.caption || f.filename) && <figcaption className="border-t border-line px-3 py-2 text-xs text-muted">{f.caption || f.filename}</figcaption>}
          </figure>
        ))}
      </div>
      <Modal open={current !== null} onClose={() => setOpen(null)} title={current?.caption || current?.filename} size="xl">
        {current && (
          <div className="relative">
            <img src={current.url} alt={current.caption || current.filename} className="mx-auto max-h-[70vh] w-auto object-contain" />
            {figs.length > 1 && (
              <div className="mt-3 flex items-center justify-center gap-2">
                <Button size="sm" variant="ghost" icon={<ChevronLeft size={14} />} onClick={() => setOpen(((open ?? 0) - 1 + figs.length) % figs.length)}>
                  Previous
                </Button>
                <span className="text-xs text-muted">
                  {(open ?? 0) + 1} / {figs.length}
                </span>
                <Button size="sm" variant="ghost" onClick={() => setOpen(((open ?? 0) + 1) % figs.length)}>
                  Next <ChevronRight size={14} />
                </Button>
              </div>
            )}
          </div>
        )}
      </Modal>
    </>
  );
}

function Evidence({ slug, result, canWrite, lite, adding, setAdding }: { slug: string; result: Result; canWrite: boolean; lite?: boolean; adding: boolean; setAdding: (on: boolean) => void }) {
  const add = useAddEvidence(slug, result.id);
  const remove = useRemoveEvidence(slug, result.id);
  const [picked, setPicked] = useState<PickedRef[]>([]);
  const save = async () => {
    for (const r of toRefs(picked)) await add.mutateAsync(r).catch(() => undefined);
    setPicked([]);
    setAdding(false);
  };
  // Lite: the section only when something is linked ("Add evidence" is in the "…" menu)
  if (lite && result.evidence.length === 0 && !adding) return null;
  return (
    <Section
      title="Evidence"
      actions={
        canWrite &&
        !lite &&
        !adding && (
          <Button size="sm" variant="ghost" icon={<Plus size={13} />} onClick={() => setAdding(true)}>
            Add
          </Button>
        )
      }
    >
      {result.evidence.length === 0 && !adding ? (
        <p className="text-sm text-muted">No evidence linked yet. Link the runs, datasets or ideas behind this claim.</p>
      ) : (
        <ul className={lite ? "space-y-1" : "divide-y divide-line rounded-lg border border-line bg-surface"}>
          {result.evidence.map((e) => (
            <li key={e.link_id} className={clsx("group flex items-center gap-2 text-sm", !lite && "px-3 py-2")}>
              <span className="w-16 shrink-0 text-xs text-muted">{ENTITY_LABELS[e.type] ?? e.type}</span>
              <Link to={e.url} className="min-w-0 flex-1 truncate font-medium text-accent hover:underline">
                {e.title}
              </Link>
              {e.status && <StatusBadge status={e.status} />}
              {canWrite && (
                <button type="button" onClick={() => remove.mutate({ type: e.type, id: e.id })} className={clsx("rounded p-1 text-muted hover:bg-danger-soft hover:text-danger", lite && "pointer-fine:opacity-0 group-hover:opacity-100 focus-visible:opacity-100")} aria-label={`Remove ${e.title}`} title="Remove evidence">
                  <X size={13} />
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {adding && (
        <div className="mt-3 space-y-2 rounded-lg border border-line p-3">
          <RefPicker projectSlug={slug} value={picked} onChange={setPicked} placeholder="Search runs, datasets, ideas…" />
          <div className="flex justify-end gap-2">
            <Button size="sm" variant="ghost" onClick={() => setAdding(false)}>
              Cancel
            </Button>
            <Button size="sm" variant="primary" loading={add.isPending} disabled={picked.length === 0} onClick={save}>
              Link evidence
            </Button>
          </div>
        </div>
      )}
      <ErrorBox error={add.error ?? remove.error} className="mt-2" />
    </Section>
  );
}

function StatusSwitch({ slug, result }: { slug: string; result: Result }) {
  const update = useUpdateResult(slug, result.id);
  // "checked" needs a teammate and a note (decision D5): it opens the check form
  const blocker = useCheckBlocker(result);
  const [checking, setChecking] = useState(false);
  return (
    <div>
      <div className="flex flex-wrap gap-1" role="radiogroup" aria-label="Result status">
        {RESULT_STATUSES.map((s) => (
          <button
            key={s}
            type="button"
            role="radio"
            aria-checked={result.status === s}
            title={s === "checked" && blocker && result.status !== s ? blocker : RESULT_STATUS_HELP[s]}
            disabled={update.isPending || (s === "checked" && result.status !== s && blocker !== null)}
            onClick={() => {
              if (result.status === s) return;
              if (s === "checked") setChecking(true);
              else update.mutate({ status: s as ResultStatus });
            }}
            className={clsx(
              "rounded-full border px-2.5 py-0.5 text-xs capitalize transition",
              result.status === s ? "border-accent bg-accent-soft font-medium text-accent" : "border-line text-muted hover:border-line-strong hover:text-fg",
              "disabled:cursor-not-allowed disabled:opacity-50",
            )}
          >
            {s}
          </button>
        ))}
      </div>
      <ErrorBox error={update.error} className="mt-2" />
      <CheckModal slug={slug} result={result} open={checking} onClose={() => setChecking(false)} />
    </div>
  );
}

export default function ResultPage() {
  const slug = useProjectSlug();
  const { findingId = "" } = useParams();
  const navigate = useNavigate();
  const canWrite = useCanWrite(slug);
  const { data: result, isLoading, error } = useResult(slug, findingId);
  const del = useDeleteResult(slug);
  const [editing, setEditing] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [addingEvidence, setAddingEvidence] = useState(false);
  const [lite] = useLite();
  const check = useCheckActions(slug, result, canWrite);
  if (isLoading) return <PageSpinner />;
  if (error || !result) return <ErrorBox error={error ?? "Result not found"} />;

  const menu: MenuItem[] = [
    {
      label: "Report an issue",
      icon: <Bug size={14} />,
      onClick: () => openReportIssue({ affects: [{ type: "finding", id: result.id, title: result.title }] }),
    },
    {
      label: "Log the step that made it",
      icon: <Footprints size={14} />,
      onClick: () => openLogStep({ stage: result.stage ?? undefined, outputs: [{ type: "finding", id: result.id, title: result.title }] }),
    },
    { divider: true },
    { label: "Delete result", icon: <Trash size={14} />, danger: true, onClick: () => setConfirmDelete(true) },
  ];

  return (
    <EntityPageShell
      projectSlug={slug}
      targetType="finding"
      targetId={result.id}
      breadcrumbs={lite ? [{ label: "Experiments", to: `/p/${slug}/experiments` }, { label: result.title }] : [{ label: "Results", to: `/p/${slug}/results` }]}
      title={<span className={clsx(result.status === "retracted" && "line-through decoration-danger/60")}>{result.title}</span>}
      badges={
        <>
          <StatusBadge status={result.status} />
          {result.stage && <StageBadge stage={result.stage} />}
          <IssueBadge hits={result.open_issues} />
          <FixedIssueBadge hits={result.fixed_issues} />
        </>
      }
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-1.5">
          Shared by <ActorBadge actor={result.created_by} size="sm" /> · <TimeAgo date={result.created_at} />
        </span>
      }
      actions={
        canWrite && (
          <>
            <Button icon={<Pencil size={14} />} onClick={() => setEditing(true)}>
              Edit
            </Button>
          </>
        )
      }
      moreItems={canWrite ? menu : undefined}
      liteMoreItems={canWrite ? [...check.items, { label: "Add evidence", icon: <Plus size={14} />, onClick: () => setAddingEvidence(true) }] : undefined}
      liteActions={
        canWrite && (
          <Button icon={<Pencil size={15} />} onClick={() => setEditing(true)}>
            Edit
          </Button>
        )
      }
      status={<StatusBadge status={result.status} />}
      properties={
        lite
          ? {
              title: "Result properties",
              rows: [
                { label: "Shared", value: formatDate(result.created_at) },
              ],
            }
          : undefined
      }
      side={
        lite ? (
          canWrite ? (
            <div>
              <div className="mb-1.5 text-sm text-muted">Change the status</div>
              <StatusSwitch slug={slug} result={result} />
            </div>
          ) : undefined
        ) : (
        <section className="space-y-2">
          {canWrite ? (
            <div>
              <div className="mb-1.5 text-sm text-muted">Status</div>
              <StatusSwitch slug={slug} result={result} />
            </div>
          ) : (
            <SideProp label="Status">
              <StatusBadge status={result.status} />
            </SideProp>
          )}
          <SideProp label="Shared">{formatDate(result.created_at)}</SideProp>
          {result.checked_by && <SideProp label="Checked by">{result.checked_by.name}</SideProp>}
          {new Date(result.updated_at).getTime() - new Date(result.created_at).getTime() > 60_000 && (
            <SideProp label="Updated">
              <TimeAgo date={result.updated_at} />
            </SideProp>
          )}
        </section>
        )
      }
    >
      {result.status === "retracted" && (
        <div role="note" className="rounded-lg border border-danger/30 bg-danger-soft px-4 py-2.5 text-sm text-danger">
          This result was retracted. It is kept so the trail stays complete.
        </div>
      )}
      {lite ? (
        <>
          <LiteCheckLine result={result} />
          {check.modals}
        </>
      ) : (
        <CheckPanel slug={slug} result={result} canWrite={canWrite} />
      )}
      <IssuesAlert hits={result.open_issues} noun="result" />
      <FixedIssuesAlert hits={result.fixed_issues} noun="result" />
      <Figures slug={slug} resultId={result.id} />
      <ResultBody slug={slug} result={result} canWrite={canWrite} lite={lite} />
      <Evidence slug={slug} result={result} canWrite={canWrite} lite={lite} adding={addingEvidence} setAdding={setAddingEvidence} />

      <ResultFormModal projectSlug={slug} open={editing} onClose={() => setEditing(false)} result={result} />
      <Modal
        open={confirmDelete}
        onClose={() => setConfirmDelete(false)}
        title="Delete this result?"
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirmDelete(false)}>
              Cancel
            </Button>
            <Button variant="danger" loading={del.isPending} onClick={() => del.mutate(result.id, { onSuccess: () => navigate(`/p/${slug}/results`) })}>
              Delete
            </Button>
          </>
        }
      >
        <p className="text-sm text-muted">Its figures and evidence links are removed too. If the claim turned out wrong, marking it "retracted" keeps the trail.</p>
        <ErrorBox error={del.error} />
      </Modal>
    </EntityPageShell>
  );
}

/** The result's Markdown in the document view (margin comments, suggested edits). */
function ResultBody({ slug, result, canWrite, lite }: { slug: string; result: Result; canWrite: boolean; lite: boolean }) {
  const update = useUpdateResult(slug, result.id);
  return (
    <DocumentView
      projectSlug={slug}
      markdown={result.body}
      target={{ type: "finding", id: result.id }}
      variant="plain"
      editable={canWrite}
      onEdit={(body) => update.mutateAsync({ body })}
      showEdit={false}
      lite={lite}
      empty={<p className="text-sm text-muted">No details written.</p>}
    />
  );
}
