import clsx from "clsx";
import { ArrowRight, CircleCheck, CircleDot, LifeBuoy, Network, Pencil, Plus, RotateCcw, ShieldCheck, Trash, Wrench, X } from "lucide-react";
import { useCallback, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { ApiError } from "@/api/client";
import { useCanWrite, useMembers, useProject, useProjectSlug, type ImpactItem } from "@/api/core";
import type { RefInput } from "@/api/data";
import { ISSUE_KIND_LABELS, ISSUE_STATUS_LABELS, ISSUE_STATUSES, SEVERITIES, useAddAffects, useDeleteIssue, useImpact, useIssue, useRemoveAffects, useUpdateIssue, type Issue, type IssueKind, type IssueStatus, type Severity } from "@/api/data";
import { ActorBadge, Badge, Button, ButtonLink, buttonClass, ConfirmDialog, DocumentView, EmptyState, EntityPageShell, ErrorBox, Modal, PageSpinner, StatusBadge, Textarea, TimeAgo, typeLabel } from "@/components";
import { ConnectionsButton } from "@/components/connections";
import { useRerunPlan } from "@/api/runs";
import { EntityPicker, type PickedEntity } from "./EntityPicker";
import { IssueFormModal, issueKindOptions } from "./IssueForm";
import { countWords, SeverityBadge } from "./IssuesPage";

const VIA_LABEL: Record<string, string> = {
  affects: "directly affected",
  derived_from: "made from it",
  produced_by: "produced from it",
  evidence: "uses it as evidence",
  mentions: "mentions it",
};

type Transition = { to: IssueStatus; label: string; icon: ReactNode; variant?: "primary" | "secondary" };

function transitions(status: IssueStatus): Transition[] {
  switch (status) {
    case "open":
      return [
        { to: "confirmed", label: "Confirm", icon: <ShieldCheck size={14} /> },
        { to: "fixed", label: "Mark fixed", icon: <CircleCheck size={14} />, variant: "primary" },
      ];
    case "confirmed":
      return [{ to: "fixed", label: "Mark fixed", icon: <CircleCheck size={14} />, variant: "primary" }];
    default:
      return [{ to: "open", label: "Reopen", icon: <RotateCcw size={14} /> }];
  }
}

/** A quiet section of the page: a small heading with an optional action on the right. */
function Section({ title, action, children }: { title: ReactNode; action?: ReactNode; children: ReactNode }) {
  return (
    <section>
      <div className="mb-2 flex items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-muted">{title}</h2>
        {action}
      </div>
      {children}
    </section>
  );
}

function AffectsSection({ slug, issue, canWrite, impactTotal }: { slug: string; issue: Issue; canWrite: boolean; impactTotal: number }) {
  const add = useAddAffects(slug, issue.number);
  const remove = useRemoveAffects(slug, issue.number);
  const [picking, setPicking] = useState(false);
  return (
    <Section
      title={`Affects (${issue.affects.length})`}
      action={
        canWrite && (
          <Button size="sm" variant="ghost" icon={<Plus size={14} />} onClick={() => setPicking(true)}>
            Add
          </Button>
        )
      }
    >
      {issue.affects.length === 0 ? (
        <p className="text-sm text-muted">Nothing yet. Add the datasets, runs, results, steps or docs this issue affects, to see its impact.</p>
      ) : (
        <ul className="space-y-1">
          {issue.affects.map((a) => (
            <li key={a.link_id} className="group flex items-center gap-2 text-sm">
              <span className="shrink-0 text-meta text-muted">{typeLabel(a.target.type)}</span>
              <Link to={a.target.url} className="min-w-0 truncate text-accent hover:underline">
                {a.target.title}
              </Link>
              {a.note && <span className="hidden truncate text-xs text-muted sm:inline">{a.note}</span>}
              {a.target.status && <StatusBadge status={a.target.status} />}
              {canWrite && (
                <button
                  type="button"
                  aria-label={`Remove ${a.target.title}`}
                  onClick={() => remove.mutate(a.link_id)}
                  className="shrink-0 rounded p-1 text-muted hover:bg-subtle hover:text-danger sm:invisible sm:group-hover:visible sm:group-focus-within:visible"
                >
                  <X size={14} />
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {(add.error || remove.error) && <ErrorBox error={add.error ?? remove.error} className="mt-2" />}
      {impactTotal > 0 && (
        <details className="group mt-3">
          <summary className="inline-flex cursor-pointer list-none flex-wrap items-center gap-1.5 text-sm text-muted select-none hover:text-fg [&::-webkit-details-marker]:hidden">
            {/* the headline: how far it reaches, by type, without opening the list */}
            <span>
              Downstream: <span className="font-medium text-fg">{Object.keys(issue.downstream ?? {}).length ? countWords(issue.downstream ?? {}) : impactTotal}</span>
            </span>
            <span className="text-accent group-open:hidden">Show</span>
            <span className="hidden text-accent group-open:inline">Hide</span>
          </summary>
          <div className="mt-3">
            <ImpactList slug={slug} issue={issue} />
          </div>
        </details>
      )}
      {impactTotal > 0 && <RunsToRedo slug={slug} issue={issue} />}
      <Modal open={picking} onClose={() => setPicking(false)} title="What does this issue affect?" size="lg">
        <div className="space-y-3">
          <EntityPicker
            projectSlug={slug}
            exclude={issue.affects.map((a) => `${a.target.type}:${a.target.id}`)}
            onPick={(p) => add.mutate({ type: p.type, id: p.id }, { onSuccess: () => setPicking(false) })}
          />
          {add.isPending && <p className="text-sm text-muted">Adding…</p>}
          {add.error && <ErrorBox error={add.error} />}
        </div>
      </Modal>
    </Section>
  );
}

/** "N runs to redo · Copy commands": the runs this issue touched that were made before the fix
 * (all of them while it is open), one `cairn run --redo-of` line each (GET /runs/rerun-plan,
 * the same as `cairn rerun --affected-by issue:N` and the MCP tool get_rerun). */
function RunsToRedo({ slug, issue }: { slug: string; issue: Issue }) {
  const plan = useRerunPlan(slug, `issue:${issue.number}`);
  const [copied, setCopied] = useState("");
  const data = plan.data;
  if (!data || data.total === 0) return null;
  const copy = async (text: string, what: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(what);
    } catch {
      setCopied("");
    }
  };
  return (
    <p className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-muted">
      <RotateCcw size={14} aria-hidden />
      <span>
        <span className="font-medium text-fg">{data.total}</span> {data.total === 1 ? "run" : "runs"} to redo
        {issue.status === "fixed" ? " (made before the fix)" : ""}
        {data.runnable < data.total && ` · ${data.total - data.runnable} without a recorded command`}
      </span>
      {data.runnable > 0 && (
        <>
          <span aria-hidden>·</span>
          <button type="button" className="text-accent hover:underline" onClick={() => copy(data.commands_txt, "commands")}>
            {copied === "commands" ? "Copied" : "Copy commands"}
          </button>
          <span aria-hidden>·</span>
          <button type="button" className="text-accent hover:underline" onClick={() => copy(data.sbatch_snippet + "\n", "sbatch")} title="A Slurm array job that runs one line of commands.txt per task">
            {copied === "sbatch" ? "Copied" : "Copy Slurm array"}
          </button>
        </>
      )}
    </p>
  );
}

/**
 * Mark the issue fixed and say which steps or runs fixed it (adds "fixes" links). With
 * `addOnly`, the issue is already fixed and this only links more fixes.
 */
function MarkFixedModal({ slug, issue, open, onClose, addOnly }: { slug: string; issue: Issue; open: boolean; onClose: () => void; addOnly: boolean }) {
  const update = useUpdateIssue(slug, issue.number);
  const [picked, setPicked] = useState<PickedEntity[]>([]);
  const [note, setNote] = useState("");
  // Stable: Modal re-focuses its first field when onClose changes, which would steal focus while typing.
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const reset = update.reset;
  const close = useCallback(() => {
    setPicked([]);
    setNote("");
    reset();
    onCloseRef.current();
  }, [reset]);
  const submit = () => {
    const fixed_by: RefInput[] = picked.map((p) => ({ type: p.type, id: p.id, note: note.trim() }));
    update.mutate(addOnly ? { fixed_by } : { status: "fixed", fixed_by }, { onSuccess: close });
  };
  const already = issue.fixed_by.map((f) => `${f.type}:${f.id}`);
  return (
    <Modal
      open={open}
      onClose={close}
      title={addOnly ? `Add a fix to issue #${issue.number}` : `Mark issue #${issue.number} fixed`}
      size="lg"
      footer={
        <>
          <Button variant="ghost" onClick={close}>
            Cancel
          </Button>
          <Button variant="primary" icon={<CircleCheck size={14} />} loading={update.isPending} disabled={addOnly && picked.length === 0} onClick={submit}>
            {addOnly ? "Add fix" : picked.length === 0 && issue.fixed_by.length === 0 ? "Mark fixed without a fix" : "Mark fixed"}
          </Button>
        </>
      }
    >
      <div className="space-y-3 text-sm">
        <p className="text-muted">
          Which step or run fixed it? Cairn links them to the issue. Runs, steps and results made before the fix then show a warning that they may need a re-run.
        </p>
        {issue.fixed_by.length > 0 && (
          <div>
            <p className="mb-1 text-meta font-medium text-muted">Already linked as the fix</p>
            <ul className="divide-y divide-line rounded-md border border-line">
              {issue.fixed_by.map((f) => (
                <li key={`${f.type}:${f.id}`} className="flex items-center gap-2 px-3 py-2">
                  <Wrench size={14} className="shrink-0 text-ok" aria-hidden />
                  <span className="shrink-0 rounded bg-subtle px-1.5 text-meta uppercase text-muted">{typeLabel(f.type)}</span>
                  <span className="min-w-0 flex-1 truncate">{f.title}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
        <EntityPicker
          projectSlug={slug}
          types={["step", "run"]}
          manualTypes={["step", "run"]}
          placeholder={issue.fixed_by.length > 0 ? "Add another step or run (optional)…" : "Search steps and runs…"}
          exclude={[...already, ...picked.map((p) => `${p.type}:${p.id}`)]}
          onPick={(p) => setPicked((prev) => [...prev, p])}
        />
        {picked.length > 0 && (
          <ul className="divide-y divide-line rounded-md border border-line">
            {picked.map((p) => (
              <li key={`${p.type}:${p.id}`} className="flex items-center gap-2 px-3 py-2">
                <Wrench size={14} className="shrink-0 text-ok" aria-hidden />
                <span className="shrink-0 rounded bg-subtle px-1.5 text-meta uppercase text-muted">{typeLabel(p.type)}</span>
                <span className="min-w-0 flex-1 truncate">{p.title}</span>
                <button
                  type="button"
                  aria-label={`Remove ${p.title}`}
                  onClick={() => setPicked((prev) => prev.filter((x) => !(x.type === p.type && x.id === p.id)))}
                  className="shrink-0 rounded p-1 text-muted hover:bg-subtle hover:text-danger"
                >
                  <X size={14} />
                </button>
              </li>
            ))}
          </ul>
        )}
        <Textarea label="How was it fixed? (optional)" rows={2} value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. re-downloaded the files with the right time zone" />
        {update.error && <ErrorBox error={update.error} />}
      </div>
    </Modal>
  );
}

function PathChain({ path, titles }: { path: ImpactItem["path"]; titles: Map<string, string> }) {
  return (
    <span className="flex flex-wrap items-center gap-1 text-xs text-muted">
      {path.map((p, i) => (
        <span key={`${p.type}:${p.id}:${i}`} className="inline-flex items-center gap-1">
          {i > 0 && <ArrowRight size={11} aria-hidden />}
          <span className="max-w-40 truncate rounded bg-subtle px-1.5 py-0.5" title={titles.get(`${p.type}:${p.id}`)}>
            <span className="uppercase">{typeLabel(p.type)}</span> {titles.get(`${p.type}:${p.id}`) ?? ""}
          </span>
        </span>
      ))}
    </span>
  );
}

/** Everything downstream of the issue, grouped by distance (core links.impact). */
function ImpactList({ slug, issue }: { slug: string; issue: Issue }) {
  const { data, isLoading, error } = useImpact(slug, "issue", issue.id);
  const items = data?.items ?? [];
  const titles = useMemo(() => {
    const m = new Map<string, string>([[`issue:${issue.id}`, `#${issue.number}`]]);
    for (const i of items) m.set(`${i.type}:${i.id}`, i.title);
    return m;
  }, [items, issue.id, issue.number]);
  const byDepth = useMemo(() => {
    const g = new Map<number, ImpactItem[]>();
    for (const i of items) g.set(i.depth, [...(g.get(i.depth) ?? []), i]);
    return [...g.entries()].sort((a, b) => a[0] - b[0]);
  }, [items]);
  const counts = useMemo(() => {
    const c = new Map<string, number>();
    for (const i of items) c.set(i.type, (c.get(i.type) ?? 0) + 1);
    return [...c.entries()];
  }, [items]);

  if (error) return <ErrorBox error={error} />;
  if (isLoading) return <PageSpinner />;
  if (items.length === 0)
    return (
      <EmptyState icon={<Network />} title="No known impact yet">
        Add what this issue affects. Cairn then follows the links: what was made from it (datasets, steps, runs), the results that use those as evidence, and the docs and decisions that mention them.
      </EmptyState>
    );
  return (
    <div className="space-y-4">
      <div className="rounded-lg border border-warn/40 bg-warn-soft p-3 text-sm">
        <p className="font-medium text-warn">
          This issue may affect {items.length} item{items.length === 1 ? "" : "s"}
        </p>
        <p className="mt-1 flex flex-wrap gap-1.5">
          {counts.map(([t, n]) => (
            <Badge key={t}>
              {n} {typeLabel(t)}
              {n === 1 ? "" : "s"}
            </Badge>
          ))}
        </p>
      </div>
      {byDepth.map(([depth, group]) => (
        <section key={depth}>
          <h3 className="mb-2 text-sm font-semibold text-muted">{depth === 1 ? "Directly affected" : `${depth} steps away`}</h3>
          <ul className="space-y-2">
            {group.map((i) => (
              <li key={`${i.type}:${i.id}`} className="rounded-lg border border-line bg-surface p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="shrink-0 rounded bg-subtle px-1.5 text-meta uppercase text-muted">{typeLabel(i.type)}</span>
                  <Link to={i.url} className="min-w-0 flex-1 truncate font-medium hover:text-accent hover:underline">
                    {i.title}
                  </Link>
                  <span className="text-xs text-muted">{VIA_LABEL[i.via] ?? i.via}</span>
                </div>
                {i.path.length > 2 && (
                  <div className="mt-2">
                    <PathChain path={i.path} titles={titles} />
                  </div>
                )}
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

export default function IssuePage() {
  const slug = useProjectSlug();
  const { number } = useParams();
  const navigate = useNavigate();
  const canWrite = useCanWrite(slug);
  const { data: project } = useProject(slug);
  const { data: issue, isLoading, error } = useIssue(slug, number);
  const update = useUpdateIssue(slug, number ?? "");
  const del = useDeleteIssue(slug);
  const impact = useImpact(slug, "issue", issue?.id);
  const [editing, setEditing] = useState(false);
  const [fixing, setFixing] = useState<"" | "fix" | "add">("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const { data: members } = useMembers(slug);

  if (isLoading) return <PageSpinner />;
  if (error || !issue)
    return (
      <div className="space-y-4">
        <ErrorBox error={error ?? "Issue not found"} title={error instanceof ApiError && error.status === 404 ? `Issue #${number} does not exist` : undefined} />
        <ButtonLink to={`/p/${slug}/datasets`}>Back to data</ButtonLink>
      </div>
    );

  const isOwner = project?.my_role === "owner" && canWrite;
  const assigneeOpts = (members ?? []).map((m) => ({ value: m.user.id, label: m.user.name }));
  // keep a former member visible as the current assignee
  if (issue.assignee && !assigneeOpts.some((o) => o.value === issue.assignee!.id)) assigneeOpts.push({ value: issue.assignee.id, label: issue.assignee.name });
  const closed = !["open", "confirmed"].includes(issue.status);
  // Edit is the header button; the status changes go into "…" (main one first)
  const steps = transitions(issue.status);
  const main = steps.find((t) => t.variant === "primary") ?? steps[0];
  const moreItems = [
    ...[main, ...steps.filter((t) => t !== main)].map((t) => ({ label: t.label, icon: t.icon, onClick: () => (t.to === "fixed" ? setFixing("fix") : update.mutate({ status: t.to })) })),
    ...(!closed ? [{ label: "Close: we won't fix it", icon: <CircleDot size={14} />, onClick: () => update.mutate({ status: "wontfix" }) }] : []),
    ...(!closed ? [{ label: "Close: not a problem or a duplicate", icon: <CircleDot size={14} />, onClick: () => update.mutate({ status: "closed" }) }] : []),
    ...(isOwner
      ? [
          {
            label: "Delete issue",
            icon: <Trash size={14} />,
            danger: true,
            onClick: () => setConfirmDelete(true),
          },
        ]
      : []),
  ];

  return (
    <EntityPageShell
      projectSlug={slug}
      targetType="issue"
      targetId={issue.id}
      title={
        <span className={clsx(closed && "text-muted")}>
          <span className="font-mono font-normal text-muted">#{issue.number}</span> {issue.title}
        </span>
      }
      // issues live under Data (the sidebar row)
      breadcrumbs={[{ label: "Data", to: `/p/${slug}/datasets` }, { label: `Issue #${issue.number}` }]}
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-1">
          Reported by <ActorBadge actor={issue.created_by} size="sm" /> <TimeAgo date={issue.created_at} />
        </span>
      }
      actions={
        <>
          {/* Connections on "What depends on this": everything downstream of the issue */}
          <ConnectionsButton
            projectSlug={slug}
            type="issue"
            id={issue.id}
            mode="down"
            label="What does this break?"
            icon={<Network size={15} aria-hidden />}
            className={buttonClass("ghost", "md")}
          />
          {canWrite && (
            <Button icon={<Pencil size={15} />} onClick={() => setEditing(true)}>
              Edit
            </Button>
          )}
        </>
      }
      moreItems={canWrite ? moreItems : undefined}
      properties={{
        canEdit: canWrite,
        saving: update.isPending,
        rows: [
          {
            label: "Status",
            value: <StatusBadge status={issue.status} />,
            edit: {
              type: "select",
              value: issue.status,
              options: ISSUE_STATUSES.map((st) => ({ value: st, label: ISSUE_STATUS_LABELS[st] })),
              onChange: (v) => (v === "fixed" ? setFixing("fix") : update.mutate({ status: v as IssueStatus })),
            },
          },
          { label: "Severity", inline: true, value: <SeverityBadge severity={issue.severity} />, edit: { type: "select", value: issue.severity, options: SEVERITIES.map((sv) => ({ value: sv, label: sv })), onChange: (v) => update.mutate({ severity: v as Severity }) } },
          { label: "Kind", inline: true, value: <Badge>{ISSUE_KIND_LABELS[issue.kind]}</Badge>, edit: { type: "select", value: issue.kind, options: issueKindOptions(issue.kind), onChange: (v) => update.mutate({ kind: v as IssueKind }) } },
          {
            label: "Assignee",
            inline: true,
            value: issue.assignee ? issue.assignee.name : <span className="text-muted">Nobody</span>,
            edit: { type: "select", value: issue.assignee_user_id ?? "", options: assigneeOpts, placeholder: "Nobody", onChange: (v) => update.mutate({ assignee_user_id: v || null }) },
          },
          { label: "Updated", value: <TimeAgo date={issue.updated_at} /> },
        ],
      }}
    >
      {(update.error || del.error) && <ErrorBox error={update.error ?? del.error} />}
      <div className="space-y-8">
        {/* the description and the workaround in one document view (one margin) */}
        <DocumentView
          projectSlug={slug}
          markdown=""
          target={{ type: "issue", id: issue.id }}
          variant="plain"
          editable={canWrite}
          showEdit={false}
          sections={[
            { markdown: issue.body, onEdit: (body: string) => update.mutateAsync({ body }), empty: <p className="text-sm text-muted italic">No description.</p> },
            ...(issue.workaround
              ? [
                  {
                    field: "workaround",
                    title: (
                      <h2 className="mb-2 flex items-center gap-1.5 text-sm font-semibold text-ok">
                        <LifeBuoy size={15} aria-hidden /> Workaround
                      </h2>
                    ),
                    markdown: issue.workaround,
                    onEdit: (workaround: string) => update.mutateAsync({ workaround }),
                    className: "border-l-2 border-ok pl-4",
                  },
                ]
              : []),
          ]}
        />
        {!issue.workaround && !closed && canWrite && (
          <button type="button" onClick={() => setEditing(true)} className="text-sm text-accent hover:underline">
            + Add a workaround
          </button>
        )}
        <AffectsSection slug={slug} issue={issue} canWrite={canWrite} impactTotal={impact.data?.total ?? 0} />
        {(issue.fixed_by.length > 0 || issue.status === "fixed") && (
          <Section
            title="Fixed by"
            action={
              canWrite && (
                <Button size="sm" variant="ghost" icon={<Plus size={14} />} onClick={() => setFixing("add")}>
                  Add
                </Button>
              )
            }
          >
            {issue.fixed_by.length === 0 && <p className="text-sm text-muted">No fix linked yet. Add the step or run that fixed it, so older work made with the bug shows a warning.</p>}
            <ul className="space-y-1">
              {issue.fixed_by.map((f) => (
                <li key={`${f.type}:${f.id}`} className="flex items-center gap-2 text-sm">
                  <Wrench size={14} className="shrink-0 text-ok" aria-hidden />
                  <span className="shrink-0 text-meta text-muted">{typeLabel(f.type)}</span>
                  <Link to={f.url} className="min-w-0 truncate text-accent hover:underline">
                    {f.title}
                  </Link>
                </li>
              ))}
            </ul>
          </Section>
        )}
      </div>
      <MarkFixedModal slug={slug} issue={issue} open={fixing !== ""} onClose={() => setFixing("")} addOnly={fixing === "add"} />
      <IssueFormModal open={editing} onClose={() => setEditing(false)} projectSlug={slug} issue={issue} goToCreated={false} />
      <ConfirmDialog
        open={confirmDelete}
        title={`Delete issue #${issue.number}?`}
        loading={del.isPending}
        error={del.error}
        onConfirm={() => del.mutate(issue.number, { onSuccess: () => navigate(`/p/${slug}/datasets`) })}
        onClose={() => setConfirmDelete(false)}
      >
        Closing it is usually better. The log keeps a record.
      </ConfirmDialog>
    </EntityPageShell>
  );
}
