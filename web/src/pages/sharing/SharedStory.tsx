/**
 * The story of a project in a share link (/s/:token with the Story part, module L + M).
 * Same zoom as the member Story page: the path of stages, then the chapters of one stage
 * (?stage=), then the items of one chapter or group (?group=). Items that are not part of the
 * link show only as a count ("N private items"). Read only.
 */
import clsx from "clsx";
import { ChevronLeft, ChevronRight, Lock } from "lucide-react";
import { Link, useSearchParams } from "react-router";
import { useShareStory, useShareStoryGroup, useShareStoryStage } from "@/api/sharing";
import { STAGE_STATUS_LABEL, countsLine, type StoryGroup, type StoryItem } from "@/api/story";
import { Badge, EmptyState, ErrorBox, PageSpinner, Spinner, StatusBadge } from "@/components";
import { StoryPath, dateRange, stageLabel } from "@/pages/story/StoryPath";

export function SharedStory({ token, shareKey }: { token: string; shareKey: string }) {
  const [params, setParams] = useSearchParams();
  const stage = params.get("stage");
  const group = params.get("group");
  const story = useShareStory(token, shareKey, true);

  const open = (next: { stage?: string | null; group?: string | null }) => {
    const p = new URLSearchParams();
    if (next.stage) p.set("stage", next.stage);
    if (next.group) p.set("group", next.group);
    setParams(p);
  };

  if (story.isLoading) return <PageSpinner />;
  if (!story.data) return <ErrorBox error={story.error} />;
  if (story.data.stages.length === 0 || story.data.counts.total === 0) {
    return (
      <EmptyState icon={<ChevronRight />} title="No story yet">
        The project has no chapters or items in its story yet.
      </EmptyState>
    );
  }
  return (
    <section aria-label="Story" className="min-w-0 space-y-6">
      <div>
        <h2 className="mb-1 text-lg font-semibold text-fg">The path</h2>
        <p className="mb-4 text-sm text-muted">The stages of the project. Pick a stage to see its chapters, then a chapter to see its items.</p>
        <StoryPath story={story.data} selected={stage} onSelect={(s) => open({ stage: s === stage ? null : s })} />
      </div>
      {group ? (
        <GroupItems token={token} shareKey={shareKey} groupKey={group} onBack={() => open({ stage })} />
      ) : stage ? (
        <StageChapters token={token} shareKey={shareKey} stage={stage} onOpen={(key) => open({ stage, group: key })} />
      ) : null}
    </section>
  );
}

function StageChapters({ token, shareKey, stage, onOpen }: { token: string; shareKey: string; stage: string; onOpen: (key: string) => void }) {
  const { data, isLoading, error, isFetching } = useShareStoryStage(token, shareKey, stage);
  if (isLoading) return <PageSpinner />;
  if (!data) return <ErrorBox error={error} />;
  const groups = [...data.chapters, ...data.unsorted];
  return (
    <div>
      <div className="mb-3 flex flex-wrap items-baseline gap-2">
        <h3 className="text-base font-semibold text-fg">{stageLabel(data.stage.stage)}</h3>
        <Badge>{STAGE_STATUS_LABEL[data.stage.status] ?? data.stage.status}</Badge>
        {isFetching && <Spinner size={12} label="Loading" />}
      </div>
      {data.stage.abstract && <p className="mb-4 text-sm text-fg">{data.stage.abstract}</p>}
      {groups.length === 0 ? (
        <p className="text-sm text-muted">Nothing in this stage yet.</p>
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2">
          {groups.map((g) => (
            <li key={g.key}>
              <GroupCard g={g} onOpen={() => onOpen(g.key)} />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function GroupCard({ g, onOpen }: { g: StoryGroup; onOpen: () => void }) {
  const chapter = g.kind === "chapter";
  const when = dateRange(g.start_date, g.end_date);
  return (
    <button
      type="button"
      onClick={onOpen}
      className={clsx(
        "h-full w-full rounded-lg border p-4 text-left transition-colors hover:border-accent focus-visible:border-accent",
        chapter ? "border-line bg-surface shadow-xs" : "border-dashed border-line",
      )}
    >
      <p className="text-xs text-muted">{chapter ? `Chapter ${g.number ?? ""}` : "Not in a chapter"}</p>
      <p className="mt-0.5 font-medium text-fg">{g.title}</p>
      {g.abstract && <p className="mt-1 line-clamp-3 text-sm text-muted">{g.abstract}</p>}
      <p className="mt-2 text-xs text-muted">{[countsLine(g.counts), when].filter(Boolean).join(" · ")}</p>
    </button>
  );
}

function GroupItems({ token, shareKey, groupKey, onBack }: { token: string; shareKey: string; groupKey: string; onBack: () => void }) {
  const { data, isLoading, error } = useShareStoryGroup(token, shareKey, groupKey);
  if (isLoading) return <PageSpinner />;
  if (!data) return <ErrorBox error={error} />;
  const g = data.group;
  return (
    <div>
      <button type="button" onClick={onBack} className="mb-3 inline-flex items-center gap-1 text-sm text-accent hover:underline">
        <ChevronLeft size={15} /> Back to the stage
      </button>
      <h3 className="text-base font-semibold text-fg">{g.kind === "chapter" ? `Chapter ${g.number ?? ""}: ${g.title}` : g.title}</h3>
      {g.abstract && <p className="mt-1 text-sm text-muted">{g.abstract}</p>}
      {data.items.length === 0 && data.hidden === 0 ? (
        <p className="mt-4 text-sm text-muted">No items yet.</p>
      ) : (
        <ul className="mt-4 divide-y divide-line rounded-lg border border-line bg-surface">
          {data.items.map((it) => (
            <ItemRow key={`${it.type}:${it.id}`} item={it} />
          ))}
          {data.hidden > 0 && (
            <li className="flex items-center gap-2 px-4 py-2.5 text-sm text-muted">
              <Lock size={13} aria-hidden />
              {data.hidden === 1 ? "1 private item" : `${data.hidden} private items`} (not part of this link)
            </li>
          )}
        </ul>
      )}
    </div>
  );
}

function ItemRow({ item }: { item: StoryItem }) {
  return (
    <li className="flex flex-wrap items-baseline gap-x-2 gap-y-1 px-4 py-2.5">
      <span className="w-20 shrink-0 text-xs text-muted">{item.type === "finding" ? "result" : item.type}</span>
      <Link to={item.url} className={clsx("min-w-0 flex-1 truncate text-sm hover:text-accent", item.key ? "font-medium text-fg" : "text-fg")}>
        {item.title}
      </Link>
      {item.status && <StatusBadge status={item.status} />}
      <span className="shrink-0 text-xs text-muted">{item.day}</span>
    </li>
  );
}
