/**
 * Layout for pages that are a document first (docs, meeting notes): the header, then the
 * document view over the full width (outline | page | margin comments), then the usual entity
 * parts (reactions, comments on the whole page, side details, links, attachments, v2 slots).
 * EntityPageShell puts a side column next to the text, which leaves too little room for a page
 * with margin comments.
 *
 * Cairn Lite: the Lite EntityPageShell (one column, one main action and one "…" menu, details
 * in a closed section, notes in the document's margin).
 */
import type { ReactNode } from "react";
import { AttachmentUploader, CommentsPanel, EntityPageShell, FollowButton, LinksPanel, PageHeader, Reactions, type Crumb, type MenuItem } from "@/components";
import { useLite } from "@/layout/lite";
import { COLLAPSE_KEYS } from "@/components/collapse";
import { SideColumnLayout } from "@/components/SideColumn";
import { ChapterChip } from "@/components/slots/ChapterChip";
import { GitHubChips } from "@/components/slots/GitHubChips";
import { GitHubIssueButton } from "@/components/slots/GitHubIssueButton";
import { ShareButton } from "@/components/slots/ShareButton";
import { OpenFileLink } from "@/pages/files/OpenFileLink";
import { DiscussionsAbout } from "@/pages/talk/DiscussionsAbout";

export type DocShellProps = {
  projectSlug: string;
  targetType: string;
  targetId: string;
  title: ReactNode;
  subtitle?: ReactNode;
  badges?: ReactNode;
  actions?: ReactNode;
  breadcrumbs?: Crumb[];
  /** the document (usually tabs + DocumentView) */
  children: ReactNode;
  /** extra content under the document, before the comments (cards, lists) */
  below?: ReactNode;
  /** details at the top of the side column */
  side?: ReactNode;
  /** Cairn Lite: the one main action (default: `actions`) and the items of the "…" menu */
  liteActions?: ReactNode;
  liteMoreItems?: MenuItem[];
};

export function DocShell({ projectSlug, targetType, targetId, title, subtitle, badges, actions, breadcrumbs, children, below, side, liteActions, liteMoreItems }: DocShellProps) {
  const target = { projectSlug, targetType, targetId };
  const [lite] = useLite();
  if (lite)
    return (
      <EntityPageShell {...target} title={title} subtitle={subtitle} breadcrumbs={breadcrumbs} actions={liteActions ?? actions} moreItems={liteMoreItems} side={side}>
        {children}
        {below}
      </EntityPageShell>
    );
  return (
    <div>
      <PageHeader
        breadcrumbs={breadcrumbs}
        title={title}
        badges={badges}
        description={subtitle}
        actions={
          <>
            <FollowButton {...target} />
            <ShareButton {...target} />
            <GitHubIssueButton {...target} />
            {actions}
          </>
        }
      />
      <div className="space-y-4">
        {children}
        {/* reactions sit right under the main body, like on every entity page (B5) */}
        <Reactions {...target} />
      </div>
      <SideColumnLayout
        storageKey={COLLAPSE_KEYS.entitySide}
        label="details"
        className="mt-8 border-t border-line pt-6"
        sideClassName="lg:border-l lg:border-line lg:pl-6"
        main={
          <>
            {below}
            <CommentsPanel {...target} title="Comments on the whole page" anchored={false} />
          </>
        }
        side={
          <>
            {side}
            <OpenFileLink {...target} />
            <ChapterChip {...target} />
            <GitHubChips {...target} />
            <AttachmentUploader {...target} />
            <LinksPanel {...target} />
            <DiscussionsAbout {...target} />
          </>
        }
      />
    </div>
  );
}
