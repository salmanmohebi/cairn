/** Home: the project landing page, a feed of what is new (module J). Cairn Lite: LiteHome. */
import clsx from "clsx";
import { ArrowUp, Newspaper } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router";
import { ApiError } from "@/api/client";
import { useProject, useProjectSlug } from "@/api/core";
import { FEED_TYPES, useFeed, useFeedLive, type FeedType } from "@/api/talk";
import { ButtonLink, Button } from "@/components/Button";
import { COLLAPSE_KEYS } from "@/components/collapse";
import { SideColumnLayout } from "@/components/SideColumn";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBox } from "@/components/ErrorBox";
import { FollowButton } from "@/components/FollowButton";
import { PageHeader } from "@/components/PageHeader";
import { Select } from "@/components/Select";
import { PageSpinner } from "@/components/Spinner";
import { useLite } from "@/layout/lite";
import { useTalkPerms } from "@/pages/talk/shared";
import { Composer } from "./Composer";
import { FEED_META, FeedCard } from "./FeedCard";
import { markHomeSeen, useHomeSummary } from "./homeSummary";
import { ActiveDiscussions, ChecklistCard, EmptyHomeActions, NeedsYouCard, NewMemberBanner, SinceCard, StartHereCard } from "./HomeSide";
import LiteHome from "./LiteHome";

export default function HomeFeedPage() {
  const [lite] = useLite();
  return lite ? <LiteHome /> : <FullHome />;
}

function FullHome() {
  const slug = useProjectSlug();
  const { data: project, error: projectError } = useProject(slug);
  const perms = useTalkPerms(slug);
  const [params, setParams] = useSearchParams();
  const show = (params.get("show") ?? "").split(",").filter((t): t is FeedType => (FEED_TYPES as readonly string[]).includes(t));
  const who = params.get("who") ?? "";
  const feedParams = { types: show.length ? show.join(",") : undefined, actor_kind: who || undefined };
  const feed = useFeed(slug, feedParams);
  const { newCount, showNew } = useFeedLive(slug, feedParams);
  const sentinel = useRef<HTMLDivElement>(null);
  const summary = useHomeSummary(slug);
  // remember this visit once the summary is shown ("Since your last visit" next time)
  const summaryLoaded = summary.data !== undefined;
  const isMember = !!summary.data?.member;
  useEffect(() => {
    if (summaryLoaded && isMember) void markHomeSeen(slug);
  }, [slug, summaryLoaded, isMember]);
  // the "New here?" banner stays for this page view, even after the summary reloads
  const [newMember, setNewMember] = useState(false);
  useEffect(() => {
    if (summary.data?.new_member) setNewMember(true);
  }, [summary.data?.new_member]);

  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };
  const toggleType = (t: FeedType) => {
    const next = show.includes(t) ? show.filter((x) => x !== t) : [...show, t];
    setParam("show", next.join(","));
  };

  // load the next page when the bottom comes into view
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = feed;
  useEffect(() => {
    const el = sentinel.current;
    if (!el || !hasNextPage || typeof IntersectionObserver === "undefined") return;
    const io = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting) && !isFetchingNextPage) void fetchNextPage();
    }, { rootMargin: "400px" });
    io.observe(el);
    return () => io.disconnect();
  }, [hasNextPage, isFetchingNextPage, fetchNextPage]);

  if (projectError instanceof ApiError && projectError.status === 404) return <ErrorBox error={projectError} />;

  const items = feed.data?.pages.flatMap((p) => p.items) ?? [];
  const filtered = show.length > 0 || !!who;

  return (
    <div>
      <PageHeader
        title={project?.name ?? "Home"}
        description={project?.description || "What is new in this project: ideas, results, discussions and more."}
        actions={
          <FollowButton projectSlug={slug} />
        }
      />
      {newMember && (
        <div className="mb-4">
          <NewMemberBanner hasStartHere={!!project?.start_here} />
        </div>
      )}
      <SideColumnLayout
        storageKey={COLLAPSE_KEYS.homeSide}
        label="summary"
        gap="gap-6"
        mainSpace="space-y-4"
        sideSpace="space-y-4"
        main={
        <>
          {summary.data && (summary.data.checklist.show || summary.data.needs_you.total > 0) && (
            <div className="space-y-4 lg:hidden">
              <ChecklistCard slug={slug} checklist={summary.data.checklist} />
              <NeedsYouCard slug={slug} needs={summary.data.needs_you} />
            </div>
          )}
          {(perms.canTalk || perms.isEditor) && <Composer slug={slug} canEdit={perms.isEditor} canTalk={perms.canTalk} />}

          <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
            <div className="-mx-1 flex flex-1 gap-1.5 overflow-x-auto px-1 pb-1 sm:flex-wrap sm:overflow-visible sm:pb-0" role="group" aria-label="Show">
              <Chip active={show.length === 0} onClick={() => setParam("show", "")}>
                All
              </Chip>
              {FEED_TYPES.map((t) => {
                const M = FEED_META[t];
                return (
                  <Chip key={t} active={show.includes(t)} onClick={() => toggleType(t)}>
                    <M.icon size={13} aria-hidden /> {M.label}
                  </Chip>
                );
              })}
            </div>
            <Select
              aria-label="Who"
              value={who}
              onChange={(e) => setParam("who", e.target.value)}
              options={[
                { value: "", label: "People and agents" },
                { value: "person", label: "Only people" },
                { value: "agent", label: "Only agents" },
              ]}
              className="h-8 text-xs sm:w-44"
            />
          </div>

          {feed.isLoading ? (
            <PageSpinner />
          ) : feed.error ? (
            <ErrorBox error={feed.error} />
          ) : items.length === 0 && !filtered && (perms.canTalk || perms.isEditor) ? (
            <EmptyHomeActions slug={slug} canEdit={perms.isEditor} canTalk={perms.canTalk} />
          ) : items.length === 0 ? (
            <EmptyState
              icon={<Newspaper />}
              title={filtered ? "Nothing matches these filters" : "Nothing here yet"}
              action={
                filtered ? (
                  <Button onClick={() => setParams(new URLSearchParams(), { replace: true })}>Show everything</Button>
                ) : (
                  <ButtonLink to={`/p/${slug}/story`}>See the story</ButtonLink>
                )
              }
            >
              {filtered ? "Try other filters." : "When the team shares results, ideas and discussions, they show up here."}
            </EmptyState>
          ) : (
            <div className="space-y-3">
              {newCount > 0 && (
                <div className="sticky top-16 z-10 flex justify-center">
                  <button
                    type="button"
                    onClick={() => void showNew()}
                    className="inline-flex items-center gap-1.5 rounded-full bg-accent px-3 py-1.5 text-xs font-medium text-accent-fg shadow-md hover:bg-accent-hover"
                  >
                    <ArrowUp size={13} aria-hidden />
                    {newCount === 1 ? "1 new item" : `${newCount} new items`}
                  </button>
                </div>
              )}
              {items.map((item) => (
                <FeedCard key={item.key} slug={slug} item={item} canTalk={perms.canTalk} />
              ))}
              <div ref={sentinel} />
              {feed.hasNextPage ? (
                <div className="text-center">
                  <Button size="sm" onClick={() => void feed.fetchNextPage()} loading={feed.isFetchingNextPage}>
                    Load more
                  </Button>
                </div>
              ) : (
                <p className="py-2 text-center text-xs text-muted">You reached the start of the project.</p>
              )}
            </div>
          )}
        </>
        }
        side={
          <>
            {/* on phones these two are at the top of the feed instead (the feed is long) */}
            {summary.data && (
              <div className="hidden space-y-4 lg:block">
                <ChecklistCard slug={slug} checklist={summary.data.checklist} />
                <NeedsYouCard slug={slug} needs={summary.data.needs_you} />
              </div>
            )}
            {summary.data?.since && <SinceCard slug={slug} since={summary.data.since} />}
            {project?.start_here && (
              <StartHereCard
                key={summaryLoaded ? "ready" : "loading"}
                slug={slug}
                text={project.start_here}
                // open on the first visit (and when the summary is not known); folded later
                defaultOpen={!summary.data || summary.data.last_seen_at === null}
                canEdit={!!project.can_write}
              />
            )}
            <ActiveDiscussions slug={slug} />
          </>
        }
      />
    </div>
  );
}

function Chip({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={clsx(
        "inline-flex h-7 shrink-0 items-center gap-1 rounded-full border px-2.5 text-xs font-medium whitespace-nowrap transition-colors",
        active ? "border-accent/40 bg-accent-soft text-fg" : "border-line bg-surface text-muted hover:bg-subtle hover:text-fg",
      )}
    >
      {children}
    </button>
  );
}
