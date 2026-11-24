/** One decision (ADR style): context, decision, alternatives, status, supersede chain (module D). */
import clsx from "clsx";
import { CalendarDays, Check, GitCommitVertical, Pencil, Replace, Trash, Undo2, X } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { ApiError, errorMessage } from "@/api/client";
import { useCanWrite, useProject, useProjectSlug } from "@/api/core";
import { useDecision, useDeleteDecision, useSupersedeDecision, useUpdateDecision, type DecisionDetail, type DecisionPatch, type DecisionStatus } from "@/api/tasks";
import {
  ActorBadge,
  Button,
  ButtonLink,
  EmptyState,
  EntityPageShell,
  ErrorBox,
  Input,
  DocumentView,
  MentionTextarea,
  Modal,
  PageSpinner,
  StatusBadge,
  TimeAgo,
  formatDate,
  type MenuItem,
} from "@/components";
import { useUndoToast } from "@/components/UndoToast";
import { DECISION_STATUS_HELP, decisionStatusOptions, NewDecisionModal } from "./decisionShared";
import type { PropertiesPanelProps } from "@/components/PropertiesPanel";
import { EntityHistory } from "./shared";

export default function DecisionPage() {
  const slug = useProjectSlug();
  const { number } = useParams();
  const { data, isLoading, error } = useDecision(slug, number);
  if (isLoading) return <PageSpinner label="Loading decision…" />;
  if (error || !data) {
    const missing = error instanceof ApiError && error.status === 404;
    return missing ? (
      <EmptyState title="Decision not found" action={<ButtonLink to={`/p/${slug}/decisions`}>Back to decisions</ButtonLink>}>
        There is no decision D{number} in this project.
      </EmptyState>
    ) : (
      <ErrorBox error={error ?? "Could not load the decision."} />
    );
  }
  return <DecisionView slug={slug} d={data} />;
}

type SectionKey = "context" | "decision" | "alternatives";
const SECTIONS: { key: SectionKey; title: string; empty: string; hint: string }[] = [
  { key: "context", title: "Context", empty: "No context written.", hint: "Why did we need to decide? What was the situation?" },
  { key: "decision", title: "Decision", empty: "The decision is not written yet.", hint: "What we will do." },
  { key: "alternatives", title: "Alternatives considered", empty: "No alternatives written.", hint: "Other options and why we did not take them." },
];

function DecisionView({ slug, d }: { slug: string; d: DecisionDetail }) {
  const canWrite = useCanWrite(slug);
  const { data: project } = useProject(slug);
  const isOwner = project?.my_role === "owner";
  const key = String(d.number);
  const update = useUpdateDecision(slug, key);
  const [editing, setEditing] = useState(false);
  const [replace, setReplace] = useState<"" | "ask" | "new">("");
  const [deleting, setDeleting] = useState(false);
  const save = (patch: DecisionPatch) => update.mutate(patch);
  const undoToast = useUndoToast();
  // a proposed decision: Accept (the main action) or Decline, the same words as Home and the
  // Inbox; Undo puts it back to proposed
  const decide = (status: "accepted" | "rejected") =>
    update.mutate(
      { status },
      {
        onSuccess: () =>
          undoToast({
            message: status === "accepted" ? `D${d.number} accepted` : `D${d.number} declined`,
            undo: () => update.mutateAsync({ status: "proposed" }),
          }),
      },
    );
  const proposed = d.status === "proposed";

  const menu: MenuItem[] = [
    ...(proposed ? [{ label: "Edit", icon: <Pencil size={14} />, onClick: () => setEditing(true) }] : []),
    ...(d.status === "rejected" || d.status === "superseded" ? [{ label: "Re-open", icon: <Undo2 size={14} />, onClick: () => save({ status: "proposed" }) }] : []),
    ...(d.status !== "superseded" ? [{ label: "Replace…", icon: <Replace size={14} />, onClick: () => setReplace("ask") }] : []),
    ...(isOwner ? [{ label: "Delete decision", icon: <Trash size={14} />, danger: true, onClick: () => setDeleting(true) }] : []),
  ];

  return (
    <EntityPageShell
      projectSlug={slug}
      targetType="decision"
      targetId={d.id}
      breadcrumbs={[{ label: "Decisions", to: `/p/${slug}/decisions` }, { label: `D${d.number}` }]}
      title={
        <span className={clsx(d.status === "superseded" && "text-muted")}>
          <span className="mr-2 font-mono font-normal text-muted">D{d.number}</span>
          {d.title}
        </span>
      }
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-1">
          Recorded by <ActorBadge actor={d.created_by} size="sm" /> <TimeAgo date={d.created_at} />
        </span>
      }
      actions={
        canWrite &&
        !editing &&
        (proposed ? (
          <>
            <Button variant="primary" icon={<Check size={15} />} loading={update.isPending && update.variables?.status === "accepted"} onClick={() => decide("accepted")}>
              Accept
            </Button>
            <Button icon={<X size={15} />} loading={update.isPending && update.variables?.status === "rejected"} onClick={() => decide("rejected")}>
              Decline
            </Button>
          </>
        ) : (
          <Button icon={<Pencil size={15} />} onClick={() => setEditing(true)}>
            Edit
          </Button>
        ))
      }
      moreItems={canWrite ? menu : undefined}
      // the empty "Alternatives considered" section already says it is missing
      missingSkip={editing ? undefined : ["alternatives"]}
      properties={decisionProperties(slug, d, canWrite, save)}
      side={
        <>
          <DecisionSide slug={slug} d={d} />
          <EntityHistory projectSlug={slug} entityType="decision" entityId={d.id} />
        </>
      }
    >
      {d.superseded_by && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-warn/30 bg-warn-soft px-4 py-3 text-sm text-warn">
          <Replace size={16} aria-hidden />
          <span>This decision was replaced by</span>
          <Link to={`/p/${slug}/decisions/${d.superseded_by.number}`} className="font-semibold underline">
            D{d.superseded_by.number} {d.superseded_by.title}
          </Link>
        </div>
      )}
      {update.error && <ErrorBox error={errorMessage(update.error)} />}
      {editing ? (
        <EditDecision slug={slug} d={d} onDone={() => setEditing(false)} />
      ) : (
        // all sections in one document view (one margin for the comments, like one Google Doc)
        <DocumentView
          projectSlug={slug}
          markdown=""
          target={{ type: "decision", id: d.id }}
          variant="plain"
          editable={canWrite}
          showEdit={false}
          sections={SECTIONS.map((s) => ({
            field: s.key === "decision" ? undefined : s.key,
            title: <h2 className="mb-2 text-sm font-semibold text-muted">{s.title}</h2>,
            markdown: d[s.key],
            onEdit: (text: string) => update.mutateAsync({ [s.key]: text }),
            className: s.key === "decision" ? "border-l-2 border-accent pl-4" : undefined,
            empty: (
              <p className="text-sm text-muted">
                {s.empty}{" "}
                {canWrite && (
                  <button type="button" className="font-medium text-accent hover:underline" onClick={() => setEditing(true)}>
                    Write it
                  </button>
                )}
              </p>
            ),
          }))}
        />
      )}

      <ReplaceModal slug={slug} d={d} open={replace === "ask"} onClose={() => setReplace("")} onNew={() => setReplace("new")} />
      <NewDecisionModal open={replace === "new"} onClose={() => setReplace("")} projectSlug={slug} supersedes={{ number: d.number, title: d.title }} initial={{ title: d.title, context: d.context, alternatives: d.alternatives }} />
      <DeleteDecisionModal slug={slug} d={d} open={deleting} onClose={() => setDeleting(false)} />
    </EntityPageShell>
  );
}

function EditDecision({ slug, d, onDone }: { slug: string; d: DecisionDetail; onDone: () => void }) {
  const update = useUpdateDecision(slug, String(d.number));
  const [f, setF] = useState({ title: d.title, context: d.context, decision: d.decision, alternatives: d.alternatives });
  const submit = () => update.mutate({ ...f, title: f.title.trim() }, { onSuccess: onDone });
  return (
    <form
      className="space-y-4 rounded-lg border border-line bg-surface p-4"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) submit();
        if (e.key === "Escape") onDone();
      }}
    >
      <Input label="Title" value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} autoFocus />
      {SECTIONS.map((s) => (
        <MentionTextarea key={s.key} projectSlug={slug} label={s.title} hint={s.hint} rows={s.key === "decision" ? 4 : 5} value={f[s.key]} onChange={(e) => setF({ ...f, [s.key]: e.target.value })} />
      ))}
      {update.error && <ErrorBox error={errorMessage(update.error)} />}
      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" loading={update.isPending} disabled={!f.title.trim()}>
          Save
        </Button>
      </div>
    </form>
  );
}

/** The properties: status in the header, the date under the title. */
function decisionProperties(slug: string, d: DecisionDetail, canWrite: boolean, onSave: (p: DecisionPatch) => void): PropertiesPanelProps {
  const statusOpts = d.status === "superseded" ? [...decisionStatusOptions, { value: "superseded", label: "Superseded" }] : decisionStatusOptions;
  return {
    canEdit: canWrite,
    rows: [
      { label: "Status", value: <StatusBadge status={d.status} />, edit: { type: "select", value: d.status, options: statusOpts, onChange: (v) => onSave({ status: v as DecisionStatus }) } },
      {
        label: "Decided on",
        value: d.decided_on ? formatDate(d.decided_on + "T00:00:00") : undefined,
        edit: { type: "date", value: d.decided_on ?? "", onChange: (v) => onSave({ decided_on: v || null }) },
        inline: true,
      },
    ],
    footer: (
      <>
        <p>{DECISION_STATUS_HELP[d.status]}</p>
        {d.source_meeting && (
          <p className="flex items-center gap-1">
            <CalendarDays size={12} aria-hidden /> From meeting{" "}
            <Link to={`/p/${slug}/meetings/${d.source_meeting.id}`} className="font-medium text-accent hover:underline">
              {d.source_meeting.title}
            </Link>
          </p>
        )}
      </>
    ),
  };
}

function DecisionSide({ slug, d }: { slug: string; d: DecisionDetail }) {
  return (
    <>
      {d.chain.length > 1 && (
        <section aria-label="Decision history chain">
          <h3 className="mb-2 text-sm font-semibold text-muted">Replaces and replaced by</h3>
          <ol className="space-y-0.5">
            {d.chain.map((c, i) => {
              const current = c.id === d.id;
              return (
                <li key={c.id} className="relative flex items-start gap-2 text-sm">
                  <span className="flex flex-col items-center pt-0.5 text-muted" aria-hidden>
                    <GitCommitVertical size={16} className={current ? "text-accent" : undefined} />
                    {i < d.chain.length - 1 && <span className="h-3 w-px bg-line" />}
                  </span>
                  <span className="min-w-0 flex-1">
                    {current ? (
                      <span className="font-semibold text-fg">
                        D{c.number} {c.title}
                      </span>
                    ) : (
                      <Link to={`/p/${slug}/decisions/${c.number}`} className={clsx("hover:text-accent hover:underline", c.status === "superseded" ? "text-muted" : "text-fg")}>
                        D{c.number} {c.title}
                      </Link>
                    )}
                    <span className="ml-1.5 align-middle">
                      <StatusBadge status={c.status} />
                    </span>
                  </span>
                </li>
              );
            })}
          </ol>
          <p className="mt-1 text-xs text-muted">Oldest first. The last accepted one is the one in force.</p>
        </section>
      )}
    </>
  );
}

/** "Replace…": by a new decision (written now) or by one that already exists. */
function ReplaceModal({ slug, d, open, onClose, onNew }: { slug: string; d: DecisionDetail; open: boolean; onClose: () => void; onNew: () => void }) {
  const supersede = useSupersedeDecision(slug, String(d.number));
  const [how, setHow] = useState<"new" | "existing">("new");
  const [by, setBy] = useState("");
  const close = () => {
    setBy("");
    setHow("new");
    supersede.reset();
    onClose();
  };
  const submit = () => {
    if (how === "new") return onNew();
    if (!by.trim()) return;
    supersede.mutate(by.trim().replace(/^d/i, ""), { onSuccess: close });
  };
  return (
    <Modal
      open={open}
      onClose={close}
      title={`Replace D${d.number}`}
      size="sm"
      footer={
        <>
          <Button variant="ghost" onClick={close}>
            Cancel
          </Button>
          <Button variant="primary" onClick={submit} loading={supersede.isPending} disabled={how === "existing" && !by.trim()}>
            {how === "new" ? "Write the new decision" : "Mark as replaced"}
          </Button>
        </>
      }
    >
      <fieldset className="space-y-3 text-sm">
        <legend className="sr-only">Replace with</legend>
        <label className="flex items-start gap-2">
          <input type="radio" name="replace-how" className="mt-1 accent-[var(--color-accent)]" checked={how === "new"} onChange={() => setHow("new")} />
          <span>
            <span className="font-medium text-fg">A new decision</span>
            <span className="block text-muted">Write it now. It starts with this decision's text.</span>
          </span>
        </label>
        <label className="flex items-start gap-2">
          <input type="radio" name="replace-how" className="mt-1 accent-[var(--color-accent)]" checked={how === "existing"} onChange={() => setHow("existing")} />
          <span>
            <span className="font-medium text-fg">A decision that already exists</span>
          </span>
        </label>
        {how === "existing" && (
          <Input label="Newer decision" value={by} onChange={(e) => setBy(e.target.value)} placeholder="e.g. D7 or 7" hint="The number of the decision that replaces this one." onKeyDown={(e) => e.key === "Enter" && submit()} autoFocus />
        )}
        {supersede.error && <ErrorBox error={errorMessage(supersede.error)} />}
      </fieldset>
    </Modal>
  );
}

function DeleteDecisionModal({ slug, d, open, onClose }: { slug: string; d: DecisionDetail; open: boolean; onClose: () => void }) {
  const del = useDeleteDecision(slug);
  const navigate = useNavigate();
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Delete this decision?"
      size="sm"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="danger" loading={del.isPending} onClick={() => del.mutate(d.id, { onSuccess: () => navigate(`/p/${slug}/decisions`, { replace: true }) })}>
            Delete
          </Button>
        </>
      }
    >
      <p className="text-sm text-muted">Decisions are a record of the past. Usually it is better to mark a decision as rejected or replace it with a new one. Delete only mistakes.</p>
      {del.error && <ErrorBox className="mt-3" error={errorMessage(del.error)} />}
    </Modal>
  );
}
