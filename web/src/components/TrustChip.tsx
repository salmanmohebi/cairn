/**
 * The one trust chip of a result or run (Lane 2, computed by the server in cairn/trust.py):
 * "Checked by Tom" / "Needs a new check: <reason>" / "Made by agent, not reviewed" /
 * "Not checked" (and "Retracted"). The details of the check (note, ticked boxes, when) show on
 * hover and to screen readers.
 *
 * Use it on lists, Home and share views:
 *   <TrustChip trust={result.trust} />                 // results carry `trust`
 *   const chips = useTrust(slug, runs.map((r) => `run:${r.id}`));
 *   <TrustChip trust={chips[`run:${run.id}`]} />       // anything else: ask the server once
 *
 * On an item page, add the quiet "How do we know this?" button. It opens the item's Connections
 * full screen on "How we got here". Either next to the chip (`trace`), or on its own where the
 * chip sits inside something clickable (an editable status row: never nest buttons):
 *   <TrustChip trust={run.trust} trace={{ projectSlug: slug, type: "run", id: run.id }} />
 *   <HowDoWeKnow projectSlug={slug} type="finding" id={result.id} />
 */
import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { AlertTriangle, BadgeCheck, Bot, CircleDashed, Network, XCircle } from "lucide-react";
import { api } from "@/api/client";
import { ConnectionsButton } from "./connections";

export type TrustState = "checked" | "needs_check" | "agent" | "unchecked" | "retracted";

export type Trust = {
  state: TrustState;
  label: string;
  reason?: string | null;
  by?: { id: string; name: string } | null;
  at?: string | null;
  note?: string;
  items?: string[];
  pinned?: boolean;
  /** runs: the result whose check covers the run ("finding:<id>") */
  via?: string | null;
};

/** The default tick boxes of "Mark checked" (the same keys as cairn.trust.CHECK_ITEMS). */
export const CHECK_ITEM_LABELS: Record<string, string> = {
  data_version: "Right data version",
  baseline: "Fair baseline",
  commit: "Commit present",
  numbers: "Numbers re-read",
  claim: "Claim matches evidence",
};

const LOOK: Record<TrustState, { icon: typeof BadgeCheck; color: string }> = {
  checked: { icon: BadgeCheck, color: "text-ok" },
  needs_check: { icon: AlertTriangle, color: "text-warn" },
  agent: { icon: Bot, color: "text-info" },
  unchecked: { icon: CircleDashed, color: "text-muted" },
  retracted: { icon: XCircle, color: "text-danger" },
};

/** The words behind the chip: who checked, when, the note and the ticked boxes. */
export function trustDetails(t: Trust): string {
  const parts: string[] = [t.label];
  if (t.at) parts[0] += ` on ${new Date(t.at).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })}`;
  if (t.note) parts.push(`Note: ${t.note}`);
  if (t.items?.length) parts.push(`Checked: ${t.items.map((k) => CHECK_ITEM_LABELS[k] ?? k).join(", ")}`);
  if (t.state === "checked" && !t.pinned) parts.push("This check was made before checks kept the version.");
  if (t.via) parts.push("Through a checked result that uses it as evidence.");
  return parts.join(". ");
}

export function TrustChip({
  trust,
  className,
  short = false,
  trace,
}: {
  trust: Trust | null | undefined;
  className?: string;
  short?: boolean;
  /** the item whose trace "How do we know this?" opens (item pages only, not lists) */
  trace?: { projectSlug: string; type: string; id: string };
}) {
  if (!trust) return null;
  if (trace)
    return (
      <span className="inline-flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
        <TrustChip trust={trust} className={className} short={short} />
        <HowDoWeKnow projectSlug={trace.projectSlug} type={trace.type} id={trace.id} />
      </span>
    );
  const { icon: Icon, color } = LOOK[trust.state] ?? LOOK.unchecked;
  // short: "Needs a new check" without the reason (for narrow rows; the reason is on hover)
  const text = short && trust.state === "needs_check" ? "Needs a new check" : trust.label;
  const details = trustDetails(trust);
  return (
    <span title={details} className={clsx("inline-flex min-w-0 items-center gap-1 text-meta whitespace-nowrap text-muted", className)} data-trust={trust.state}>
      <Icon size={13} className={clsx("shrink-0", color)} aria-hidden />
      <span className="truncate">{text}</span>
      {details !== text && <span className="sr-only">. {details}</span>}
    </span>
  );
}

/** "How do we know this?": the item's Connections, full screen, on "How we got here". The main
 * entry to the first question a reader has, so it is a normal-size button, not a small link. */
export function HowDoWeKnow({ projectSlug, type, id, className }: { projectSlug: string; type: string; id: string; className?: string }) {
  return (
    <ConnectionsButton
      projectSlug={projectSlug}
      type={type}
      id={id}
      mode="up"
      label="How do we know this?"
      icon={<Network size={14} aria-hidden />}
      className={clsx("gap-1.5 rounded-control border border-line px-2 py-0.5 text-sm font-medium text-accent hover:bg-subtle", className)}
    />
  );
}

/** The chips of many results and runs in one request: {"run:<id>": Trust, "finding:<id>": Trust}. */
export function useTrust(slug: string, refs: string[]) {
  const key = [...new Set(refs)].sort();
  const { data } = useQuery({
    queryKey: ["project", slug, "log", "trust", key],
    queryFn: () => api.get<Record<string, Trust>>(`/projects/${slug}/findings/trust`, { refs: key.join(",") }),
    enabled: !!slug && key.length > 0,
    staleTime: 30_000,
  });
  return data ?? {};
}
