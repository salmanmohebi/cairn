import { useLite } from "@/layout/lite";
import { Dot, DotBadge, type BadgeTone } from "./Badge";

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

/** Cairn Lite: human words for the stored status values (the same word in filters and rows). */
const LITE_LABELS: Record<string, string> = {
  raw: "New", todo: "To do", backlog: "Backlog", wontfix: "Won't fix", no_access: "No access", to_read: "To read", not_relevant: "Not relevant",
  under_review: "Under review", camera_ready: "Camera ready", wont_address: "Won't address", ok: "OK",
};

/** The Lite word of a status: "To do", "New", "Accepted" (sentence case). */
export function liteStatusLabel(status: string): string {
  const w = LITE_LABELS[status] ?? statusLabel(status);
  return w.charAt(0).toUpperCase() + w.slice(1);
}

/** A status as a dot in its meaning color + the word (B2). Lite: one calm style everywhere (no
 * border), with human words. */
export function StatusBadge({ status, className }: { status: string | null | undefined; className?: string }) {
  const [lite] = useLite();
  if (!status) return null;
  if (lite)
    return (
      <span className={`inline-flex shrink-0 items-center gap-1.5 text-meta whitespace-nowrap text-fg ${className ?? ""}`}>
        <Dot tone={statusTone(status)} />
        {liteStatusLabel(status)}
      </span>
    );
  return (
    <DotBadge tone={statusTone(status)} className={className}>
      {statusLabel(status)}
    </DotBadge>
  );
}
