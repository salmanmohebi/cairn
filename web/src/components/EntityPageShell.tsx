import type { ReactNode } from "react";
import { DiscussionsAbout } from "@/pages/talk/DiscussionsAbout";
import { AttachmentUploader } from "./AttachmentUploader";
import { CommentsPanel } from "./CommentsPanel";
import { FollowButton } from "./FollowButton";
import { LinksPanel } from "./LinksPanel";
import { PageHeader, type Crumb } from "./PageHeader";
import { Reactions } from "./Reactions";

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
  /** buttons on the right of the header (Edit, Delete, …) */
  actions?: ReactNode;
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
 *   header (breadcrumbs, title, badges, actions)
 *   main column | side column: Follow, Reactions, your `side`, attachments, links/backlinks,
 *                 "Discussions about this"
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
  return (
    <div>
      <PageHeader
        breadcrumbs={breadcrumbs}
        title={title}
        badges={badges}
        description={subtitle}
        actions={
          (actions || showFollow) && (
            <>
              {showFollow && <FollowButton {...target} />}
              {actions}
            </>
          )
        }
      />
      <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_18rem]">
        <div className="min-w-0 space-y-6">
          {children}
          {showReactions && <Reactions {...target} />}
          {showComments && (
            <div className="border-t border-line pt-6">
              <CommentsPanel {...target} />
            </div>
          )}
        </div>
        <aside className="min-w-0 space-y-6 lg:border-l lg:border-line lg:pl-6">
          {side}
          {showAttachments && <AttachmentUploader {...target} />}
          {showLinks && <LinksPanel {...target} />}
          {showDiscussions && <DiscussionsAbout {...target} />}
        </aside>
      </div>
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
