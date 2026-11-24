/** One decision (ADR style): context, decision, alternatives, status, supersede chain (module D). */
import clsx from "clsx";
import { ArrowRight, CalendarDays, Check, GitCommitVertical, Pencil, Replace, Trash, Undo2, X } from "lucide-react";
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
import { DECISION_STATUS_HELP, decisionStatusOptions, NewDecisionModal } from "./decisionShared";
import type { PropertiesPanelProps } from "@/components/PropertiesPanel";
import { useLite } from "@/layout/lite";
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
  const [replacing, setReplacing] = useState(false);
  const [linking, setLinking] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [lite] = useLite();
  const save = (patch: DecisionPatch) => update.mutate(patch);

  const menu: MenuItem[] = [
    ...(lite ? [] : [{ label: "Edit", icon: <Pencil size={14} />, onClick: () => setEditing(true) }]),
    { label: "Replace with a new decision", icon: <Replace size={14} />, onClick: () => setReplacing(true) },
    { label: "Mark as replaced by…", icon: <ArrowRight size={14} />, onClick: () => setLinking(true) },
    ...(isOwner ? ([{ divider: true }, { label: "Delete decision", icon: <Trash size={14} />, danger: true, onClick: () => setDeleting(true) }] as MenuItem[]) : []),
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
      badges={
        <>
          <StatusBadge status={d.status} />
          {d.decided_on && (
            <span className="inline-flex items-center gap-1 text-xs text-muted">
              <CalendarDays size={12} aria-hidden /> decided {formatDate(d.decided_on + "T00:00:00")}
            </span>
          )}
        </>
      }
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-1">
          Recorded by <ActorBadge actor={d.created_by} size="sm" /> <TimeAgo date={d.created_at} />
        </span>
      }
      actions={
        canWrite && (
          <>
            {d.status === "proposed" && (
              <>
                <Button variant="primary" icon={<Check size={15} />} onClick={() => save({ status: "accepted" })} loading={update.isPending && update.variables?.status === "accepted"}>
                  Accept
                </Button>
                <Button icon={<X size={15} />} onClick={() => save({ status: "rejected" })} loading={update.isPending && update.variables?.status === "rejected"}>
                  Reject
                </Button>
              </>
            )}
            {(d.status === "rejected" || d.status === "superseded") && (
              <Button icon={<Undo2 size={15} />} onClick={() => save({ status: "proposed" })}>
                Re-open
              </Button>
            )}
          </>
        )
      }
      moreItems={canWrite ? menu : undefined}
      liteActions={
        canWrite &&
        !editing && (
          <Button icon={<Pencil size={15} />} onClick={() => setEditing(true)}>
            Edit
          </Button>
        )
      }
      properties={decisionProperties(slug, d, canWrite, save)}
      side={
        <>
          <DecisionSide slug={slug} d={d} />
          {lite && <EntityHistory projectSlug={slug} entityType="decision" entityId={d.id} />}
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
      ) : lite ? (
        // Lite: all sections in one document view (one margin for the notes, like one Google Doc)
        <DocumentView
          projectSlug={slug}
          markdown=""
          target={{ type: "decision", id: d.id }}
          variant="plain"
          editable={canWrite}
          showEdit={false}
          lite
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
      ) : (
        <div className="space-y-6">
          {SECTIONS.map((s) => (
            <section key={s.key}>
              <h2 className={clsx("mb-2 text-sm font-semibold tracking-wide uppercase", s.key === "decision" ? "text-accent" : "text-muted")}>{s.title}</h2>
              {d[s.key].trim() ? (
                <div className={clsx(s.key === "decision" && "rounded-lg border-l-4 border-accent bg-accent-soft/40 px-4 py-2")}>
                  {/* every section is a document view: notes in the margin on any part (SPEC Lite) */}
                  <DocumentView
                    projectSlug={slug}
                    markdown={d[s.key]}
                    target={{ type: "decision", id: d.id }}
                    field={s.key === "decision" ? undefined : s.key}
                    variant="plain"
                    editable={canWrite}
                    onEdit={(text) => update.mutateAsync({ [s.key]: text })}
                    showEdit={false}
                    historyHref={s.key === "decision" ? undefined : null}
                  />
                </div>
              ) : (
                <p className="text-sm text-muted">
                  {s.empty}{" "}
                  {canWrite && (
                    <button type="button" className="font-medium text-accent hover:underline" onClick={() => setEditing(true)}>
                      Write it
                    </button>
                  )}
                </p>
              )}
            </section>
          ))}
        </div>
      )}
      {!lite && (
        <div className="border-t border-line pt-6">
          <EntityHistory projectSlug={slug} entityType="decision" entityId={d.id} />
        </div>
      )}

      <NewDecisionModal open={replacing} onClose={() => setReplacing(false)} projectSlug={slug} supersedes={{ number: d.number, title: d.title }} initial={{ title: d.title, context: d.context, alternatives: d.alternatives }} />
      <SupersedeModal slug={slug} d={d} open={linking} onClose={() => setLinking(false)} />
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

/** The properties box (Full: side column; Lite: status in the header, the date under the title). */
function decisionProperties(slug: string, d: DecisionDetail, canWrite: boolean, onSave: (p: DecisionPatch) => void): PropertiesPanelProps {
  const statusOpts = d.status === "superseded" ? [...decisionStatusOptions, { value: "superseded", label: "Superseded" }] : decisionStatusOptions;
  return {
    title: "Decision properties",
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
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted">Supersede chain</h3>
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

function SupersedeModal({ slug, d, open, onClose }: { slug: string; d: DecisionDetail; open: boolean; onClose: () => void }) {
  const supersede = useSupersedeDecision(slug, String(d.number));
  const [by, setBy] = useState("");
  const submit = () =>
    supersede.mutate(by.trim().replace(/^d/i, ""), {
      onSuccess: () => {
        setBy("");
        onClose();
      },
    });
  return (
    <Modal
      open={open}
      onClose={onClose}
      title={`D${d.number} was replaced by…`}
      size="sm"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" onClick={submit} loading={supersede.isPending} disabled={!by.trim()}>
            Mark as replaced
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Input label="Newer decision" value={by} onChange={(e) => setBy(e.target.value)} placeholder="e.g. D7 or 7" hint="The number of the decision that replaces this one." onKeyDown={(e) => e.key === "Enter" && submit()} autoFocus />
        {supersede.error && <ErrorBox error={errorMessage(supersede.error)} />}
      </div>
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
