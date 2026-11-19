import { DotBadge, type BadgeTone } from "./Badge";

/** Colors for every status value used in the SPEC. Unknown values are neutral. */
const statusTones: Record<string, BadgeTone> = {
  // generic progress
  open: "info", todo: "neutral", backlog: "neutral", doing: "warn", running: "warn", review: "violet",
  done: "ok", closed: "neutral", planned: "neutral", failed: "danger", abandoned: "neutral", discarded: "neutral",
  // issues
  confirmed: "warn", fixed: "ok", wontfix: "neutral",
  // datasets, pointers
  active: "ok", legacy: "warn", deprecated: "danger", ok: "ok", missing: "danger", changed: "warn", no_access: "warn", unknown: "neutral",
  // findings / results
  draft: "neutral", checked: "info", published: "ok", retracted: "danger",
  // decisions
  proposed: "info", accepted: "ok", superseded: "neutral", rejected: "danger",
  // papers, suggestions
  to_read: "neutral", reading: "warn", read: "info", relevant: "accent", used: "ok", not_relevant: "neutral", pending: "info",
  // ideas
  raw: "neutral", discussing: "info", testing: "warn", validated: "ok", parked: "neutral",
  // boards, threads
  voting: "violet", answered: "ok", resolved: "ok",
  // v2: submissions and review points (O), GitHub items (K)
  drafting: "neutral", submitted: "info", under_review: "violet", rebuttal: "warn", withdrawn: "neutral",
  camera_ready: "accent", drafted: "info", wont_address: "neutral", merged: "violet",
  // severity / priority
  low: "neutral", normal: "neutral", medium: "info", high: "warn", critical: "danger",
};

/** The meaning color of a status value (neutral when unknown). */
export function statusTone(status: string | null | undefined): BadgeTone {
  return (status && statusTones[status]) || "neutral";
}

export function statusLabel(status: string): string {
  return status.replace(/_/g, " ");
}

/** A status as a dot in its meaning color + the word (B2). */
export function StatusBadge({ status, className }: { status: string | null | undefined; className?: string }) {
  if (!status) return null;
  return (
    <DotBadge tone={statusTone(status)} className={className}>
      {statusLabel(status)}
    </DotBadge>
  );
}
