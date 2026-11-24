import { Dot, type BadgeTone } from "./Badge";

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

/** Human words for the stored status values (the same word in filters and rows). */
const STATUS_WORDS: Record<string, string> = {
  raw: "New", todo: "To do", backlog: "Backlog", wontfix: "Won't fix", no_access: "No access", to_read: "To read", not_relevant: "Not relevant",
  under_review: "Under review", camera_ready: "Camera ready", wont_address: "Won't address", ok: "OK",
};

/** The word of a status: "To do", "New", "Accepted" (sentence case). */
export function statusWord(status: string): string {
  const w = STATUS_WORDS[status] ?? statusLabel(status);
  return w.charAt(0).toUpperCase() + w.slice(1);
}

/** A status as a dot in its meaning color + the human word ("To do", "Accepted"), one calm style everywhere (B2). */
export function StatusBadge({ status, className }: { status: string | null | undefined; className?: string }) {
  if (!status) return null;
  return (
    <span className={`inline-flex shrink-0 items-center gap-1.5 text-meta whitespace-nowrap text-fg ${className ?? ""}`}>
      <Dot tone={statusTone(status)} />
      {statusWord(status)}
    </span>
  );
}
