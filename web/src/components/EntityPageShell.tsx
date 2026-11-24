import { ChevronRight, FileCode2, Link2, MoreHorizontal, Paperclip } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router";
import { useIsGuest } from "@/api/core";
import { fileUrl, useFileOfEntity } from "@/api/files";
import { useLite } from "@/layout/lite";
import { OpenFileLink } from "@/pages/files/OpenFileLink";
import { DiscussionsAbout } from "@/pages/talk/DiscussionsAbout";
import { AttachmentUploader } from "./AttachmentUploader";
import { CommentsPanel } from "./CommentsPanel";
import { EntityNotes } from "./docview/EntityNotes";
import { marginKey, useHasPageNotes } from "./docview/marginRegistry";
import { FollowButton, useFollowAction } from "./FollowButton";
import { LinksPanel } from "./LinksPanel";
import { Modal } from "./Modal";
import { PageHeader, type Crumb } from "./PageHeader";
import { PropertiesPanel, PropertyValue, type PropertiesPanelProps } from "./PropertiesPanel";
import { Reactions } from "./Reactions";
import { COLLAPSE_KEYS } from "./collapse";
import { SideColumnLayout } from "./SideColumn";
import { buttonClass } from "./Button";
import { Menu, type MenuItem } from "./Menu";
import { useAddToDeckAction } from "./slots/AddToDeckButton";
import { ChapterChip } from "./slots/ChapterChip";
import { GitHubChips } from "./slots/GitHubChips";
import { useGitHubIssueAction } from "./slots/GitHubIssueButton";
import { ShareButton, useShareAction } from "./slots/ShareButton";

export type EntityPageShellProps = {
  projectSlug: string;
  /** entity type and id of the thing this page shows (use the real id, not the number) */
  targetType: string;
  targetId: string;
  title: ReactNode;
  /** small line under the title (author, dates…) */
  subtitle?: ReactNode;
  /** status / stage badges next to the title */
  badges?: ReactNode;
  /** buttons on the right of the header: one primary action and Edit (PLAN B5) */
  actions?: ReactNode;
  /** the page's other actions. They go into the one "…" menu of the header, after the shell's own
   * ("Add to presentation", "Create a GitHub issue"). Render no "…" menu of your own. */
  moreItems?: MenuItem[];
  breadcrumbs?: Crumb[];
  /** main column content */
  children: ReactNode;
  /** extra content at the top of the side column (properties, metadata); Lite: inside "Details" */
  side?: ReactNode;
  /** the properties box. Full: at the top of the side column (before `side`). Lite: the "Status"
   * row is the header badge, rows marked `inline` (or the first four) are under the title, and
   * the rest go into the closed "Details" section */
  properties?: PropertiesPanelProps;
  /** Lite: the one main action of the header (default: `actions`) */
  liteActions?: ReactNode;
  /** Lite: more "…" menu items, first in the menu (actions that are buttons in Full) */
  liteMoreItems?: MenuItem[];
  /** Lite: the status badge of the header when `properties` has no "Status" row (default: `badges`) */
  status?: ReactNode;
  /** turn off parts you do not want */
  showReactions?: boolean;
  showFollow?: boolean;
  showAttachments?: boolean;
  showLinks?: boolean;
  showDiscussions?: boolean;
  showComments?: boolean;
};

/**
 * Standard layout for every entity page. "Cairn Lite" (useLite, on by default) gets a calm layout
 * (LiteShell, below); Full keeps this one:
 *   header (breadcrumbs, title, badges; Follow, Share (L), your `actions`, then one "…" menu with
 *           Add to presentation (P), Create a GitHub issue (K) and your `moreItems`)
 *   main column | side column (collapsible, SPEC-V2 U.1): your `side`, v2 slots ("Open file" (S), story chapter (M),
 *                 GitHub chips (K)), attachments, links/backlinks, "Discussions about this"
 *   comments below the main column.
 */
export function EntityPageShell(props: EntityPageShellProps) {
  const [lite] = useLite();
  return lite ? <LiteShell {...props} /> : <FullShell {...props} />;
}

function FullShell({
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
  showReactions = true,
  showFollow = true,
  showAttachments = true,
  showLinks = true,
  showDiscussions = true,
  showComments = true,
}: EntityPageShellProps) {
  const target = { projectSlug, targetType, targetId };
  // opened from the Story (level 3 -> 4): keep the zoom path "Story › stage › chapter" as the breadcrumb
  const location = useLocation();
  const storyTrail = storyTrailOf(location.state);
  const deck = useAddToDeckAction(target);
  const github = useGitHubIssueAction(target);
  const shellItems = [deck.item, github.item].filter((x): x is MenuItem => x !== null);
  const pageItems = (moreItems ?? []).filter((x, i, all) => !("divider" in x) || (i > 0 && i < all.length - 1));
  const menu: MenuItem[] = [...shellItems, ...(shellItems.length > 0 && pageItems.length > 0 && !("divider" in pageItems[0]) ? [{ divider: true as const }] : []), ...pageItems];
  return (
    <div>
      <PageHeader
        breadcrumbs={storyTrail ?? breadcrumbs}
        title={title}
        badges={badges}
        description={subtitle}
        actions={
          <>
            {showFollow && <FollowButton {...target} />}
            <ShareButton {...target} />
            {actions}
            {menu.length > 0 && (
              <Menu
                label="More actions"
                trigger={
                  <span className={buttonClass("secondary", "md", "px-2.5")}>
                    <MoreHorizontal size={16} aria-hidden />
                  </span>
                }
                items={menu}
              />
            )}
            {deck.modal}
            {github.modal}
          </>
        }
      />
      <SideColumnLayout
        storageKey={COLLAPSE_KEYS.entitySide}
        label="details"
        sideClassName="lg:border-l lg:border-line lg:pl-6"
        main={
          <>
            {children}
            {showReactions && <Reactions {...target} />}
            {showComments && (
              <div className="border-t border-line pt-6">
                <CommentsPanel {...target} />
              </div>
            )}
          </>
        }
        side={
          <>
            {properties && <PropertiesPanel {...properties} />}
            {side}
            <OpenFileLink {...target} />
            <ChapterChip {...target} />
            <GitHubChips {...target} />
            {showAttachments && <AttachmentUploader {...target} />}
            {showLinks && <LinksPanel {...target} />}
            {showDiscussions && <DiscussionsAbout {...target} />}
          </>
        }
      />
    </div>
  );
}

/**
 * Cairn Lite (design: Linear / Notion / Basecamp): one column, no side column.
 *   header: breadcrumbs, title, status badge + one meta line, the one main action and one "…"
 *           menu (page actions, Follow, Share, Add to presentation, GitHub issue, Attachments,
 *           Links and backlinks, Open file, then the danger items)
 *   the most useful properties under the title; the rest in a closed "Details" section
 *   the page content (its DocumentView shows the notes in the margin)
 *   a "Notes" list only when no DocumentView lists the page notes (nothing disappears)
 * No reactions row, no "Discussions about this" box, no comments thread at the bottom.
 */
function LiteShell({
  projectSlug,
  targetType,
  targetId,
  title,
  subtitle,
  status,
  badges,
  actions,
  liteActions,
  moreItems,
  liteMoreItems,
  breadcrumbs,
  children,
  side,
  properties,
  showAttachments = true,
  showLinks = true,
  showDiscussions = true,
  showComments = true,
}: EntityPageShellProps) {
  const target = { projectSlug, targetType, targetId };
  const location = useLocation();
  const storyTrail = storyTrailOf(location.state);
  const crumbs = storyTrail ?? breadcrumbs;
  const isGuest = useIsGuest(projectSlug);
  const file = useFileOfEntity(projectSlug, isGuest ? "" : targetType, isGuest ? "" : targetId);
  const follow = useFollowAction(target);
  const share = useShareAction(target);
  const deck = useAddToDeckAction(target);
  const github = useGitHubIssueAction(target);
  const [panel, setPanel] = useState<"" | "attachments" | "links">("");
  const hasPageNotes = useHasPageNotes(marginKey(projectSlug, targetType, targetId));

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
  const shellItems: MenuItem[] = [
    follow,
    share.item,
    deck.item,
    github.item,
    showAttachments ? { label: "Attachments", icon: <Paperclip size={14} aria-hidden />, onClick: () => setPanel("attachments") } : null,
    showLinks || showDiscussions ? { label: "Links and backlinks", icon: <Link2 size={14} aria-hidden />, onClick: () => setPanel("links") } : null,
    file.data?.path ? { label: "Open file", icon: <FileCode2 size={14} aria-hidden />, to: fileUrl(projectSlug, file.data.path) } : null,
  ].filter((x): x is MenuItem => x !== null);
  const groups = [(liteMoreItems ?? []).filter((x) => !("divider" in x)), own, shellItems, danger].filter((g) => g.length > 0);
  const menu: MenuItem[] = groups.flatMap((g, i) => (i > 0 ? [{ divider: true as const }, ...g] : g));
  const fileNote = !!file.data?.problem || Object.values(file.data?.extra ?? {}).some((v) => v !== null && v !== undefined && v !== "");
  const hasDetails = detailRows.length > 0 || !!properties?.footer || !!side || fileNote;

  return (
    <div className="mx-auto max-w-5xl">
      <header className="mb-8">
        {crumbs && crumbs.length > 0 && (
          <nav className="mb-3 flex flex-wrap items-center gap-1 text-xs text-muted" aria-label="Breadcrumb">
            {crumbs.map((c, i) => (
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
            {(statusRow || status || badges || subtitle) && (
              <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted">
                {statusRow ? (
                  <span className="inline-flex items-center">
                    <PropertyValue row={statusRow} canEdit={canEdit} />
                  </span>
                ) : (
                  // pages without a Lite status keep their Full badges (status first)
                  (status ?? badges)
                )}
                {subtitle && <span className="min-w-0">{subtitle}</span>}
              </div>
            )}
          </div>
          <div className="flex max-w-full shrink-0 flex-wrap items-center gap-2">
            {liteActions ?? actions}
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
        {inlineRows.length > 0 && <PropertiesPanel className="mt-4 max-w-md" variant="list" title="Properties" rows={inlineRows} canEdit={canEdit} saving={properties?.saving} />}
        {hasDetails && (
          <details className="group mt-2">
            <summary className="inline-flex cursor-pointer list-none items-center gap-1 rounded-control py-1 pr-1.5 text-sm text-muted select-none hover:text-fg [&::-webkit-details-marker]:hidden">
              <ChevronRight size={14} className="transition-transform group-open:rotate-90" aria-hidden />
              Details
            </summary>
            <div className="mt-2 max-w-md space-y-5 pb-2 pl-5">
              {(detailRows.length > 0 || properties?.footer) && <PropertiesPanel variant="list" title="More properties" rows={detailRows} canEdit={canEdit} footer={properties?.footer} />}
              {side}
              {/* Lite hides the Story: no chapter here; the file path is under "…" > Open file */}
              <GitHubChips {...target} />
              {fileNote && <OpenFileLink {...target} showPath={false} />}
            </div>
          </details>
        )}
      </header>
      <div className="space-y-6">{children}</div>
      {showComments && !hasPageNotes && (
        <div className="mt-10">
          <EntityNotes {...target} />
        </div>
      )}
      {share.modal}
      {deck.modal}
      {github.modal}
      <Modal open={panel === "attachments"} onClose={() => setPanel("")} title="Attachments">
        <AttachmentUploader {...target} />
      </Modal>
      <Modal open={panel === "links"} onClose={() => setPanel("")} title="Links and backlinks">
        <div className="space-y-6">
          {showLinks && <LinksPanel {...target} />}
          {showDiscussions && <DiscussionsAbout {...target} />}
        </div>
      </Modal>
    </div>
  );
}

/** A property with no value (and an empty edit value): Lite shows it only in "Details". */
function isEmptyRow(r: NonNullable<EntityPageShellProps["properties"]>["rows"][number]): boolean {
  const v = r.value;
  if (v !== undefined && v !== null && v !== "" && v !== false) return false;
  return !r.edit || r.edit.value === "";
}

/** A labeled row for the side column: <SideProp label="Status"><StatusBadge …/></SideProp> */
export function SideProp({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-3 py-1 text-sm">
      <span className="shrink-0 text-muted">{label}</span>
      <span className="min-w-0 text-right">{children}</span>
    </div>
  );
}

/** The story zoom path from the link state (set by the Story page), or null. */
function storyTrailOf(state: unknown): Crumb[] | null {
  const trail = state && typeof state === "object" ? (state as { storyTrail?: unknown }).storyTrail : null;
  if (!Array.isArray(trail) || trail.length === 0) return null;
  const ok = trail.every((c) => c && typeof c === "object" && typeof (c as Crumb).label === "string" && typeof (c as Crumb).to === "string");
  return ok ? (trail as Crumb[]) : null;
}
