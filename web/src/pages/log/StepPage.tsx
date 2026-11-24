import { Bug, CheckCircle2, Footprints, GitCommit, Pencil, Square, Trash, XCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { STAGES, useCanWrite, useProjectSlug, type EntityInfo, type Stage } from "@/api/core";
import { STEP_STATUSES, useDeleteStep, useFinishStep, useStep, useUpdateStep, type Step, type StepStatus } from "@/api/log";
import {
  ActorBadge,
  Badge,
  Button,
  DocumentView,
  EntityPageShell,
  FixedIssueBadge,
  FixedIssuesAlert,
  IssueBadge,
  IssuesAlert,
  ErrorBox,
  Input,
  Markdown,
  Modal,
  PageSpinner,
  Select,
  StageBadge,
  StatusBadge,
  Textarea,
  TimeAgo,
  formatDate,
  type MenuItem,
  typeLabel,
 } from "@/components";
import { useLite } from "@/layout/lite";
import { openLogStep } from "@/layout/logStep";
import { FormFooter, isSubmitShortcut, MoreDetails } from "@/pages/data/MoreDetails";
import { openReportIssue } from "@/layout/reportIssue";
import { CodeLine, JsonView, RefPicker, Section, formatDuration, pickedFromInfo, shortCommit, toRefs, type PickedRef } from "./shared";

function RefList({ items, empty }: { items: EntityInfo[]; empty: string }) {
  if (items.length === 0) return <p className="text-sm text-muted">{empty}</p>;
  return (
    <ul className="space-y-1">
      {items.map((i) => (
        <li key={`${i.type}:${i.id}`} className="flex min-w-0 items-center gap-2 text-sm">
          <span className="w-16 shrink-0 text-xs text-muted">{typeLabel(i.type)}</span>
          <Link to={i.url} className="truncate font-medium text-accent hover:underline">
            {i.title}
          </Link>
        </li>
      ))}
    </ul>
  );
}

/** Turn a git remote into a web link for a commit, when it is a known host. */
function commitUrl(repo: string, commit: string): string | null {
  if (!repo || !commit) return null;
  let base = repo.trim().replace(/\.git$/, "");
  const ssh = /^git@([^:]+):(.+)$/.exec(base);
  if (ssh) base = `https://${ssh[1]}/${ssh[2]}`;
  if (!/^https:\/\//.test(base)) return null;
  if (/github\.com|gitlab|codeberg\.org|bitbucket\.org/.test(base)) return `${base}/commit/${commit}`;
  return null;
}

function EditStepModal({ slug, step, open, onClose }: { slug: string; step: Step; open: boolean; onClose: () => void }) {
  const save = useUpdateStep(slug, step.id);
  const [title, setTitle] = useState(step.title);
  const [stage, setStage] = useState<Stage>(step.stage);
  const [status, setStatus] = useState<StepStatus>(step.status);
  const [why, setWhy] = useState(step.why);
  const [how, setHow] = useState(step.how);
  const [command, setCommand] = useState(step.command);
  const [gitRepo, setGitRepo] = useState(step.git_repo);
  const [gitCommit, setGitCommit] = useState(step.git_commit);
  const [outcome, setOutcome] = useState(step.outcome ?? "");
  const [doneOn, setDoneOn] = useState(step.done_on ?? "");
  const [inputs, setInputs] = useState<PickedRef[]>(pickedFromInfo(step.inputs));
  const [outputs, setOutputs] = useState<PickedRef[]>(pickedFromInfo(step.outputs));
  useEffect(() => {
    if (!open) return;
    setTitle(step.title);
    setStage(step.stage);
    setStatus(step.status);
    setWhy(step.why);
    setHow(step.how);
    setCommand(step.command);
    setGitRepo(step.git_repo);
    setGitCommit(step.git_commit);
    setOutcome(step.outcome ?? "");
    setDoneOn(step.done_on ?? "");
    setInputs(pickedFromInfo(step.inputs));
    setOutputs(pickedFromInfo(step.outputs));
    save.reset();
  }, [open]); // reset when opened
  const submit = () =>
    title.trim() &&
    save.mutate(
      { title: title.trim(), stage, status, why, how, outcome, done_on: doneOn || null, command, git_repo: gitRepo, git_commit: gitCommit, inputs: toRefs(inputs), outputs: toRefs(outputs) },
      { onSuccess: onClose },
    );
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Edit step"
      size="lg"
      footer={<FormFooter onCancel={onClose} onSubmit={submit} submitLabel="Save" loading={save.isPending} disabled={!title.trim()} />}
    >
      <div className="space-y-4" onKeyDown={(e) => isSubmitShortcut(e) && (e.preventDefault(), submit())}>
        <Input label="What" value={title} onChange={(e) => setTitle(e.target.value)} />
        <div className="grid gap-3 sm:grid-cols-2">
          <Select label="Stage" value={stage} onChange={(e) => setStage(e.target.value as Stage)} options={[...STAGES]} />
          <Select label="Status" value={status} onChange={(e) => setStatus(e.target.value as StepStatus)} options={[...STEP_STATUSES]} />
        </div>
        <Textarea label="Why" value={why} onChange={(e) => setWhy(e.target.value)} rows={3} />
        <Textarea label="Outcome" hint="What came out of it: a number, a file, “it did not work because…”." value={outcome} onChange={(e) => setOutcome(e.target.value)} rows={3} />
        <RefPicker projectSlug={slug} label="Inputs" value={inputs} onChange={setInputs} />
        <RefPicker projectSlug={slug} label="Outputs" value={outputs} onChange={setOutputs} />
        <MoreDetails count={[!!how.trim(), !!command.trim(), !!gitRepo.trim(), !!gitCommit.trim(), !!doneOn].filter(Boolean).length}>
          <Textarea label="How" value={how} onChange={(e) => setHow(e.target.value)} rows={4} />
          <Input label="Command" value={command} onChange={(e) => setCommand(e.target.value)} className="font-mono" />
          <div className="grid gap-3 sm:grid-cols-2">
            <Input label="Git repository" value={gitRepo} onChange={(e) => setGitRepo(e.target.value)} />
            <Input label="Git commit" value={gitCommit} onChange={(e) => setGitCommit(e.target.value)} className="font-mono" />
          </div>
          <Input label="Done on" type="date" value={doneOn} onChange={(e) => setDoneOn(e.target.value)} hint="The day the work was done, when it is not the day it was logged." wrapperClassName="sm:max-w-xs" />
        </MoreDetails>
        <ErrorBox error={save.error} />
      </div>
    </Modal>
  );
}

function FinishModal({ slug, step, open, onClose }: { slug: string; step: Step; open: boolean; onClose: () => void }) {
  const finish = useFinishStep(slug, step.id);
  const [status, setStatus] = useState<"done" | "failed" | "abandoned">("done");
  const [exitCode, setExitCode] = useState("");
  const [how, setHow] = useState(step.how);
  const [outputs, setOutputs] = useState<PickedRef[]>([]);
  const [outcome, setOutcome] = useState(step.outcome ?? "");
  const submit = () => {
    // `outcome` is new in the final round (StepFinishIn.outcome)
    const body = { status, exit_code: exitCode.trim() === "" ? null : Number(exitCode), how, outputs: toRefs(outputs), outcome };
    finish.mutate(body, { onSuccess: onClose });
  };
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Finish step"
      footer={<FormFooter onCancel={onClose} onSubmit={submit} submitLabel="Finish" loading={finish.isPending} />}
    >
      <div className="space-y-4" onKeyDown={(e) => isSubmitShortcut(e) && (e.preventDefault(), submit())}>
        <div className="grid gap-3 sm:grid-cols-2">
          <Select label="Result" value={status} onChange={(e) => setStatus(e.target.value as typeof status)} options={["done", "failed", "abandoned"]} />
          <Input label="Exit code" type="number" value={exitCode} onChange={(e) => setExitCode(e.target.value)} placeholder="0" />
        </div>
        <Textarea label="Outcome" hint="What came out of it, in a sentence or two." value={outcome} onChange={(e) => setOutcome(e.target.value)} rows={3} />
        <Textarea label="How (update)" value={how} onChange={(e) => setHow(e.target.value)} rows={3} />
        <RefPicker projectSlug={slug} label="Outputs made" value={outputs} onChange={setOutputs} />
        <ErrorBox error={finish.error} />
      </div>
    </Modal>
  );
}

export default function StepPage() {
  const slug = useProjectSlug();
  const { stepId = "" } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const justLogged = Boolean((location.state as { justLogged?: boolean } | null)?.justLogged);
  const canWrite = useCanWrite(slug);
  const { data: step, isLoading, error } = useStep(slug, stepId);
  const del = useDeleteStep(slug);
  const update = useUpdateStep(slug, step?.id ?? stepId);
  const [editing, setEditing] = useState(false);
  const [finishing, setFinishing] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [lite] = useLite();

  if (isLoading) return <PageSpinner />;
  if (error || !step) return <ErrorBox error={error ?? "Step not found"} />;

  const link = commitUrl(step.git_repo, step.git_commit);
  const menu: MenuItem[] = [
    { label: "Edit", icon: <Pencil size={14} />, onClick: () => setEditing(true) },
    { label: "Report an issue", icon: <Bug size={14} />, onClick: () => openReportIssue({ affects: [{ type: "step", id: step.id, title: step.title }] }) },
    { divider: true },
    { label: "Delete step", icon: <Trash size={14} />, danger: true, onClick: () => setConfirmDelete(true) },
  ];

  return (
    <EntityPageShell
      projectSlug={slug}
      targetType="step"
      targetId={step.id}
      breadcrumbs={[
        // Lite hides the Steps page: the breadcrumb starts at Experiments (the sidebar row)
        lite ? { label: "Experiments", to: `/p/${slug}/experiments` } : { label: "Steps", to: `/p/${slug}/steps` },
        ...(step.run ? [{ label: step.run.title, to: step.run.url }] : []),
      ]}
      title={step.title}
      badges={
        <>
          <StageBadge stage={step.stage} />
          <StatusBadge status={step.status} />
          {step.source !== "web" && <Badge>via {step.source}</Badge>}
          {step.exit_code !== null && step.exit_code !== 0 && <Badge tone="danger">exit {step.exit_code}</Badge>}
          <IssueBadge hits={step.open_issues} />
          <FixedIssueBadge hits={step.fixed_issues} />
        </>
      }
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-1.5">
          <ActorBadge actor={step.created_by} size="sm" />
          <span>·</span>
          <TimeAgo date={step.started_at ?? step.created_at} />
          {step.duration_s !== null && <span>· took {formatDuration(step.duration_s)}</span>}
        </span>
      }
      actions={
        canWrite && (
          <>
            {step.status === "running" && (
              <Button variant="primary" icon={<Square size={13} />} onClick={() => setFinishing(true)}>
                Finish
              </Button>
            )}
            <Button
              icon={<Footprints size={14} />}
              title="Log a step that follows this one. Its outputs become the inputs."
              onClick={() =>
                openLogStep({
                  stage: step.stage,
                  run_id: step.run_id ?? undefined,
                  inputs: step.outputs.map((o) => ({ type: o.type, id: o.id, title: o.title })),
                })
              }
            >
              Log next step
            </Button>
          </>
        )
      }
      moreItems={canWrite ? (lite ? menu.slice(1) : menu) : undefined}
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
              ...(step.status === "running" ? [{ label: "Finish this step", icon: <Square size={14} />, onClick: () => setFinishing(true) }] : []),
              {
                label: "Log the next step",
                icon: <Footprints size={14} />,
                onClick: () => openLogStep({ stage: step.stage, run_id: step.run_id ?? undefined, inputs: step.outputs.map((o) => ({ type: o.type, id: o.id, title: o.title })) }),
              },
            ]
          : undefined
      }
      properties={{
            title: "Step properties",
            canEdit: canWrite,
            saving: update.isPending,
            rows: [
              { label: "Stage", inline: true, hidden: lite, value: <StageBadge stage={step.stage} />, edit: { type: "select", value: step.stage, options: STAGES.map((st) => ({ value: st, label: st })), onChange: (v) => update.mutate({ stage: v as Stage }) } },
              { label: "Status", value: <StatusBadge status={step.status} />, edit: { type: "select", value: step.status, options: STEP_STATUSES.map((st) => ({ value: st, label: st })), onChange: (v) => update.mutate({ status: v as StepStatus }) } },
              {
                label: "Done on",
                inline: true,
                hidden: !step.done_on && !canWrite,
                value: step.done_on ? formatDate(step.done_on + "T00:00:00") : undefined,
                edit: { type: "date", value: step.done_on ?? "", onChange: (v) => update.mutate({ done_on: v || null }) },
              },
              { label: "Started", value: step.started_at ? formatDate(step.started_at, "d MMM yyyy HH:mm") : undefined },
              { label: "Ended", value: step.ended_at ? formatDate(step.ended_at, "d MMM yyyy HH:mm") : undefined },
              {
                label: "Exit code",
                hidden: step.exit_code === null,
                value: (
                  <span className="inline-flex items-center gap-1 font-mono">
                    {step.exit_code === 0 ? <CheckCircle2 size={13} className="text-ok" aria-hidden /> : <XCircle size={13} className="text-danger" aria-hidden />}
                    {step.exit_code}
                  </span>
                ),
              },
              {
                label: "Run",
                inline: true,
                hidden: !step.run,
                value: step.run && (
                  <Link to={step.run.url} className="text-accent hover:underline">
                    {step.run.title}
                  </Link>
                ),
              },
              { label: "Logged from", value: step.source },
            ],
      }}
      side={update.error && !lite ? <ErrorBox error={update.error} /> : undefined}
    >
      {lite && update.error && <ErrorBox error={update.error} />}
      <IssuesAlert
        hits={step.open_issues}
        noun="step"
        lead={justLogged ? "Step saved. Please check these issues: your inputs may have a known problem." : undefined}
      />
      <FixedIssuesAlert hits={step.fixed_issues} noun="step" />
      {lite ? (
        // Lite: Why and How in one document view (one margin for the notes)
        <DocumentView
          projectSlug={slug}
          markdown=""
          target={{ type: "step", id: step.id }}
          variant="plain"
          editable={canWrite}
          showEdit={false}
          lite
          sections={[
            {
              title: <h2 className="mb-2 text-sm font-semibold text-muted">Why</h2>,
              markdown: step.why,
              onEdit: (why: string) => update.mutateAsync({ why }),
              empty: <p className="text-sm text-muted">No reason written. The why helps the next person most.</p>,
            },
            ...(step.how ? [{ field: "how", title: <h2 className="mb-2 text-sm font-semibold text-muted">How</h2>, markdown: step.how, onEdit: (how: string) => update.mutateAsync({ how }) }] : []),
          ]}
        />
      ) : (
      <Section title="Why">
        {step.why ? (
          <DocumentView
            projectSlug={slug}
            markdown={step.why}
            target={{ type: "step", id: step.id }}
            variant="plain"
            editable={canWrite}
            onEdit={(why) => update.mutateAsync({ why })}
            showEdit={false}
          />
        ) : (
          <p className="text-sm text-muted">No reason written. The why helps the next person most.</p>
        )}
      </Section>
      )}
      {!lite && step.how && (
        <Section title="How">
          <DocumentView
            projectSlug={slug}
            markdown={step.how}
            target={{ type: "step", id: step.id }}
            field="how"
            variant="plain"
            editable={canWrite}
            onEdit={(how) => update.mutateAsync({ how })}
            showEdit={false}
            historyHref={null}
          />
        </Section>
      )}
      {step.outcome && (
        <Section title="Outcome">
          <Markdown projectSlug={slug}>{step.outcome}</Markdown>
        </Section>
      )}
      <div className="grid grid-cols-1 gap-6 sm:grid-cols-2">
        <Section title="Inputs (used)">
          <RefList items={step.inputs} empty="No inputs linked." />
        </Section>
        <Section title="Outputs (made)">
          <RefList items={step.outputs} empty="No outputs linked." />
        </Section>
      </div>
      {step.command && (
        <Section title="Command">
          <CodeLine>{step.command}</CodeLine>
          {step.cwd && <p className="mt-1 font-mono text-xs break-all text-muted">in {step.cwd}</p>}
        </Section>
      )}
      {(step.git_repo || step.git_commit) && (
        <Section title="Code version">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <GitCommit size={15} className="text-muted" />
            {step.git_repo && <span className="font-mono text-xs break-all text-fg">{step.git_repo}</span>}
            {step.git_commit &&
              (link ? (
                <a href={link} target="_blank" rel="noreferrer noopener" className="font-mono text-xs text-accent hover:underline">
                  {shortCommit(step.git_commit)}
                </a>
              ) : (
                <code className="text-xs">{shortCommit(step.git_commit)}</code>
              ))}
          </div>
        </Section>
      )}
      {Object.keys(step.env ?? {}).length > 0 && (
        <Section title="Environment">
          <JsonView value={step.env} />
        </Section>
      )}

      {canWrite && <EditStepModal slug={slug} step={step} open={editing} onClose={() => setEditing(false)} />}
      {canWrite && step.status === "running" && <FinishModal slug={slug} step={step} open={finishing} onClose={() => setFinishing(false)} />}
      <Modal
        open={confirmDelete}
        onClose={() => setConfirmDelete(false)}
        title="Delete this step?"
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirmDelete(false)}>
              Cancel
            </Button>
            <Button variant="danger" loading={del.isPending} onClick={() => del.mutate(step.id, { onSuccess: () => navigate(`/p/${slug}/steps`) })}>
              Delete
            </Button>
          </>
        }
      >
        <p className="text-sm text-muted">Its input and output links are removed too. The project log keeps a record that it existed.</p>
        <ErrorBox error={del.error} />
      </Modal>
    </EntityPageShell>
  );
}
