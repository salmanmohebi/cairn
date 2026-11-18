import { X } from "lucide-react";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { ENTITY_LABELS, STAGES, useMembers, type Stage } from "@/api/core";
import {
  ISSUE_KIND_LABELS,
  ISSUE_KINDS,
  ISSUE_STATUS_LABELS,
  ISSUE_STATUSES,
  SEVERITIES,
  useCreateIssue,
  useUpdateIssue,
  type Issue,
  type IssueKind,
  type IssueStatus,
  type Severity,
} from "@/api/data";
import { Button, ErrorBox, Input, MentionTextarea, Modal, Select, Textarea } from "@/components";
import { EntityPicker, type PickedEntity } from "./EntityPicker";

export const SEVERITY_HINT: Record<Severity, string> = {
  low: "Low: small, has an easy workaround",
  medium: "Medium: wrong results in some cases",
  high: "High: wrong results, people should know",
  critical: "Critical: stop using the affected data",
};

/**
 * Report a new issue (with "affects" targets) or edit an existing one.
 * `affects` pre-fills the targets, e.g. the dataset whose page you are on.
 */
export function IssueFormModal({
  open,
  onClose,
  projectSlug,
  issue,
  affects = [],
  goToCreated = true,
}: {
  open: boolean;
  onClose: () => void;
  projectSlug: string;
  issue?: Issue;
  affects?: PickedEntity[];
  goToCreated?: boolean;
}) {
  const navigate = useNavigate();
  const create = useCreateIssue(projectSlug);
  const update = useUpdateIssue(projectSlug, issue?.number ?? 0);
  const { data: members } = useMembers(projectSlug);
  const [title, setTitle] = useState("");
  const [kind, setKind] = useState<IssueKind>("data_bug");
  const [severity, setSeverity] = useState<Severity>("medium");
  const [status, setStatus] = useState<IssueStatus>("open");
  const [stage, setStage] = useState<string>("data");
  const [assignee, setAssignee] = useState("");
  const [body, setBody] = useState("");
  const [workaround, setWorkaround] = useState("");
  const [targets, setTargets] = useState<PickedEntity[]>([]);
  const affectsKey = affects.map((a) => `${a.type}:${a.id}`).join(",");

  useEffect(() => {
    if (!open) return;
    setTitle(issue?.title ?? "");
    setKind(issue?.kind ?? "data_bug");
    setSeverity(issue?.severity ?? "medium");
    setStatus(issue?.status ?? "open");
    setStage(issue ? (issue.stage ?? "") : "data");
    setAssignee(issue?.assignee_user_id ?? "");
    setBody(issue?.body ?? "");
    setWorkaround(issue?.workaround ?? "");
    setTargets(issue ? [] : affects);
    create.reset();
    update.reset();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, issue?.id, affectsKey]);

  const error = create.error ?? update.error;
  const busy = create.isPending || update.isPending;
  const submit = () => {
    if (!title.trim()) return;
    const common = {
      title: title.trim(),
      body,
      kind,
      severity,
      stage: (stage || null) as Stage | null,
      assignee_user_id: assignee || null,
      workaround,
    };
    if (issue) {
      update.mutate({ ...common, status }, { onSuccess: onClose });
    } else {
      create.mutate(
        { ...common, affects: targets.map((t) => ({ type: t.type, id: t.id })) },
        {
          onSuccess: (created) => {
            onClose();
            if (goToCreated) navigate(`/p/${projectSlug}/issues/${created.number}`);
          },
        },
      );
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      size="lg"
      title={issue ? `Edit issue #${issue.number}` : "Report an issue"}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" onClick={submit} loading={busy} disabled={!title.trim()}>
            {issue ? "Save" : "Report issue"}
          </Button>
        </>
      }
    >
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <Input label="Title" required value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Precipitation is in m, not mm" />
        <div className="grid gap-3 sm:grid-cols-3">
          <Select label="Kind" value={kind} onChange={(e) => setKind(e.target.value as IssueKind)} options={ISSUE_KINDS.map((k) => ({ value: k, label: ISSUE_KIND_LABELS[k] }))} />
          <Select label="Severity" value={severity} onChange={(e) => setSeverity(e.target.value as Severity)} options={SEVERITIES.map((s) => ({ value: s, label: s }))} hint={SEVERITY_HINT[severity]} />
          <Select label="Stage" value={stage} onChange={(e) => setStage(e.target.value)} placeholder="No stage" options={[...STAGES]} />
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Select
            label="Assignee"
            value={assignee}
            onChange={(e) => setAssignee(e.target.value)}
            placeholder="Nobody"
            options={(members ?? []).map((m) => ({ value: m.user.id, label: m.user.name }))}
          />
          {issue && <Select label="Status" value={status} onChange={(e) => setStatus(e.target.value as IssueStatus)} options={ISSUE_STATUSES.map((s) => ({ value: s, label: ISSUE_STATUS_LABELS[s] }))} />}
        </div>
        <MentionTextarea projectSlug={projectSlug} label="What is wrong?" rows={5} value={body} onChange={(e) => setBody(e.target.value)} placeholder="What did you see, how did you find it, how to check it. Markdown works." />
        <Textarea label="Workaround" rows={3} value={workaround} onChange={(e) => setWorkaround(e.target.value)} hint="Optional. What should people do until it is fixed?" />
        {!issue && (
          <div className="space-y-2">
            <p className="text-sm font-medium">What does it affect?</p>
            {targets.length > 0 && (
              <ul className="flex flex-wrap gap-1.5">
                {targets.map((t) => (
                  <li key={`${t.type}:${t.id}`} className="inline-flex max-w-full items-center gap-1 rounded-full border border-line bg-subtle py-0.5 pr-1 pl-2 text-xs">
                    <span className="text-muted">{ENTITY_LABELS[t.type]}:</span>
                    <span className="truncate">{t.title}</span>
                    <button type="button" aria-label="Remove" className="rounded-full p-0.5 text-muted hover:bg-surface hover:text-danger" onClick={() => setTargets((ts) => ts.filter((x) => x !== t))}>
                      <X size={12} />
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <EntityPicker
              projectSlug={projectSlug}
              exclude={targets.map((t) => `${t.type}:${t.id}`)}
              onPick={(p) => setTargets((ts) => (ts.some((t) => t.type === p.type && t.id === p.id) ? ts : [...ts, p]))}
            />
            <p className="text-xs text-muted">You can add more later. Cairn then shows everything made from these (the impact).</p>
          </div>
        )}
        {error && <ErrorBox error={error} />}
        <button type="submit" className="hidden" />
      </form>
    </Modal>
  );
}
