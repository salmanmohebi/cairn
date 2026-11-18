import { Bug, CheckCircle2, Footprints, GitCommit, MoreHorizontal, Pencil, Square, Trash, XCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { ENTITY_LABELS, STAGES, useCanWrite, useProjectSlug, type EntityInfo, type Stage } from "@/api/core";
import { STEP_STATUSES, useDeleteStep, useFinishStep, useStep, useUpdateStep, type Step, type StepStatus } from "@/api/log";
import {
  ActorBadge,
  Badge,
  Button,
  EntityPageShell,
  FixedIssueBadge,
  FixedIssuesAlert,
  IssueBadge,
  IssuesAlert,
  ErrorBox,
  Input,
  Markdown,
  Menu,
  Modal,
  PageSpinner,
  Select,
  SideProp,
  StageBadge,
  StatusBadge,
  Textarea,
  TimeAgo,
  buttonClass,
  formatDate,
  type MenuItem,
} from "@/components";
import { openLogStep } from "@/layout/logStep";
import { openReportIssue } from "@/layout/reportIssue";
import { CodeLine, JsonView, RefPicker, Section, formatDuration, pickedFromInfo, shortCommit, toRefs, type PickedRef } from "./shared";

function RefList({ items, empty }: { items: EntityInfo[]; empty: string }) {
  if (items.length === 0) return <p className="text-sm text-muted">{empty}</p>;
  return (
    <ul className="space-y-1">
      {items.map((i) => (
        <li key={`${i.type}:${i.id}`} className="flex min-w-0 items-center gap-2 text-sm">
          <span className="w-16 shrink-0 text-xs text-muted">{ENTITY_LABELS[i.type] ?? i.type}</span>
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
    setInputs(pickedFromInfo(step.inputs));
    setOutputs(pickedFromInfo(step.outputs));
    save.reset();
  }, [open]); // reset when opened
  const submit = () =>
    title.trim() &&
    save.mutate(
      { title: title.trim(), stage, status, why, how, command, git_repo: gitRepo, git_commit: gitCommit, inputs: toRefs(inputs), outputs: toRefs(outputs) },
      { onSuccess: onClose },
    );
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Edit step"
      size="lg"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={save.isPending} disabled={!title.trim()} onClick={submit}>
            Save
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Input label="What" value={title} onChange={(e) => setTitle(e.target.value)} />
        <div className="grid gap-3 sm:grid-cols-2">
          <Select label="Stage" value={stage} onChange={(e) => setStage(e.target.value as Stage)} options={[...STAGES]} />
          <Select label="Status" value={status} onChange={(e) => setStatus(e.target.value as StepStatus)} options={[...STEP_STATUSES]} />
        </div>
        <Textarea label="Why" value={why} onChange={(e) => setWhy(e.target.value)} rows={3} />
        <Textarea label="How" value={how} onChange={(e) => setHow(e.target.value)} rows={4} />
        <RefPicker projectSlug={slug} label="Inputs" value={inputs} onChange={setInputs} />
        <RefPicker projectSlug={slug} label="Outputs" value={outputs} onChange={setOutputs} />
        <Input label="Command" value={command} onChange={(e) => setCommand(e.target.value)} className="font-mono" />
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="Git repository" value={gitRepo} onChange={(e) => setGitRepo(e.target.value)} />
          <Input label="Git commit" value={gitCommit} onChange={(e) => setGitCommit(e.target.value)} className="font-mono" />
        </div>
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
  const submit = () =>
    finish.mutate(
      { status, exit_code: exitCode.trim() === "" ? null : Number(exitCode), how, outputs: toRefs(outputs) },
      { onSuccess: onClose },
    );
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Finish step"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={finish.isPending} onClick={submit}>
            Finish
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2">
          <Select label="Result" value={status} onChange={(e) => setStatus(e.target.value as typeof status)} options={["done", "failed", "abandoned"]} />
          <Input label="Exit code" type="number" value={exitCode} onChange={(e) => setExitCode(e.target.value)} placeholder="0" />
        </div>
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
  const [editing, setEditing] = useState(false);
  const [finishing, setFinishing] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  if (isLoading) return <PageSpinner />;
  if (error || !step) return <ErrorBox error={error ?? "Step not found"} />;

  const link = commitUrl(step.git_repo, step.git_commit);
  const menu: MenuItem[] = [
    { label: "Edit", icon: <Pencil size={14} />, onClick: () => setEditing(true) },
    { label: "Delete step", icon: <Trash size={14} />, danger: true, onClick: () => setConfirmDelete(true) },
  ];

  return (
    <EntityPageShell
      projectSlug={slug}
      targetType="step"
      targetId={step.id}
      breadcrumbs={[
        { label: "Steps", to: `/p/${slug}/steps` },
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
            <Button
              icon={<Bug size={14} />}
              title="Something is wrong with this step or what it made? Report it, so others see what it affects."
              onClick={() => openReportIssue({ affects: [{ type: "step", id: step.id, title: step.title }] })}
            >
              Report an issue
            </Button>
            <Menu trigger={<span className={buttonClass("secondary", "md", "px-2.5")}><MoreHorizontal size={16} /></span>} label="More actions" items={menu} />
          </>
        )
      }
      side={
        <section className="space-y-0.5">
          <SideProp label="Stage">
            <StageBadge stage={step.stage} />
          </SideProp>
          <SideProp label="Status">
            <StatusBadge status={step.status} />
          </SideProp>
          <SideProp label="Started">{step.started_at ? formatDate(step.started_at, "d MMM yyyy HH:mm") : "—"}</SideProp>
          <SideProp label="Ended">{step.ended_at ? formatDate(step.ended_at, "d MMM yyyy HH:mm") : "—"}</SideProp>
          {step.exit_code !== null && (
            <SideProp label="Exit code">
              <span className="inline-flex items-center gap-1 font-mono">
                {step.exit_code === 0 ? <CheckCircle2 size={13} className="text-ok" /> : <XCircle size={13} className="text-danger" />}
                {step.exit_code}
              </span>
            </SideProp>
          )}
          {step.run && (
            <SideProp label="Run">
              <Link to={step.run.url} className="text-accent hover:underline">
                {step.run.title}
              </Link>
            </SideProp>
          )}
          <SideProp label="Logged from">{step.source}</SideProp>
        </section>
      }
    >
      <IssuesAlert
        hits={step.open_issues}
        noun="step"
        lead={justLogged ? "Step saved. Please check these issues: your inputs may have a known problem." : undefined}
      />
      <FixedIssuesAlert hits={step.fixed_issues} noun="step" />
      <Section title="Why">
        {step.why ? <Markdown projectSlug={slug}>{step.why}</Markdown> : <p className="text-sm text-muted">No reason written. The why helps the next person most.</p>}
      </Section>
      {step.how && (
        <Section title="How">
          <Markdown projectSlug={slug}>{step.how}</Markdown>
        </Section>
      )}
      <div className="grid gap-6 sm:grid-cols-2">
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
