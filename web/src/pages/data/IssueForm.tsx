import { AlertTriangle, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { useMembers, type Stage } from "@/api/core";
import {
  ISSUE_KIND_LABELS,
  ISSUE_KINDS,
  ISSUE_STATUS_LABELS,
  ISSUE_STATUSES,
  SEVERITIES,
  useCreateIssue,
  useSimilarIssues,
  useUpdateIssue,
  type Issue,
  type IssueKind,
  type IssueStatus,
  type Severity,
} from "@/api/data";
import { Badge, ErrorBox, Input, MentionTextarea, Modal, Select, StatusBadge, Textarea, typeLabel } from "@/components";
import { SimilarItems } from "@/components/SimilarItems";
import { EntityPicker, type PickedEntity } from "./EntityPicker";
import { FormFooter, isSubmitShortcut, MoreDetails } from "./MoreDetails";

export const SEVERITY_HINT: Record<Severity, string> = {
  low: "Low: small, has an easy workaround",
  medium: "Medium: wrong results in some cases",
  high: "High: wrong results, people should know",
  critical: "Critical: stop using the affected data",
};

/** The kinds people can choose. A question is a thread under Ideas › Open questions, so
 * "question" is offered only to keep an old issue's kind. */
export function issueKindOptions(current?: IssueKind) {
  return ISSUE_KINDS.filter((k) => k !== "question" || k === current).map((k) => ({ value: k, label: ISSUE_KIND_LABELS[k] }));
}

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
  // the stage is kept as it is (no field for it any more); new issues start in "data"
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

  // Open issues that may be the same problem: shown while writing, so a bug is reported once.
  const debouncedTitle = useDebounced(title.trim(), 400);
  const affectRefs = issue ? issue.affects.map((a) => `${a.target.type}:${a.target.id}`) : targets.map((t) => `${t.type}:${t.id}`);
  const similarOn = open && (debouncedTitle.length >= 3 || affectRefs.length > 0);
  const { data: similarData } = useSimilarIssues(projectSlug, { title: debouncedTitle, affects: affectRefs, exclude: issue?.number }, similarOn);
  const similar = similarOn ? (similarData ?? []) : [];
  const likelyDup = similar.find((s) => s.likely_duplicate);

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
      footer={<FormFooter onCancel={onClose} onSubmit={submit} submitLabel={issue ? "Save" : "Report issue"} loading={busy} disabled={!title.trim()} />}
    >
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
        onKeyDown={(e) => {
          if (isSubmitShortcut(e)) {
            e.preventDefault();
            submit();
          }
        }}
      >
        <Input label="Title" required value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Precipitation is in m, not mm" />
        {similar.length > 0 && (
          <div className={likelyDup ? "rounded-md border border-warn/40 bg-warn-soft px-3 py-2" : "rounded-md border border-line bg-subtle px-3 py-2"}>
            {likelyDup ? (
              <p className="flex items-start gap-1.5 text-sm font-medium">
                <AlertTriangle size={15} className="mt-0.5 shrink-0 text-warn" aria-hidden />
                <span>
                  This looks like issue #{likelyDup.issue.number}, which is still open. Please add to it (a comment or new data) instead of reporting it again.
                </span>
              </p>
            ) : (
              <p className="text-sm font-medium">Similar open issues</p>
            )}
            {likelyDup && <p className="mt-2 text-xs font-medium text-muted">Similar open issues</p>}
            <ul className="mt-1 space-y-1">
              {similar.map((s) => (
                <li key={s.issue.id} className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-sm">
                  <Link to={`/p/${projectSlug}/issues/${s.issue.number}`} target="_blank" rel="noopener" className="min-w-0 font-medium text-accent hover:underline">
                    #{s.issue.number} {s.issue.title}
                  </Link>
                  <StatusBadge status={s.issue.status} />
                  {s.likely_duplicate && <Badge tone="warn">Likely the same</Badge>}
                  {s.reasons.length > 0 && <span className="w-full text-xs text-muted">{s.reasons.join(" · ")}</span>}
                </li>
              ))}
            </ul>
          </div>
        )}
        {/* D3: past results, decisions and ideas about the same thing (issues are listed above) */}
        {!issue && <SimilarItems projectSlug={projectSlug} title={title} kind="issue" hideTypes={["issue"]} />}
        <MentionTextarea projectSlug={projectSlug} label="What is wrong?" rows={5} value={body} onChange={(e) => setBody(e.target.value)} placeholder="What did you see, how did you find it, how to check it. Markdown works." />
        {!issue && (
          <div className="space-y-2">
            <p className="text-sm font-medium">What does it affect?</p>
            {targets.length > 0 && (
              <ul className="flex flex-wrap gap-1.5">
                {targets.map((t) => (
                  <li key={`${t.type}:${t.id}`} className="inline-flex max-w-full items-center gap-1 rounded-full border border-line bg-subtle py-0.5 pr-1 pl-2 text-xs">
                    <span className="text-muted">{typeLabel(t.type)}:</span>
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
        <Select label="Severity" value={severity} onChange={(e) => setSeverity(e.target.value as Severity)} options={SEVERITIES.map((s) => ({ value: s, label: s }))} hint={SEVERITY_HINT[severity]} wrapperClassName="sm:max-w-xs" />
        <MoreDetails defaultOpen={!!issue} count={[kind !== "data_bug", !!assignee, !!workaround.trim()].filter(Boolean).length}>
          <div className="grid gap-3 sm:grid-cols-2">
            <Select label="Kind" value={kind} onChange={(e) => setKind(e.target.value as IssueKind)} options={issueKindOptions(kind)} />
            <Select
              label="Assignee"
              value={assignee}
              onChange={(e) => setAssignee(e.target.value)}
              placeholder="Nobody"
              options={(members ?? []).map((m) => ({ value: m.user.id, label: m.user.name }))}
            />
            {issue && <Select label="Status" value={status} onChange={(e) => setStatus(e.target.value as IssueStatus)} options={ISSUE_STATUSES.map((s) => ({ value: s, label: ISSUE_STATUS_LABELS[s] }))} />}
          </div>
          <Textarea label="Workaround" rows={3} value={workaround} onChange={(e) => setWorkaround(e.target.value)} hint="Optional. What should people do until it is fixed?" />
        </MoreDetails>
        {error && <ErrorBox error={error} />}
        <button type="submit" className="hidden" />
      </form>
    </Modal>
  );
}

/** `value`, but only after it has stopped changing for `ms` milliseconds. */
function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}
