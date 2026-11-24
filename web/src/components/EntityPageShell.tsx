import { ChevronRight, MoreHorizontal } from "lucide-react";
import { lazy, Suspense, useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router";
import { OpenFileLink } from "@/pages/files/OpenFileLink";
import { useFirstWeekTick } from "@/pages/home/homeSummary";
import { AttachmentUploader } from "./AttachmentUploader";
import { buttonClass } from "./Button";
import { EntityNotes } from "./docview/EntityNotes";
import { marginKey, useHasPageNotes } from "./docview/marginRegistry";
import { useFollowAction } from "./FollowButton";
import { LinksPanel } from "./LinksPanel";
import { Menu, type MenuItem } from "./Menu";
import { MissingLine } from "./MissingLine";
import type { Crumb } from "./PageHeader";
import { PropertiesPanel, PropertyValue, type PropertiesPanelProps } from "./PropertiesPanel";
import { GitHubChips } from "./slots/GitHubChips";
import { useGitHubIssueAction } from "./slots/GitHubIssueButton";
import { useShareAction } from "./slots/ShareButton";

/** "Part of the session …" (D6), loaded on demand: the shell bundle stays small. */
const SessionLine = lazy(() => import("@/pages/agents/SessionLine").then((m) => ({ default: m.SessionLine })));

/** "Create a GitHub issue" is offered on these pages only (the work items). */
const GITHUB_ISSUE_TYPES = new Set(["task", "issue", "decision"]);
/** Pages whose replies are the conversation: no separate comments list. */
const NO_COMMENTS_TYPES = new Set(["thread"]);
/** A new member's first-week list ticks "decisions" / "data" when they open one (P1). */
const FIRST_WEEK_KEY: Record<string, string> = { decision: "decisions", dataset: "data" };

export type EntityPageShellProps = {
  projectSlug: string;
  /** entity type and id of the thing this page shows (use the real id, not the number) */
  targetType: string;
  targetId: string;
  title: ReactNode;
  /** small line next to the status (author, dates…) */
  subtitle?: ReactNode;
  /** the status badge of the header, when `properties` has no "Status" row */
  badges?: ReactNode;
  /** the one main action of the header (one button; Edit when there is nothing better) */
  actions?: ReactNode;
  /** the page's other actions, for the one "…" menu. Items with `danger` go last, after the
   * shell's own items (Follow, Share with a link…, Create a GitHub issue). Dividers are ignored. */
  moreItems?: MenuItem[];
  breadcrumbs?: Crumb[];
  /** the page content */
  children: ReactNode;
  /** extra content at the top of the closed "Details" section */
  side?: ReactNode;
  /** the properties. The "Status" row is the header badge, rows marked `inline` (or the first
   * four) are under the title, and the rest go into the closed "Details" section */
  properties?: PropertiesPanelProps;
  /** turn off parts of "Details" you do not want */
  showAttachments?: boolean;
  /** the Connections section after the page content (false: the page places <LinksPanel> itself) */
  showLinks?: boolean;
  /** "Missing: …" keys the page already says in its own words (see MissingLine `skip`) */
  missingSkip?: string[];
};

/**
 * The one layout of every item page (idea, task, decision, dataset, issue, result, run, step,
 * doc, meeting, thread, paper, submission): one column.
 *   header: breadcrumbs, title, status + one meta line, the one main action and one "…" menu
 *           (page actions, Follow, Share with a link…, Create a GitHub issue, then Delete)
 *   one quiet "Missing: license, location" line when the record has gaps (P3, MissingLine);
 *   a link with ?fix=<key> opens "Details", where the missing field is
 *   the most useful properties under the title; a closed "Details" section with the other
 *   properties, Attachments, the item's file and GitHub chips
 *   the page content (its DocumentView shows the comments in the margin)
 *   Connections (LinksPanel): the item's links as a list or a graph, always open
 *   a "Comments" list only when no DocumentView on the page lists the page comments (and not on
 *   a discussion, whose replies are the conversation)
 */
export function EntityPageShell({
  projectSlug,
  targetType,
  targetId,
  title,
  subtitle,
  badges,
  actions,
  moreItems,
  breadcrumbs,
  children,
  side,
  properties,
  showAttachments = true,
  showLinks = true,
  missingSkip,
}: EntityPageShellProps) {
  const target = { projectSlug, targetType, targetId };
  const follow = useFollowAction(target);
  const share = useShareAction(target);
  const github = useGitHubIssueAction(target);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const hasPageNotes = useHasPageNotes(marginKey(projectSlug, targetType, targetId));
  useFirstWeekTick(projectSlug, FIRST_WEEK_KEY[targetType] ?? null);
  // ?fix=<key> (from "Missing: …" or Home "Tidy up"): open Details, where the field is
  const [params] = useSearchParams();
  const fix = params.get("fix");
  const detailsRef = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const el = detailsRef.current;
    if (!fix || !el) return;
    el.open = true;
    setDetailsOpen(true);
    el.scrollIntoView({ block: "nearest" });
  }, [fix]);

  // properties: Status -> header badge; inline rows with a value under the title; the rest
  // (and empty ones, e.g. "no due date") -> Details
  const rows = (properties?.rows ?? []).filter((r) => !r.hidden);
  const statusRow = rows.find((r) => r.label === "Status");
  const rest = rows.filter((r) => r !== statusRow);
  const marked = rest.some((r) => r.inline !== undefined);
  const inlineRows = (marked ? rest.filter((r) => r.inline) : rest.slice(0, 4)).filter((r) => !isEmptyRow(r));
  const detailRows = rest.filter((r) => !inlineRows.includes(r));
  const canEdit = !!properties?.canEdit;

  // one "…" menu: page actions, then the shell's actions, then the danger items
  const pageItems = (moreItems ?? []).filter((x) => !("divider" in x));
  const danger = pageItems.filter((x) => "danger" in x && x.danger);
  const own = pageItems.filter((x) => !danger.includes(x));
  const shellItems = [follow, share.item, GITHUB_ISSUE_TYPES.has(targetType) ? github.item : null].filter((x): x is MenuItem => x !== null);
  const groups = [own, shellItems, danger].filter((g) => g.length > 0);
  const menu: MenuItem[] = groups.flatMap((g, i) => (i > 0 ? [{ divider: true as const }, ...g] : g));

  return (
    <div className="mx-auto max-w-5xl">
      <header className="mb-8">
        {breadcrumbs && breadcrumbs.length > 0 && (
          <nav className="mb-3 flex flex-wrap items-center gap-1 text-xs text-muted" aria-label="Breadcrumb">
            {breadcrumbs.map((c, i) => (
              <span key={i} className="inline-flex items-center gap-1">
                {i > 0 && <ChevronRight size={12} aria-hidden />}
                {c.to ? (
                  <Link to={c.to} className="hover:text-fg">
                    {c.label}
                  </Link>
                ) : (
                  c.label
                )}
              </span>
            ))}
          </nav>
        )}
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0 sm:flex-1">
            <h1 className="text-xl font-semibold tracking-tight text-fg sm:text-2xl">{title}</h1>
            {(statusRow || badges || subtitle) && (
              <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted">
                {statusRow ? (
                  <span className="inline-flex items-center">
                    <PropertyValue row={statusRow} canEdit={canEdit} />
                  </span>
                ) : (
                  badges
                )}
                {subtitle && <span className="min-w-0">{subtitle}</span>}
              </div>
            )}
          </div>
          <div className="flex max-w-full shrink-0 flex-wrap items-center gap-2">
            {actions}
            {menu.length > 0 && (
              <Menu
                label="More actions"
                trigger={
                  <span className={buttonClass("ghost", "md", "px-2.5")}>
                    <MoreHorizontal size={16} aria-hidden />
                  </span>
                }
                items={menu}
              />
            )}
          </div>
        </div>
        <MissingLine projectSlug={projectSlug} targetType={targetType} targetId={targetId} className="mt-2" skip={missingSkip} />
        {inlineRows.length > 0 && <PropertiesPanel className="mt-4 max-w-xl" rows={inlineRows} canEdit={canEdit} saving={properties?.saving} />}
        <details ref={detailsRef} className="group mt-2" onToggle={(e) => setDetailsOpen((e.currentTarget as HTMLDetailsElement).open)}>
          <summary className="inline-flex cursor-pointer list-none items-center gap-1 rounded-control py-1 pr-1.5 text-sm text-muted select-none hover:text-fg [&::-webkit-details-marker]:hidden">
            <ChevronRight size={14} className="transition-transform group-open:rotate-90" aria-hidden />
            Details
          </summary>
          {/* rendered only when open: attachments and links load on demand */}
          {detailsOpen && (
            <div className="mt-2 max-w-xl space-y-6 pb-2 pl-5">
              {(detailRows.length > 0 || properties?.footer) && <PropertiesPanel rows={detailRows} canEdit={canEdit} footer={properties?.footer} />}
              {side}
              <Suspense fallback={null}>
                <SessionLine projectSlug={projectSlug} targetType={targetType} targetId={targetId} />
              </Suspense>
              <OpenFileLink {...target} />
              <GitHubChips {...target} />
              {showAttachments && <AttachmentUploader {...target} />}
            </div>
          )}
        </details>
      </header>
      <div className="space-y-6">{children}</div>
      {/* Connections: open on every item page (not inside "Details"): what it rests on, what
          rests on it, what supports or contradicts it. A page can place it itself (showLinks={false}). */}
      {showLinks && <LinksPanel {...target} className="mt-10" />}
      {!hasPageNotes && !NO_COMMENTS_TYPES.has(targetType) && (
        <div className="mt-10">
          <EntityNotes {...target} />
        </div>
      )}
      {share.modal}
      {github.modal}
    </div>
  );
}

/** A property with no value (and an empty edit value): shown only in "Details". */
function isEmptyRow(r: NonNullable<EntityPageShellProps["properties"]>["rows"][number]): boolean {
  const v = r.value;
  if (v !== undefined && v !== null && v !== "" && v !== false) return false;
  return !r.edit || r.edit.value === "";
}

/** A labeled row for the "Details" section: <SideProp label="Status"><StatusBadge …/></SideProp> */
export function SideProp({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-3 py-1 text-sm">
      <span className="shrink-0 text-muted">{label}</span>
      <span className="min-w-0 text-right">{children}</span>
    </div>
  );
}
