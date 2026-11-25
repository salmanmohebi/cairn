import clsx from "clsx";
import { Bug, ChevronLeft, ChevronRight, FileText, Footprints, Pencil, Plus, Repeat, Trash, Undo2, X } from "lucide-react";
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
  type RefInput,
  type Result,
  type ResultInput,
  type ResultStatus,
} from "@/api/log";
import { useEvidenceReruns } from "@/api/runs";
import { ActorBadge, Button, DocumentView, EntityPageShell, ErrorBox, FixedIssuesAlert, Input, IssuesAlert, LinksPanel, Modal, PageSpinner, StatusBadge, TimeAgo, type MenuItem } from "@/components";
import { HowDoWeKnow, TrustChip } from "@/components/TrustChip";
import { openLogStep } from "@/layout/logStep";
import { openReportIssue } from "@/layout/reportIssue";
import { TrustLine, useCheckActions } from "./ResultCheck";
import { ResultFormModal } from "./ResultForm";
import { LOCKED, OUTCOMES, OUTCOME_WORD, usePatchResult, type Outcome, type TrustResult } from "./resultTrust";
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

function Evidence({ slug, result, canWrite, adding, setAdding }: { slug: string; result: Result; canWrite: boolean; adding: boolean; setAdding: (on: boolean) => void }) {
  // a published or retracted result loses evidence only through "Amend…" (with a reason)
  const canRemove = canWrite && !LOCKED.includes(result.status);
  const add = useAddEvidence(slug, result.id);
  const remove = useRemoveEvidence(slug, result.id);
  const [picked, setPicked] = useState<PickedRef[]>([]);
  const save = async () => {
    for (const r of toRefs(picked)) await add.mutateAsync(r).catch(() => undefined);
    setPicked([]);
    setAdding(false);
  };
  const hidden = Object.entries(result.hidden_evidence ?? {});
  const hiddenLine = hidden.length > 0 && (
    <p className="text-sm text-muted">
      {hidden.map(([t, n]) => `${n} ${(ENTITY_LABELS[t as keyof typeof ENTITY_LABELS] ?? t).toLowerCase()}${n === 1 ? "" : "s"}`).join(", ")} (not shared with you)
    </p>
  );
  if (result.evidence.length === 0 && !adding && hiddenLine)
    return <Section title="Evidence">{hiddenLine}</Section>;
  if (result.evidence.length === 0 && !adding)
    return (
      <Section title="Evidence">
        <p className="text-sm text-muted">
          No evidence yet. A result without evidence stays a draft and cannot be checked.{" "}
          {canWrite && (
            <button type="button" onClick={() => setAdding(true)} className="text-accent underline">
              Add evidence
            </button>
          )}
        </p>
      </Section>
    );
  return (
    <Section title="Evidence">
      <ul className="space-y-1">
        {result.evidence.map((e) => (
          <li key={e.link_id} className="group flex items-center gap-2 text-sm">
            <span className="w-16 shrink-0 text-xs text-muted">{ENTITY_LABELS[e.type] ?? e.type}</span>
            <Link to={e.url} className="min-w-0 flex-1 truncate font-medium text-accent hover:underline">
              {e.title}
            </Link>
            {e.status && <StatusBadge status={e.status} />}
            {canRemove && (
              <button
                type="button"
                onClick={() => remove.mutate({ type: e.type, id: e.id })}
                className="rounded p-1 text-muted pointer-fine:opacity-0 group-hover:opacity-100 hover:bg-danger-soft hover:text-danger focus-visible:opacity-100"
                aria-label={`Remove ${e.title}`}
                title="Remove evidence"
              >
                <X size={13} />
              </button>
            )}
          </li>
        ))}
      </ul>
      {hiddenLine && <div className="mt-1">{hiddenLine}</div>}
      {adding && (
        <div className="mt-3 space-y-2 rounded-lg border border-line p-3">
          <RefPicker projectSlug={slug} value={picked} onChange={setPicked} placeholder="Search runs, datasets, ideas…" />
          <div className="flex justify-end gap-2">
            <Button size="sm" variant="ghost" onClick={() => setAdding(false)}>
              Cancel
            </Button>
            <Button size="sm" variant="primary" loading={add.isPending} disabled={picked.length === 0} onClick={save}>
              Add evidence
            </Button>
          </div>
        </div>
      )}
      <ErrorBox error={add.error ?? remove.error} className="mt-2" />
    </Section>
  );
}

/** "Newer run available": an evidence run has a redo that is done (after a fix or a failure).
 * One action, "Use the new runs", swaps the evidence in one change (Undo as for any edit).
 * Also the reproduction verdicts of the evidence runs. Quiet lines; nothing when there is none. */
function NewerRuns({ slug, result, canWrite }: { slug: string; result: Result; canWrite: boolean }) {
  const { data } = useEvidenceReruns(slug, result.id);
  const update = useUpdateResult(slug, result.id);
  const newer = data?.newer ?? [];
  const verdicts = (data?.reproductions ?? []).filter((v) => v.verdict === "reproduced" || v.verdict === "differs");
  if (newer.length === 0 && verdicts.length === 0) return null;
  const locked = LOCKED.includes(result.status);
  const swap = () => {
    const evidence = (data?.evidence_after_swap ?? []).map((ref) => {
      const at = ref.indexOf(":");
      return { type: ref.slice(0, at), id: ref.slice(at + 1) } as RefInput;
    });
    // a published result changes only with a one-line reason (the same as "Amend…")
    const body: Partial<ResultInput> & { amend_reason?: string } = { evidence, ...(locked ? { amend_reason: "Use the new runs (redo after a fix)" } : {}) };
    update.mutate(body);
  };
  return (
    <div role="note" className="space-y-1 text-sm">
      {newer.map((n) => (
        <p key={n.run.id} className="flex flex-wrap items-baseline gap-x-1.5 text-muted">
          <Repeat size={14} className="translate-y-0.5 text-warn" aria-hidden />
          Newer run available:
          <Link to={n.newer.url} className="text-accent hover:underline">
            {n.newer.title}
          </Link>
          redoes
          <Link to={n.run.url} className="text-accent hover:underline">
            {n.run.title}
          </Link>
          {n.metric && n.before !== null && n.after !== null && (
            <span className="font-mono text-xs">
              ({n.metric} {n.before} → {n.after})
            </span>
          )}
        </p>
      ))}
      {newer.length > 0 && canWrite && (
        <Button size="sm" loading={update.isPending} onClick={swap}>
          Use the new runs
        </Button>
      )}
      {verdicts.map((v) => (
        <p key={`${v.original_id}:${v.new_run_id}`} className="text-muted">
          {v.verdict === "reproduced" ? "Reproduced" : "Did not reproduce"} by {v.by?.user?.name ?? "someone"}
          {v.new_run && (
            <>
              {" "}
              in{" "}
              <Link to={v.new_run.url} className="text-accent hover:underline">
                {v.new_run.title}
              </Link>
            </>
          )}
          {v.verdict === "differs" && <span> · {v.text.replace(/^differs: /, "")}</span>}
        </p>
      ))}
      {update.error && <ErrorBox error={update.error} />}
    </div>
  );
}

/** The header status of a result: the trust chip, plus "Draft" / "Published" (quiet). */
function ResultHeaderStatus({ result }: { result: TrustResult }) {
  if (!result.trust) return <StatusBadge status={result.status} />;
  const extra = result.status === "draft" ? "Draft" : result.status === "published" ? "Published" : null;
  return (
    <span className="inline-flex flex-wrap items-center gap-x-1.5">
      <TrustChip trust={result.trust} short className="text-sm" />
      {extra && <span className="text-meta text-muted">· {extra}</span>}
    </span>
  );
}

const STATUS_LABELS: Record<ResultStatus, string> = { draft: "Draft", checked: "Checked", published: "Published", retracted: "Retracted" };

export default function ResultPage() {
  const slug = useProjectSlug();
  const { findingId = "" } = useParams();
  const navigate = useNavigate();
  const canWrite = useCanWrite(slug);
  const { data, isLoading, error } = useResult(slug, findingId);
  const result = data as TrustResult | undefined;
  const del = useDeleteResult(slug);
  const update = useUpdateResult(slug, findingId);
  const [editing, setEditing] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [addingEvidence, setAddingEvidence] = useState(false);
  const [retracting, setRetracting] = useState(false);
  const patch = usePatchResult(slug, findingId);
  const check = useCheckActions(slug, result, canWrite);
  if (isLoading) return <PageSpinner />;
  if (error || !result) return <ErrorBox error={error ?? "Result not found"} />;

  const locked = LOCKED.includes(result.status);
  const outcome: Outcome = result.outcome ?? "positive";
  const menu: MenuItem[] = [
    ...check.items,
    { label: "Add evidence", icon: <Plus size={14} />, onClick: () => setAddingEvidence(true) },
    ...(result.status === "published" ? [{ label: "Retract…", icon: <Undo2 size={14} />, onClick: () => setRetracting(true) }] : []),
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
    { label: "Delete result", icon: <Trash size={14} />, danger: true, onClick: () => setConfirmDelete(true) },
  ];
  // "checked" needs a teammate and a note (decision D5): picking it opens the check form
  const statusOptions = RESULT_STATUSES.filter((s) => s !== "checked" || check.canCheck || result.status === "checked").map((s) => ({ value: s, label: STATUS_LABELS[s] }));

  return (
    <EntityPageShell
      projectSlug={slug}
      targetType="finding"
      targetId={result.id}
      showLinks={false}
      breadcrumbs={[{ label: "Experiments", to: `/p/${slug}/experiments` }, { label: result.title }]}
      title={<span className={clsx(result.status === "retracted" && "line-through decoration-danger/60")}>{result.title}</span>}
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-1.5">
          <HowDoWeKnow projectSlug={slug} type="finding" id={result.id} />
          Shared by <ActorBadge actor={result.created_by} size="sm" /> · <TimeAgo date={result.created_at} />
        </span>
      }
      actions={
        canWrite && (
          <Button icon={<Pencil size={15} />} onClick={() => setEditing(true)} title={locked ? `This result is ${result.status}: a change needs a one-line reason.` : undefined}>
            {locked ? "Amend…" : "Edit"}
          </Button>
        )
      }
      moreItems={canWrite ? menu : undefined}
      // the issue banner below says it ("A known issue may affect this result")
      missingSkip={["open_issue"]}
      properties={{
        canEdit: canWrite,
        saving: update.isPending,
        rows: [
          {
            label: "Status",
            // the one trust signal (no raw status word next to it); "Draft" or "Published" only
            // when that adds something
            value: <ResultHeaderStatus result={result} />,
            // published or retracted: the status changes through "Amend…" or "Retract…" (with a reason)
            edit: locked
              ? undefined
              : {
                  type: "select",
                  value: result.status,
                  options: statusOptions,
                  onChange: (v) => (v === "checked" ? check.startCheck() : update.mutate({ status: v as ResultStatus })),
                },
          },
          {
            label: "Outcome",
            inline: outcome !== "positive",
            value: OUTCOME_WORD[outcome],
            edit: locked
              ? undefined
              : { type: "select", value: outcome, options: OUTCOMES.map((o) => ({ value: o.value, label: o.label })), onChange: (v) => patch.mutate({ outcome: v as Outcome }) },
          },
          { label: "Updated", inline: false, value: <TimeAgo date={result.updated_at} /> },
        ],
        footer: <p>{RESULT_STATUS_HELP[result.status]}</p>,
      }}
    >
      {(update.error || patch.error) && <ErrorBox error={update.error ?? patch.error} />}
      {result.status === "retracted" && (
        <div role="note" className="rounded-lg border border-danger/30 bg-danger-soft px-4 py-2.5 text-sm text-danger">
          This result was retracted. It is kept so the trail stays complete.
        </div>
      )}
      <TrustLine slug={slug} result={result} />
      {check.modals}
      <IssuesAlert hits={result.open_issues} noun="result" />
      <FixedIssuesAlert hits={result.fixed_issues} noun="result" />
      <Figures slug={slug} resultId={result.id} />
      <Evidence slug={slug} result={result} canWrite={canWrite} adding={addingEvidence} setAdding={setAddingEvidence} />
      <NewerRuns slug={slug} result={result} canWrite={canWrite} />
      {/* "How we got here", right under the evidence it walks from */}
      <LinksPanel projectSlug={slug} targetType="finding" targetId={result.id} />
      <ResultBody slug={slug} result={result} canWrite={canWrite && !locked} />
      <RetractModal slug={slug} result={result} open={retracting} onClose={() => setRetracting(false)} />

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
            <Button variant="danger" loading={del.isPending} onClick={() => del.mutate(result.id, { onSuccess: () => navigate(`/p/${slug}/experiments`) })}>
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

/** "Interpretation and limits": the result's Markdown in the document view (margin comments,
 * suggested edits), quieter than the claim. A published result is edited through "Amend…". */
function ResultBody({ slug, result, canWrite }: { slug: string; result: Result; canWrite: boolean }) {
  const update = useUpdateResult(slug, result.id);
  return (
    <Section title="Interpretation and limits" className="text-muted">
      <DocumentView
        projectSlug={slug}
        markdown={result.body}
        target={{ type: "finding", id: result.id }}
        variant="plain"
        editable={canWrite}
        onEdit={(body) => update.mutateAsync({ body })}
        showEdit={false}
        empty={<p className="text-sm text-muted">Nothing written yet: what it means and where it may not hold.</p>}
      />
    </Section>
  );
}

/** Retract a published result with a one-line reason (it stays in the trail). */
function RetractModal({ slug, result, open, onClose }: { slug: string; result: Result; open: boolean; onClose: () => void }) {
  const patch = usePatchResult(slug, result.id);
  const [reason, setReason] = useState("");
  const submit = () => reason.trim() && patch.mutate({ status: "retracted", amend_reason: reason.trim() }, { onSuccess: onClose });
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Retract this result?"
      size="sm"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="danger" loading={patch.isPending} disabled={!reason.trim()} onClick={submit}>
            Retract
          </Button>
        </>
      }
    >
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <p className="text-sm text-muted">The result stays in the trail, marked as retracted.</p>
        <Input label="Why?" value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} placeholder="The baseline used the wrong split." autoFocus />
        <ErrorBox error={patch.error} />
      </form>
    </Modal>
  );
}
