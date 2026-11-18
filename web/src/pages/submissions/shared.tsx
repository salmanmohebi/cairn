/** Shared parts of the Submissions pages (module O1). */
import clsx from "clsx";
import { CalendarClock } from "lucide-react";
import { useState, type FormEvent } from "react";
import {
  CLOSED_SUBMISSION_STATUSES,
  POINT_STATUS_LABELS,
  SUBMISSION_STATUS_LABELS,
  SUBMISSION_STATUSES,
  type PointStatus,
  type Progress,
  type SubmissionDetail,
  type SubmissionInput,
  type SubmissionStatus,
} from "@/api/extras";
import { Badge, Button, ErrorBox, Input, Modal, Select, Textarea, formatDate, type BadgeTone } from "@/components";

export const STATUS_TONES: Record<SubmissionStatus, BadgeTone> = {
  drafting: "neutral",
  submitted: "info",
  under_review: "violet",
  rebuttal: "warn",
  accepted: "ok",
  rejected: "danger",
  withdrawn: "neutral",
  camera_ready: "accent",
  published: "ok",
};

export const POINT_TONES: Record<PointStatus, BadgeTone> = { todo: "neutral", drafted: "info", done: "ok", wont_address: "neutral" };

export const STATUS_HELP: Record<SubmissionStatus, string> = {
  drafting: "We are still writing the paper.",
  submitted: "The paper is sent; no reviews yet.",
  under_review: "Reviewers are reading the paper.",
  rebuttal: "Reviews are in; we are writing our answers.",
  accepted: "The paper was accepted.",
  rejected: "The paper was not accepted.",
  withdrawn: "We took the paper back.",
  camera_ready: "We are making the final version.",
  published: "The paper is out.",
};

export function SubmissionStatusBadge({ status, className }: { status: SubmissionStatus; className?: string }) {
  return (
    <Badge tone={STATUS_TONES[status] ?? "neutral"} className={className} title={STATUS_HELP[status]}>
      {SUBMISSION_STATUS_LABELS[status] ?? status}
    </Badge>
  );
}

export function PointStatusBadge({ status }: { status: PointStatus }) {
  return <Badge tone={POINT_TONES[status]}>{POINT_STATUS_LABELS[status]}</Badge>;
}

export const statusOptions = SUBMISSION_STATUSES.map((s) => ({ value: s, label: SUBMISSION_STATUS_LABELS[s] }));

export function isClosed(status: SubmissionStatus) {
  return CLOSED_SUBMISSION_STATUSES.includes(status);
}

/** "in 3 days", "today", "2 days ago" for a deadline; red when close, muted when passed. */
export function DeadlineChip({ deadline, daysLeft, status, className }: { deadline: string | null; daysLeft: number | null; status: SubmissionStatus; className?: string }) {
  if (!deadline || daysLeft === null) return null;
  const relevant = status === "drafting" || status === "rebuttal" || status === "camera_ready";
  const text = daysLeft === 0 ? "today" : daysLeft === 1 ? "tomorrow" : daysLeft > 0 ? `in ${daysLeft} days` : `${-daysLeft} days ago`;
  const urgent = relevant && daysLeft >= 0 && daysLeft <= 7;
  return (
    <span
      className={clsx("inline-flex items-center gap-1 text-xs whitespace-nowrap", urgent ? "font-medium text-danger" : "text-muted", className)}
      title={`Deadline ${formatDate(deadline + "T00:00:00")}`}
    >
      <CalendarClock size={12} aria-hidden />
      {formatDate(deadline + "T00:00:00", "d MMM")} · {text}
    </span>
  );
}

/** A stacked bar: done (green), won't address (grey), drafted (blue), to do (empty). */
export function ProgressBar({ progress, className, showLabel = true }: { progress: Progress; className?: string; showLabel?: boolean }) {
  const { total } = progress;
  const pct = (n: number) => (total ? `${(100 * n) / total}%` : "0%");
  return (
    <div className={className}>
      <div
        className="flex h-2 w-full overflow-hidden rounded-full bg-subtle"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={progress.percent}
        aria-label={`${progress.addressed} of ${total} points answered`}
      >
        <span className="h-full bg-ok" style={{ width: pct(progress.done) }} />
        <span className="h-full bg-line-strong" style={{ width: pct(progress.wont_address) }} />
        <span className="h-full bg-info/60" style={{ width: pct(progress.drafted) }} />
      </div>
      {showLabel && (
        <p className="mt-1 text-xs text-muted">
          {total === 0 ? (
            "No review points yet"
          ) : (
            <>
              <span className="font-medium text-fg">{progress.percent}%</span> answered · {progress.done} done
              {progress.wont_address > 0 && <> · {progress.wont_address} won't address</>}
              {progress.drafted > 0 && <> · {progress.drafted} drafted</>}
              {progress.todo > 0 && <> · {progress.todo} to do</>}
            </>
          )}
        </p>
      )}
    </div>
  );
}

/** Create or edit a submission. */
export function SubmissionFormModal({
  open,
  onClose,
  initial,
  onSubmit,
  pending,
  error,
  title,
  submitLabel,
}: {
  open: boolean;
  onClose: () => void;
  initial?: Partial<SubmissionDetail>;
  onSubmit: (body: SubmissionInput) => void;
  pending: boolean;
  error: unknown;
  title: string;
  submitLabel: string;
}) {
  const [f, setF] = useState(() => ({
    title: initial?.title ?? "",
    venue: initial?.venue ?? "",
    track: initial?.track ?? "",
    deadline: initial?.deadline ?? "",
    status: (initial?.status ?? "drafting") as SubmissionStatus,
    arxiv_url: initial?.arxiv_url ?? "",
    openreview_url: initial?.openreview_url ?? "",
    decision_date: initial?.decision_date ?? "",
    notes: initial?.notes ?? "",
  }));
  const isNew = !initial?.id;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    onSubmit({
      ...f,
      title: f.title.trim(),
      deadline: f.deadline || null,
      decision_date: f.decision_date || null,
      ...(isNew ? {} : { notes: undefined }),
    });
  };
  return (
    <Modal
      open={open}
      onClose={onClose}
      title={title}
      size="lg"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form="submission-form" loading={pending} disabled={!f.title.trim()}>
            {submitLabel}
          </Button>
        </>
      }
    >
      <form id="submission-form" onSubmit={submit} className="space-y-4">
        <Input label="Paper title" required autoFocus value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} placeholder="e.g. Snow cover maps from coarse data" />
        <div className="grid gap-4 sm:grid-cols-2">
          <Input label="Venue" value={f.venue} onChange={(e) => setF({ ...f, venue: e.target.value })} placeholder="e.g. Example Conference 2027" />
          <Input label="Track (optional)" value={f.track} onChange={(e) => setF({ ...f, track: e.target.value })} placeholder="e.g. Main, Datasets" />
          <Input label="Deadline" type="date" value={f.deadline} onChange={(e) => setF({ ...f, deadline: e.target.value })} />
          <Select label="Status" value={f.status} onChange={(e) => setF({ ...f, status: e.target.value as SubmissionStatus })} options={statusOptions} hint={STATUS_HELP[f.status]} />
          <Input label="arXiv link" type="url" value={f.arxiv_url} onChange={(e) => setF({ ...f, arxiv_url: e.target.value })} placeholder="https://arxiv.org/abs/…" />
          <Input label="OpenReview link" type="url" value={f.openreview_url} onChange={(e) => setF({ ...f, openreview_url: e.target.value })} placeholder="https://openreview.net/forum?id=…" />
          {!isNew && <Input label="Decision date" type="date" value={f.decision_date} onChange={(e) => setF({ ...f, decision_date: e.target.value })} />}
        </div>
        {isNew && <Textarea label="Notes (optional)" rows={3} value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} hint="Anything the team should know: page limit, format, who submits." />}
        <ErrorBox error={error} />
      </form>
    </Modal>
  );
}
