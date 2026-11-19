import clsx from "clsx";
import {
  BookOpen,
  Bot,
  CircleAlert,
  Database,
  Footprints,
  Globe,
  Lightbulb,
  Lock,
  MessagesSquare,
  Pencil,
  Play,
  Plus,
  Scale,
  Sparkles,
  SquareKanban,
} from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router";
import { useProject, useProjectSlug, type Project } from "@/api/core";
import { useOverview, useUpdateProject, type ActiveActor, type Overview, type StageProgress } from "@/api/overview";
import { useStory } from "@/api/story";
import {
  ActorBadge,
  Badge,
  Button,
  Card,
  DocumentView,
  EmptyState,
  ErrorBox,
  Markdown,
  PageHeader,
  PageSpinner,
  StageBadge,
  StatusBadge,
  Tabs,
  Textarea,
  TimeAgo,
  formatDate,
} from "@/components";
import { openLogStep } from "@/layout/logStep";
import { StoryStrip } from "@/pages/story/StoryPath";
import { SegmentBar, type Segment } from "./SegmentBar";
import { TrailHealthCard } from "./TrailHealthCard";

/**
 * Story › Numbers (the old Overview, SPEC-V2 U.3): counts, progress by stage, issues, active work,
 * trail health (PLAN C4) and the Start here editor (`?edit=start-here` opens it).
 * The tabs Path / Map / Numbers above it come from the layout.
 */
export default function OverviewPage() {
  const slug = useProjectSlug();
  const { data: project } = useProject(slug);
  const { data, isLoading, error } = useOverview(slug);
  const base = `/p/${slug}`;

  return (
    <div>
      <PageHeader
        title="Numbers"
        description="Where the project stands: progress by stage, open issues, active work, how well the work can be redone, and who is here now."
        badges={project && <ProjectBadges project={project} />}
      />
      <ErrorBox error={error} className="mb-4" />
      {isLoading && <PageSpinner />}
      {data && project && <Dashboard data={data} project={project} base={base} />}
    </div>
  );
}

/** The story path in one line. Hidden when the story cannot be read (e.g. a guest without it). */
function OverviewStory({ slug, base }: { slug: string; base: string }) {
  const { data } = useStory(slug);
  if (!data) return null;
  return <StoryStrip story={data} base={base} openLink={false} />;
}

function ProjectBadges({ project }: { project: Project }) {
  return (
    <>
      {project.visibility === "public" ? (
        <Badge icon={<Globe size={11} />} tone="info">
          public
        </Badge>
      ) : (
        <Badge icon={<Lock size={11} />}>private</Badge>
      )}
      {project.my_role && <Badge>{project.my_role}</Badge>}
      <Badge>
        {project.member_count} {project.member_count === 1 ? "member" : "members"}
      </Badge>
    </>
  );
}

function Dashboard({ data, project, base }: { data: Overview; project: Project; base: string }) {
  return (
    <div className="space-y-6">
      <OverviewStory slug={project.slug} base={base} />
      <CountTiles data={data} base={base} />
      <div className="grid gap-6 lg:grid-cols-3">
        <div className="min-w-0 space-y-6 lg:col-span-2">
          <StartHere project={project} text={data.start_here} />
          <StageCard stages={data.stages} base={base} />
          <LatestSteps data={data} base={base} canWrite={project.can_write} />
        </div>
        <div className="min-w-0 space-y-6">
          <TrailHealthCard slug={project.slug} />
          <ActiveNow items={data.active_now} minutes={data.active_minutes} lastEventAt={data.last_event_at} base={base} />
          <IssuesCard data={data} base={base} />
          <TasksCard data={data} base={base} />
          <DecisionsCard data={data} base={base} />
          <SuggestionsCard data={data} base={base} />
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- counts

function CountTiles({ data, base }: { data: Overview; base: string }) {
  const c = data.counts;
  const tiles: { label: string; value: number; hint: string; to: string; icon: ReactNode }[] = [
    { label: "Open ideas", value: c.ideas_open, hint: `${c.ideas} in total`, to: "ideas", icon: <Lightbulb size={15} /> },
    { label: "Discussions", value: c.threads_open, hint: "open", to: "discussions", icon: <MessagesSquare size={15} /> },
    { label: "Results", value: c.results, hint: "shared", to: "results", icon: <Sparkles size={15} /> },
    { label: "Open tasks", value: c.tasks_open, hint: `${data.tasks.by_status.doing ?? 0} in progress`, to: "tasks", icon: <SquareKanban size={15} /> },
    { label: "Open issues", value: c.issues_open, hint: `${data.issues.by_severity.critical ?? 0} critical`, to: "issues", icon: <CircleAlert size={15} /> },
    { label: "Datasets", value: c.datasets, hint: "described", to: "datasets", icon: <Database size={15} /> },
    { label: "Runs", value: c.runs, hint: `${c.steps} steps logged`, to: "runs", icon: <Play size={15} /> },
    { label: "Papers", value: c.papers, hint: `${data.suggestions.pending_total} suggested`, to: "literature", icon: <BookOpen size={15} /> },
  ];
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 2xl:grid-cols-8">
      {tiles.map((t) => (
        <Link
          key={t.label}
          to={`${base}/${t.to}`}
          className="group rounded-lg border border-line bg-surface px-3 py-2.5 shadow-xs transition hover:border-line-strong hover:shadow-sm"
        >
          <div className="flex items-center gap-1.5 text-xs text-muted group-hover:text-fg">
            {t.icon}
            <span className="truncate">{t.label}</span>
          </div>
          <div className="mt-1 text-2xl font-semibold tabular-nums text-fg">{t.value}</div>
          <div className="truncate text-xs text-muted">{t.hint}</div>
        </Link>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------- start here

function StartHere({ project, text }: { project: Project; text: string }) {
  const update = useUpdateProject(project.slug);
  const [params, setParams] = useSearchParams();
  // ?edit=start-here (from the Home checklist and the Start here card) opens the editor
  const [editing, setEditing] = useState(() => params.get("edit") === "start-here" && project.can_write);
  useEffect(() => {
    if (params.get("edit") !== "start-here") return;
    document.getElementById("start-here-card")?.scrollIntoView({ block: "start" });
    const next = new URLSearchParams(params);
    next.delete("edit");
    setParams(next, { replace: true });
    // run once, on arrival
  }, []);
  const [draft, setDraft] = useState(text);
  const [tab, setTab] = useState("write");
  useEffect(() => {
    if (!editing) setDraft(text);
  }, [text, editing]);
  const save = () =>
    update.mutate(
      { start_here: draft },
      {
        onSuccess: () => {
          setEditing(false);
          setTab("write");
        },
      },
    );
  const cancel = () => {
    setEditing(false);
    setDraft(text);
    update.reset();
  };

  return (
    <Card
      id="start-here-card"
      className="scroll-mt-20"
      title="Start here"
      actions={
        project.can_write &&
        !editing && (
          <Button size="sm" variant="ghost" icon={<Pencil size={13} />} onClick={() => setEditing(true)}>
            Edit
          </Button>
        )
      }
    >
      {editing ? (
        <div className="space-y-3">
          <Tabs
            tabs={[
              { id: "write", label: "Write" },
              { id: "preview", label: "Preview" },
            ]}
            value={tab}
            onChange={setTab}
          />
          {tab === "write" ? (
            <Textarea
              rows={10}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              aria-label="Start here text"
              placeholder={"What is this project about? Where should a new member start?\n\nLink things with [[dataset:era5]], [[issue:12]] or [[Doc title]]."}
              className="font-mono text-meta"
              onKeyDown={(e) => {
                if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) save();
                if (e.key === "Escape") cancel();
              }}
            />
          ) : (
            <div className="min-h-40 rounded-md border border-line p-3">
              {draft.trim() ? <Markdown projectSlug={project.slug}>{draft}</Markdown> : <p className="text-sm text-muted">Nothing to preview.</p>}
            </div>
          )}
          <ErrorBox error={update.error} />
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs text-muted">Markdown. Ctrl/⌘ + Enter to save.</span>
            <div className="flex gap-2">
              <Button size="sm" onClick={cancel}>
                Cancel
              </Button>
              <Button size="sm" variant="primary" loading={update.isPending} onClick={save}>
                Save
              </Button>
            </div>
          </div>
        </div>
      ) : text.trim() ? (
        <DocumentView projectSlug={project.slug} markdown={text} target={{ type: "project", id: project.id }} />
      ) : (
        <EmptyState
          className="py-8"
          title="No “Start here” yet"
          action={
            project.can_write && (
              <Button size="sm" variant="primary" icon={<Pencil size={13} />} onClick={() => setEditing(true)}>
                Write it
              </Button>
            )
          }
        >
          A short guide for new members: the goal, where the data is, and which docs to read first.
        </EmptyState>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------- stage progress

const STEP_SEGMENTS: { key: string; label: string; className: string }[] = [
  { key: "done", label: "done", className: "bg-ok" },
  { key: "running", label: "running", className: "bg-warn" },
  { key: "planned", label: "planned", className: "bg-info" },
  { key: "failed", label: "failed", className: "bg-danger" },
  { key: "abandoned", label: "abandoned", className: "bg-line-strong" },
];

function StageCard({ stages, base }: { stages: StageProgress[]; base: string }) {
  const max = Math.max(1, ...stages.map((s) => s.steps));
  const total = stages.reduce((n, s) => n + s.steps, 0);
  const latest = stages.reduce<StageProgress | null>(
    (best, s) => (s.last_activity_at && (!best?.last_activity_at || s.last_activity_at > best.last_activity_at) ? s : best),
    null,
  );
  return (
    <Card
      title="Progress by stage"
      actions={
        <Link to={`${base}/timeline`} className="text-xs text-accent hover:underline">
          Timeline
        </Link>
      }
    >
      {total === 0 && !latest ? (
        <EmptyState className="py-8" icon={<Footprints />} title="No steps logged yet">
          Steps say what was done, why and how. Log one with “Log a step” below, from the CLI (<code>cairn run</code>) or from an agent.
        </EmptyState>
      ) : (
        <>
          <ul className="space-y-2.5">
            {stages.map((s) => (
              <li key={s.stage} className="grid grid-cols-[4.5rem_1fr_auto] items-center gap-x-3 gap-y-0.5 sm:grid-cols-[5rem_1fr_2.5rem_8rem]">
                <Link to={`${base}/timeline?stage=${s.stage}`} className="justify-self-start" title={`See ${s.stage} in the log`}>
                  <StageBadge stage={s.stage} />
                </Link>
                <div className="min-w-0">
                  {s.steps > 0 ? (
                    <div style={{ width: `${Math.max(6, (s.steps / max) * 100)}%` }}>
                      <SegmentBar
                        label={`${s.stage}: ${s.steps} steps`}
                        segments={STEP_SEGMENTS.map((seg) => ({ ...seg, value: s.by_status[seg.key] ?? 0 }))}
                      />
                    </div>
                  ) : (
                    <div className="h-2 rounded-full border border-dashed border-line" role="img" aria-label={`${s.stage}: no steps`} />
                  )}
                </div>
                <span className="text-right text-sm tabular-nums text-fg">{s.steps}</span>
                <span className={clsx("col-span-3 truncate text-xs text-muted sm:col-span-1 sm:block sm:text-right", !s.last_activity_at && "hidden")} title={s.last_summary}>
                  {s.last_activity_at ? (
                    <>
                      {latest?.stage === s.stage && <span className="mr-1 font-medium text-accent">latest ·</span>}
                      <TimeAgo date={s.last_activity_at} />
                    </>
                  ) : (
                    "—"
                  )}
                </span>
              </li>
            ))}
          </ul>
          <Legend items={STEP_SEGMENTS} className="mt-4" />
        </>
      )}
    </Card>
  );
}

function Legend({ items, counts, className }: { items: { key: string; label: string; className: string }[]; counts?: Record<string, number>; className?: string }) {
  return (
    <ul className={clsx("flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted", className)}>
      {items.map((i) => (
        <li key={i.key} className="inline-flex items-center gap-1.5">
          <span className={clsx("h-2.5 w-2.5 rounded-sm", i.className)} aria-hidden />
          {i.label}
          {counts && <span className="font-medium tabular-nums text-fg">{counts[i.key] ?? 0}</span>}
        </li>
      ))}
    </ul>
  );
}

// ---------------------------------------------------------------- active now

function ActiveNow({ items, minutes, lastEventAt, base }: { items: ActiveActor[]; minutes: number; lastEventAt: string | null; base: string }) {
  return (
    <Card
      title="Active now"
      actions={
        <>
          <span className="relative flex h-2 w-2" aria-hidden>
            {items.length > 0 && <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-ok opacity-60" />}
            <span className={clsx("relative inline-flex h-2 w-2 rounded-full", items.length > 0 ? "bg-ok" : "bg-line-strong")} />
          </span>
          <Link to={`${base}/activity`} className="text-xs text-accent hover:underline">
            Live feed
          </Link>
        </>
      }
    >
      {items.length === 0 ? (
        <p className="text-sm text-muted">
          Nobody in the last {minutes} minutes.
          {lastEventAt && (
            <>
              {" "}
              Last activity <TimeAgo date={lastEventAt} />.
            </>
          )}
        </p>
      ) : (
        <ul className="space-y-3">
          {items.map((a) => (
            <li key={`${a.actor.user?.id ?? ""}:${a.actor.agent?.id ?? ""}`} className="min-w-0">
              <div className="flex items-center justify-between gap-2">
                <ActorBadge actor={a.actor} />
                <TimeAgo date={a.last_seen} className="shrink-0 text-xs text-muted" />
              </div>
              <Link to={a.last_url} className="mt-0.5 block truncate pl-6.5 text-xs text-muted hover:text-fg" title={a.last_summary}>
                {a.last_summary}
                {a.events > 1 && <span className="ml-1">(+{a.events - 1} more)</span>}
              </Link>
            </li>
          ))}
        </ul>
      )}
      <p className="mt-3 flex items-center gap-1 text-meta text-muted">
        <Bot size={11} aria-hidden /> People and agents with activity in the last {minutes} min.
      </p>
    </Card>
  );
}

// ---------------------------------------------------------------- issues and tasks

const SEVERITY_SEGMENTS = [
  { key: "critical", label: "critical", className: "bg-danger" },
  { key: "high", label: "high", className: "bg-warn" },
  { key: "medium", label: "medium", className: "bg-info" },
  { key: "low", label: "low", className: "bg-line-strong" },
];

function IssuesCard({ data, base }: { data: Overview; base: string }) {
  const { issues } = data;
  const segments: Segment[] = SEVERITY_SEGMENTS.map((s) => ({ ...s, value: issues.by_severity[s.key] ?? 0 }));
  return (
    <Card
      title={`Open issues · ${issues.open_total}`}
      actions={
        <Link to={`${base}/issues`} className="text-xs text-accent hover:underline">
          All issues
        </Link>
      }
    >
      {issues.open_total === 0 ? (
        <p className="text-sm text-muted">No open issues. Report data bugs and errata on the Issues page so others know.</p>
      ) : (
        <>
          <SegmentBar label="Open issues by severity" segments={segments} />
          <Legend items={SEVERITY_SEGMENTS} counts={issues.by_severity} className="mt-2" />
          <ul className="mt-3 divide-y divide-line">
            {issues.items.map((i) => (
              <li key={i.id} className="py-2 first:pt-0 last:pb-0">
                <Link to={i.url} className="group flex items-start gap-2">
                  <StatusBadge status={i.severity} className="mt-0.5 shrink-0" />
                  <span className="min-w-0 flex-1 text-sm text-fg group-hover:text-accent">
                    <span className="text-muted">#{i.number}</span> {i.title}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </>
      )}
    </Card>
  );
}

const TASK_SEGMENTS = [
  { key: "backlog", label: "backlog", className: "bg-line-strong" },
  { key: "todo", label: "to do", className: "bg-info" },
  { key: "doing", label: "doing", className: "bg-warn" },
  { key: "review", label: "review", className: "bg-violet" },
  { key: "done", label: "done", className: "bg-ok" },
];

function TasksCard({ data, base }: { data: Overview; base: string }) {
  const { tasks } = data;
  return (
    <Card
      title="Tasks"
      actions={
        <Link to={`${base}/tasks`} className="text-xs text-accent hover:underline">
          Board
        </Link>
      }
    >
      {tasks.total === 0 ? (
        <p className="text-sm text-muted">No tasks yet. Plan the work on the task board, or extract action items from meeting notes.</p>
      ) : (
        <>
          <SegmentBar label="Tasks by status" segments={TASK_SEGMENTS.map((s) => ({ ...s, value: tasks.by_status[s.key] ?? 0 }))} />
          <Legend items={TASK_SEGMENTS} counts={tasks.by_status} className="mt-2" />
          {tasks.active.length > 0 ? (
            <ul className="mt-3 divide-y divide-line">
              {tasks.active.map((t) => (
                <li key={t.id} className="py-2 first:pt-0 last:pb-0">
                  <Link to={t.url} className="group block">
                    <div className="flex items-start gap-2">
                      <StatusBadge status={t.status} className="mt-0.5 shrink-0" />
                      <span className="min-w-0 flex-1 text-sm text-fg group-hover:text-accent">
                        <span className="text-muted">#{t.number}</span> {t.title}
                      </span>
                    </div>
                    <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 pl-1 text-xs text-muted">
                      {t.assignee.user || t.assignee.agent ? <ActorBadge actor={t.assignee} size="sm" /> : <span>no one assigned</span>}
                      {t.priority === "high" && <Badge tone="warn">high priority</Badge>}
                      {t.due_date && <span>due {formatDate(t.due_date)}</span>}
                    </div>
                  </Link>
                </li>
              ))}
            </ul>
          ) : (
            <p className="mt-3 text-sm text-muted">Nothing in progress right now.</p>
          )}
        </>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------- latest work

function LatestSteps({ data, base, canWrite }: { data: Overview; base: string; canWrite: boolean }) {
  return (
    <Card
      title="Latest steps"
      flush
      actions={
        <span className="flex items-center gap-3">
          {canWrite && (
            <button type="button" onClick={() => openLogStep()} className="inline-flex items-center gap-1 text-xs text-accent hover:underline">
              <Plus size={12} aria-hidden /> Log a step
            </button>
          )}
          <Link to={`${base}/steps`} className="text-xs text-accent hover:underline">
            All steps
          </Link>
        </span>
      }
    >
      {data.latest_steps.length === 0 ? (
        <p className="p-4 text-sm text-muted">No steps yet.</p>
      ) : (
        <ul className="divide-y divide-line">
          {data.latest_steps.map((s) => (
            <li key={s.id}>
              <Link to={s.url} className="flex flex-col gap-1 px-4 py-2.5 hover:bg-subtle sm:flex-row sm:items-center sm:gap-3">
                <span className="flex shrink-0 items-center gap-1.5 sm:w-40">
                  <StageBadge stage={s.stage} />
                  <StatusBadge status={s.status} />
                </span>
                <span className="min-w-0 flex-1 truncate text-sm font-medium text-fg">{s.title}</span>
                <span className="flex shrink-0 items-center gap-2 text-xs text-muted">
                  <ActorBadge actor={s.created_by} size="sm" />
                  <TimeAgo date={s.created_at} />
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function DecisionsCard({ data, base }: { data: Overview; base: string }) {
  return (
    <Card
      title="Recent decisions"
      actions={
        <Link to={`${base}/decisions`} className="text-xs text-accent hover:underline">
          All
        </Link>
      }
    >
      {data.recent_decisions.length === 0 ? (
        <p className="flex items-start gap-2 text-sm text-muted">
          <Scale size={15} className="mt-0.5 shrink-0" aria-hidden /> No decisions recorded yet. Write down what you chose and why.
        </p>
      ) : (
        <ul className="space-y-2">
          {data.recent_decisions.map((d) => (
            <li key={d.id}>
              <Link to={d.url} className="group flex items-start gap-2">
                <StatusBadge status={d.status} className="mt-0.5 shrink-0" />
                <span className="min-w-0 flex-1 text-sm text-fg group-hover:text-accent">
                  <span className="text-muted">D{d.number}</span> {d.title}
                  <span className="ml-1 text-xs text-muted">{d.decided_on ? formatDate(d.decided_on) : <TimeAgo date={d.created_at} />}</span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function SuggestionsCard({ data, base }: { data: Overview; base: string }) {
  const { suggestions } = data;
  return (
    <Card
      title={`Paper suggestions · ${suggestions.pending_total}`}
      actions={
        <Link to={`${base}/literature/suggestions`} className="text-xs text-accent hover:underline">
          Review
        </Link>
      }
    >
      {suggestions.pending_total === 0 ? (
        <p className="text-sm text-muted">
          No papers waiting. Set up a{" "}
          <Link to={`${base}/literature/radar`} className="text-accent hover:underline">
            radar
          </Link>{" "}
          to get new papers suggested.
        </p>
      ) : (
        <ul className="space-y-2.5">
          {suggestions.items.map((s) => (
            <li key={s.id} className="min-w-0">
              <Link to={`${base}/literature/suggestions`} className="line-clamp-2 text-sm text-fg hover:text-accent">
                {s.title}
              </Link>
              <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-xs text-muted">
                <span>from {s.source}</span>
                {s.year && <span>{s.year}</span>}
                {s.score != null && <span>score {s.score.toFixed(2)}</span>}
              </div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

