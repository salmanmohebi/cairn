/** Ideas: cards or list, sort by score/new/status, filter by status, tag and owner (module I). */
import clsx from "clsx";
import { GitBranch, LayoutGrid, Lightbulb, List, MessageSquare, Microscope, Plus, Search, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { useCanContribute, useCanWrite, useMe, useProjectSlug } from "@/api/core";
import { IDEA_STATUSES, IDEA_STATUS_LABELS, useIdeaStats, useIdeas, type Idea, type IdeaSort } from "@/api/ideas";
import { ActorBadge, Button, EmptyState, ErrorBox, Input, PageHeader, Select, Spinner, StatusBadge, Table, TimeAgo, type Column } from "@/components";
import { EffortBadge, NewIdeaModal, RiskBadge, TagChips, ThinkTabs, useOwnerOptions, VoteControl } from "./shared";

const SORTS: { value: IdeaSort; label: string }[] = [
  { value: "score", label: "Top voted" },
  { value: "new", label: "Newest" },
  { value: "status", label: "Status" },
  { value: "updated", label: "Recently changed" },
  { value: "title", label: "Title" },
];

type View = "cards" | "list";

function readView(): View {
  try {
    return localStorage.getItem("cairn:ideas:view") === "list" ? "list" : "cards";
  } catch {
    return "cards";
  }
}

export default function IdeasPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const canVote = useCanContribute(slug);
  const navigate = useNavigate();
  const { data: me } = useMe();
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const tag = params.get("tag") ?? "";
  const owner = params.get("owner") ?? "";
  const sort = (params.get("sort") as IdeaSort) || "score";
  const qParam = params.get("q") ?? "";
  const [q, setQ] = useState(qParam);
  const [view, setViewState] = useState<View>(readView);
  const [creating, setCreating] = useState(false);

  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };
  // debounce the search box into the URL
  useEffect(() => {
    if (q === qParam) return;
    const t = setTimeout(() => setParam("q", q.trim()), 250);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [q]);

  const setView = (v: View) => {
    setViewState(v);
    try {
      localStorage.setItem("cairn:ideas:view", v);
    } catch {
      /* private mode */
    }
  };

  const { data, isLoading, error, isFetching } = useIdeas(slug, { status, tag, owner, sort, q: qParam || undefined, parent: undefined });
  const { data: stats } = useIdeaStats(slug);
  const owners = useOwnerOptions(slug);
  const filtered = !!(status || tag || owner || qParam);
  const ideas = data?.items ?? [];

  const toggleStatus = (s: string) => {
    const cur = status ? status.split(",") : [];
    const next = cur.includes(s) ? cur.filter((x) => x !== s) : [...cur, s];
    setParam("status", next.join(","));
  };

  return (
    <div>
      <ThinkTabs slug={slug} active="ideas" />
      <PageHeader
        title="Ideas"
        description="Write ideas down early. Vote, discuss, then test the best ones with a task or a run."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
              New idea
            </Button>
          )
        }
      />

      {/* status chips */}
      <div className="-mx-1 mb-3 flex gap-1 overflow-x-auto px-1 pb-1">
        {IDEA_STATUSES.map((s) => {
          const active = status.split(",").includes(s);
          const n = stats?.by_status[s] ?? 0;
          return (
            <button
              key={s}
              type="button"
              onClick={() => toggleStatus(s)}
              aria-pressed={active}
              className={clsx(
                "inline-flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1 text-xs transition-colors",
                active ? "border-accent bg-accent-soft font-medium text-accent" : "border-line bg-surface text-muted hover:text-fg",
              )}
            >
              {IDEA_STATUS_LABELS[s]}
              <span className="tabular-nums opacity-70">{n}</span>
            </button>
          );
        })}
      </div>

      {/* filters */}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <div className="relative min-w-0 flex-1 basis-56">
          <Search size={15} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted" />
          <Input aria-label="Search ideas" placeholder="Search ideas…" value={q} onChange={(e) => setQ(e.target.value)} className="pl-8" />
        </div>
        <div className="grid w-full grid-cols-2 gap-2 sm:flex sm:w-auto">
          <Select
            aria-label="Tag"
            className="sm:w-36"
            placeholder="Any tag"
            options={(stats?.tags ?? []).map((t) => ({ value: t.tag, label: `#${t.tag} (${t.count})` }))}
            value={tag}
            onChange={(e) => setParam("tag", e.target.value)}
          />
          <Select
            aria-label="Owner"
            className="sm:w-36"
            placeholder="Any owner"
            options={[...(me?.user ? [{ value: "me", label: "Me" }] : []), { value: "none", label: "No owner" }, ...owners.filter((o) => o.value !== me?.user?.id)]}
            value={owner}
            onChange={(e) => setParam("owner", e.target.value)}
          />
          <Select aria-label="Sort" className="col-span-2 sm:col-span-1 sm:w-40" options={SORTS} value={sort} onChange={(e) => setParam("sort", e.target.value === "score" ? "" : e.target.value)} />
        </div>
        <div className="inline-flex rounded-md border border-line bg-surface p-0.5" role="group" aria-label="View">
          {(
            [
              ["cards", LayoutGrid, "Cards"],
              ["list", List, "List"],
            ] as const
          ).map(([v, Icon, label]) => (
            <button
              key={v}
              type="button"
              onClick={() => setView(v)}
              aria-pressed={view === v}
              title={label}
              className={clsx("flex h-7 w-8 items-center justify-center rounded", view === v ? "bg-subtle text-fg" : "text-muted hover:text-fg")}
            >
              <Icon size={15} />
              <span className="sr-only">{label}</span>
            </button>
          ))}
        </div>
        {filtered && (
          <Button
            variant="ghost"
            size="sm"
            icon={<X size={13} />}
            onClick={() => {
              setQ("");
              setParams(new URLSearchParams(sort !== "score" ? { sort } : {}), { replace: true });
            }}
          >
            Clear filters
          </Button>
        )}
        {isFetching && !isLoading && <Spinner size={14} className="text-muted" />}
      </div>

      {error ? (
        <ErrorBox error={error} />
      ) : isLoading ? (
        <div className="flex justify-center py-16">
          <Spinner label="Loading ideas…" />
        </div>
      ) : ideas.length === 0 ? (
        filtered ? (
          <EmptyState icon={<Search />} title="No ideas match these filters">
            Try another status or tag, or clear the filters.
          </EmptyState>
        ) : (
          <EmptyState
            icon={<Lightbulb />}
            title="No ideas yet"
            action={
              canWrite && (
                <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
                  Add the first idea
                </Button>
              )
            }
          >
            Ideas are cheap to write and easy to drop. Add one, or start a brainstorm board and promote the best notes.
          </EmptyState>
        )
      ) : view === "cards" ? (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {ideas.map((i) => (
            <IdeaCard key={i.id} slug={slug} idea={i} canVote={canVote} activeTag={tag} onTag={(t) => setParam("tag", t === tag ? "" : t)} />
          ))}
        </div>
      ) : (
        <IdeaTable slug={slug} ideas={ideas} canVote={canVote} onOpen={(i) => navigate(`/p/${slug}/ideas/${i.number}`)} />
      )}
      {data && data.total > ideas.length && <p className="mt-4 text-center text-xs text-muted">Showing {ideas.length} of {data.total} ideas. Use filters to narrow down.</p>}

      <NewIdeaModal slug={slug} open={creating} onClose={() => setCreating(false)} onCreated={(i) => navigate(`/p/${slug}/ideas/${i.number}`)} />
    </div>
  );
}

function Counts({ idea }: { idea: Idea }) {
  return (
    <span className="inline-flex items-center gap-3 text-xs text-muted">
      {idea.comment_count > 0 && (
        <span className="inline-flex items-center gap-1" title="Comments">
          <MessageSquare size={12} /> {idea.comment_count}
        </span>
      )}
      {idea.sub_idea_count > 0 && (
        <span className="inline-flex items-center gap-1" title="Sub-ideas">
          <GitBranch size={12} /> {idea.sub_idea_count}
        </span>
      )}
      {idea.evidence_count > 0 && (
        <span className="inline-flex items-center gap-1" title="Linked tests and evidence">
          <Microscope size={12} /> {idea.evidence_count}
        </span>
      )}
    </span>
  );
}

function IdeaCard({ slug, idea, canVote, onTag, activeTag }: { slug: string; idea: Idea; canVote: boolean; onTag: (t: string) => void; activeTag: string }) {
  const dim = idea.status === "rejected" || idea.status === "parked";
  return (
    <Link
      to={`/p/${slug}/ideas/${idea.number}`}
      className={clsx(
        "group flex min-w-0 gap-3 rounded-lg border border-line bg-surface p-3 shadow-xs transition-colors hover:border-line-strong focus-visible:outline-2 focus-visible:outline-accent",
        dim && "opacity-75",
      )}
    >
      <VoteControl slug={slug} idea={idea} canVote={canVote} />
      <div className="min-w-0 flex-1">
        <div className="flex items-start justify-between gap-2">
          <h3 className="min-w-0 text-sm font-medium text-fg group-hover:text-accent">
            <span className="mr-1 font-normal text-muted">#{idea.number}</span>
            {idea.title}
          </h3>
          <StatusBadge status={idea.status} className="shrink-0" />
        </div>
        {idea.parent && <p className="mt-0.5 truncate text-xs text-muted">Part of #{idea.parent.number} {idea.parent.title}</p>}
        {idea.body && <p className="mt-1 line-clamp-2 text-sm text-muted">{plain(idea.body)}</p>}
        <div className="mt-2 flex flex-wrap items-center gap-1.5">
          <EffortBadge effort={idea.effort} />
          <RiskBadge risk={idea.risk} />
          <TagChips tags={idea.tags} onClick={onTag} active={activeTag} />
        </div>
        <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
          <span className="inline-flex min-w-0 items-center gap-1">
            <ActorBadge actor={idea.created_by} size="sm" />
            <TimeAgo date={idea.created_at} />
          </span>
          <Counts idea={idea} />
        </div>
      </div>
    </Link>
  );
}

function IdeaTable({ slug, ideas, canVote, onOpen }: { slug: string; ideas: Idea[]; canVote: boolean; onOpen: (i: Idea) => void }) {
  const columns: Column<Idea>[] = [
    { key: "score", header: "Votes", className: "w-24", render: (i) => <VoteControl slug={slug} idea={i} canVote={canVote} compact /> },
    {
      key: "title",
      header: "Idea",
      render: (i) => (
        <div className="min-w-0">
          <Link to={`/p/${slug}/ideas/${i.number}`} className="font-medium text-fg hover:text-accent" onClick={(e) => e.stopPropagation()}>
            <span className="mr-1 font-normal text-muted">#{i.number}</span>
            {i.title}
          </Link>
          <div className="mt-1 flex flex-wrap items-center gap-1.5">
            <TagChips tags={i.tags} />
            <Counts idea={i} />
          </div>
        </div>
      ),
    },
    { key: "status", header: "Status", render: (i) => <StatusBadge status={i.status} /> },
    {
      key: "size",
      header: "Effort / risk",
      hideOnMobile: true,
      render: (i) => (
        <span className="inline-flex flex-wrap gap-1">
          <EffortBadge effort={i.effort} />
          <RiskBadge risk={i.risk} />
        </span>
      ),
    },
    { key: "owner", header: "Owner", hideOnMobile: true, render: (i) => (i.owner ? <ActorBadge actor={{ user: i.owner, agent: null }} size="sm" /> : <span className="text-muted">—</span>) },
    { key: "created", header: "Added", hideOnMobile: true, render: (i) => <TimeAgo date={i.created_at} /> },
  ];
  return (
    <div className="rounded-lg border border-line bg-surface">
      <Table columns={columns} rows={ideas} rowKey={(i) => i.id} onRowClick={onOpen} />
    </div>
  );
}

/** Markdown to a short plain-text preview. */
function plain(md: string): string {
  return md
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/\[\[([^\]|]+)(\|([^\]]+))?\]\]/g, (_m, a, _b, c) => c || a)
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/[#>*_`~-]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}
