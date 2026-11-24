/**
 * Warnings for open issues (data bugs, code bugs, errata) that may affect an entity, directly or
 * through something it was made from. Used on result, step, run and dataset pages, list rows and
 * feed cards. The server sends these as `open_issues: IssueHit[]`.
 *
 * Also warnings for fixed issues (`fixed_issues: IssueHit[]`): the entity was made before the
 * issue was fixed, with the buggy data or code, so it may need a re-run.
 */
import clsx from "clsx";
import { AlertTriangle, History } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router";
import { useLite } from "@/layout/lite";
import { ENTITY_LABELS, type IssueHit } from "@/api/core";
import { Badge } from "./Badge";
import { StatusBadge } from "./StatusBadge";
import { formatDate } from "./TimeAgo";

/** One row per issue (an issue can reach an entity on several paths; keep the closest one). */
export function uniqueIssues(hits: IssueHit[] | undefined): IssueHit[] {
  const best = new Map<string, IssueHit>();
  for (const h of hits ?? []) {
    const prev = best.get(h.issue.id);
    if (!prev || h.depth < prev.depth) best.set(h.issue.id, h);
  }
  return [...best.values()].sort((a, b) => a.depth - b.depth);
}

/** "#12 Title". The server title may already start with "#12 " (entity resolver), so add it only once. */
function issueText(h: IssueHit): string {
  const n = h.issue.number;
  const t = h.issue.title ?? "";
  if (!n) return t;
  const prefix = `#${n} `;
  return t.startsWith(prefix) ? t : prefix + t;
}

function issueLabel(n: number): string {
  return n === 1 ? "1 open issue" : `${n} open issues`;
}

/** A small warning badge for tables, lists and cards. Renders nothing when there are no issues. */
export function IssueBadge({ hits, className }: { hits: IssueHit[] | undefined; className?: string }) {
  const list = uniqueIssues(hits);
  if (list.length === 0) return null;
  const title = list.map((h) => issueText(h)).join("\n");
  return (
    <Badge tone="warn" icon={<AlertTriangle size={11} />} className={className} title={`May be affected by:\n${title}`}>
      {issueLabel(list.length)}
    </Badge>
  );
}

/**
 * A warning box listing the open issues that may affect this entity, with links to each issue
 * and to the upstream thing it affects. `noun` names the entity ("result", "step", "dataset").
 * `lead` is an optional first line, e.g. "Step saved." right after a write.
 */
export function IssuesAlert({ hits, noun, lead, className }: { hits: IssueHit[] | undefined; noun: string; lead?: ReactNode; className?: string }) {
  const list = uniqueIssues(hits);
  const [lite] = useLite();
  if (list.length === 0) return null;
  // Lite: one quiet line with the links (no yellow box, no status chips)
  if (lite)
    return (
      <div role="note" className={`text-sm text-muted ${className ?? ""}`}>
        {lead && <p className="mb-1 text-fg">{lead}</p>}
        <p className="flex flex-wrap items-center gap-x-1.5">
          <AlertTriangle size={14} className="text-warn" aria-hidden />
          {list.length === 1 ? `A known issue may affect this ${noun}:` : `${list.length} known issues may affect this ${noun}:`}
          {list.map((h, i) => (
            <span key={h.issue.id}>
              <Link to={h.issue.url} className="text-accent hover:underline">
                {issueText(h)}
              </Link>
              {i < list.length - 1 && ","}
            </span>
          ))}
        </p>
      </div>
    );
  return (
    <div role="alert" className={`rounded-lg border border-warn/40 bg-warn-soft px-4 py-3 text-sm ${className ?? ""}`}>
      {lead && <p className="mb-1 text-fg">{lead}</p>}
      <div className="mb-1 flex items-center gap-2 font-medium text-warn">
        <AlertTriangle size={15} />
        {list.length === 1 ? `1 open issue may affect this ${noun}` : `${list.length} open issues may affect this ${noun}`}
      </div>
      <ul className="space-y-1">
        {list.map((h) => (
          <li key={h.issue.id} className="flex flex-wrap items-center gap-1.5 text-fg">
            <Link to={h.issue.url} className="font-medium text-accent hover:underline">
              {issueText(h)}
            </Link>
            {h.issue.status && <StatusBadge status={h.issue.status} />}
            <span className="text-muted">
              {h.depth === 0 ? (
                `affects this ${noun} directly`
              ) : (
                <>
                  via {ENTITY_LABELS[h.via.type] ?? h.via.type}{" "}
                  <Link to={h.via.url} className="hover:underline">
                    {h.via.title}
                  </Link>
                </>
              )}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Keep only non-empty strings (the server sends `extra.warnings` as a list of short sentences). */
export function warningList(warnings: unknown): string[] {
  return Array.isArray(warnings) ? warnings.filter((w): w is string => typeof w === "string" && w.trim() !== "") : [];
}

/**
 * One warning chip for a list of short warning sentences (Status items: open issues in the
 * lineage, made before a fix, needs a new check, …). Shows the first one and "(+N more)"; the
 * full list is the tooltip and is read by screen readers.
 *
 * The text WRAPS on narrow screens instead of keeping one long line: a no-wrap chip makes its
 * card (a grid or table cell) at least as wide as the chip, and that made the page scroll sideways
 * at 390 px. `min-w-0 max-w-full` lets it shrink inside flex rows. Renders nothing when empty.
 */
export function WarningChip({ warnings, className }: { warnings: unknown; className?: string }) {
  const list = warningList(warnings);
  if (list.length === 0) return null;
  const text = list.length === 1 ? list[0] : `${list[0]} (+${list.length - 1} more)`;
  return (
    <span
      className={clsx("inline-flex max-w-full min-w-0 items-start gap-1 rounded-control bg-warn-soft px-2 py-0.5 text-xs leading-snug text-warn", className)}
      title={list.join("\n")}
    >
      <AlertTriangle size={12} aria-hidden className="mt-[0.15em] shrink-0" />
      <span className="min-w-0 [overflow-wrap:anywhere]">{text}</span>
      {list.length > 1 && <span className="sr-only">{`All warnings: ${list.join(". ")}`}</span>}
    </span>
  );
}

function fixedOn(h: IssueHit): string {
  const d = formatDate(h.fixed_at);
  return d ? ` (fixed ${d})` : "";
}

/** A small badge for things made before an issue that affects them was fixed. */
export function FixedIssueBadge({ hits, className }: { hits: IssueHit[] | undefined; className?: string }) {
  const list = uniqueIssues(hits);
  if (list.length === 0) return null;
  const title = list.map((h) => `${issueText(h)}${fixedOn(h)}`).join("\n");
  return (
    <Badge tone="warn" icon={<History size={11} />} className={className} title={`Made before these issues were fixed. A re-run may be needed:\n${title}`}>
      {list.length === 1 ? "made before a fix" : `made before ${list.length} fixes`}
    </Badge>
  );
}

/** A warning box: this entity was made before these issues were fixed, so a re-run may be needed. */
export function FixedIssuesAlert({ hits, noun, className }: { hits: IssueHit[] | undefined; noun: string; className?: string }) {
  const list = uniqueIssues(hits);
  if (list.length === 0) return null;
  return (
    <div role="status" className={`rounded-lg border border-warn/40 bg-warn-soft px-4 py-3 text-sm ${className ?? ""}`}>
      <div className="mb-1 flex items-center gap-2 font-medium text-warn">
        <History size={15} />
        {`This ${noun} was made before ${list.length === 1 ? "an issue was" : `${list.length} issues were`} fixed. A re-run may be needed.`}
      </div>
      <ul className="space-y-1">
        {list.map((h) => (
          <li key={h.issue.id} className="flex flex-wrap items-center gap-1.5 text-fg">
            <span>Made before</span>
            <Link to={h.issue.url} className="font-medium text-accent hover:underline">
              issue {issueText(h)}
            </Link>
            <span>was fixed{h.fixed_at ? ` (${formatDate(h.fixed_at)})` : ""}.</span>
            {h.depth > 0 && (
              <span className="text-muted">
                It affected {ENTITY_LABELS[h.via.type] ?? h.via.type}{" "}
                <Link to={h.via.url} className="hover:underline">
                  {h.via.title}
                </Link>
                .
              </span>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
