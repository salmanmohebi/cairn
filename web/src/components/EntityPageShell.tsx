import { MoreHorizontal } from "lucide-react";
import type { ReactNode } from "react";
import { useLocation } from "react-router";
import { OpenFileLink } from "@/pages/files/OpenFileLink";
import { DiscussionsAbout } from "@/pages/talk/DiscussionsAbout";
import { AttachmentUploader } from "./AttachmentUploader";
import { CommentsPanel } from "./CommentsPanel";
import { FollowButton } from "./FollowButton";
import { LinksPanel } from "./LinksPanel";
import { PageHeader, type Crumb } from "./PageHeader";
import { Reactions } from "./Reactions";
import { COLLAPSE_KEYS } from "./collapse";
import { SideColumnLayout } from "./SideColumn";
import { buttonClass } from "./Button";
import { Menu, type MenuItem } from "./Menu";
import { useAddToDeckAction } from "./slots/AddToDeckButton";
import { ChapterChip } from "./slots/ChapterChip";
import { GitHubChips } from "./slots/GitHubChips";
import { useGitHubIssueAction } from "./slots/GitHubIssueButton";
import { ShareButton } from "./slots/ShareButton";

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
  /** extra content at the top of the side column (properties, metadata) */
  side?: ReactNode;
  /** turn off parts you do not want */
  showReactions?: boolean;
  showFollow?: boolean;
  showAttachments?: boolean;
  showLinks?: boolean;
  showDiscussions?: boolean;
  showComments?: boolean;
};

/**
 * Standard layout for every entity page:
 *   header (breadcrumbs, title, badges; Follow, Share (L), your `actions`, then one "…" menu with
 *           Add to presentation (P), Create a GitHub issue (K) and your `moreItems`)
 *   main column | side column (collapsible, SPEC-V2 U.1): your `side`, v2 slots ("Open file" (S), story chapter (M),
 *                 GitHub chips (K)), attachments, links/backlinks, "Discussions about this"
 *   comments below the main column.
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
