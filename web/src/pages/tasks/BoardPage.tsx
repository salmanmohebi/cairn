/** Tasks: kanban board and list view with filters (module D). */
import clsx from "clsx";
import { Columns3, List, Plus, Search, SquareKanban } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { TASK_STATUS_LABELS, useAssignees, useTasks, type Task, type TaskFilters } from "@/api/tasks";
import { Button, EmptyState, ErrorBox, PageHeader, PageSpinner, StageBadge, StatusBadge, Table, TimeAgo, type Column } from "@/components";
import { FilterBar } from "@/components/FilterBar";
import { useLite } from "@/layout/lite";
import { KanbanBoard } from "./KanbanBoard";
import { AssigneeAvatar, DueDate, LabelChips, NewTaskModal, PriorityBadge, priorityOptions, stageOptions, statusOptions } from "./shared";

const FILTER_KEYS = ["q", "assignee", "stage", "priority", "label", "status", "due"] as const;
type FilterKey = (typeof FILTER_KEYS)[number];

export default function BoardPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [params, setParams] = useSearchParams();
  const view = params.get("view") === "list" ? "list" : "board";
  const sort = (params.get("sort") ?? "number") as NonNullable<TaskFilters["sort"]>;
  const [creating, setCreating] = useState(false);
  // Cairn Lite (layout/lite.ts): the same board and list, with only search and "Assignee" as filters
  const [lite] = useLite();

  const get = (k: FilterKey) => params.get(k) ?? "";
  const setParam = (k: string, v: string) => {
    const next = new URLSearchParams(params);
    if (v) next.set(k, v);
    else next.delete(k);
    setParams(next, { replace: true });
  };

  const filters: TaskFilters = {
    q: get("q") || undefined,
    assignee: get("assignee") || undefined,
    stage: get("stage") || undefined,
    priority: get("priority") || undefined,
    label: get("label") || undefined,
    due: (get("due") || undefined) as TaskFilters["due"],
    status: view === "list" ? get("status") || undefined : undefined,
    sort: view === "board" ? "board" : sort,
    limit: 500,
  };
  const { data, isLoading, error, isFetching } = useTasks(slug, filters);
  const { data: assignees } = useAssignees(slug);
  const active = FILTER_KEYS.filter((k) => get(k) && (k !== "status" || view === "list"));

  const assigneeFilterOptions = [
    { value: "me", label: "Assigned to me" },
    { value: "none", label: "Unassigned" },
    ...(assignees?.users ?? []).map((u) => ({ value: u.id, label: u.name })),
    ...(assignees?.agents ?? []).map((a) => ({ value: a.id, label: `${a.name} (agent of ${a.owner.name})` })),
  ];
  const knownLabels = useMemo(() => {
    const s = new Set<string>();
    for (const t of data?.items ?? []) for (const l of t.labels) s.add(l);
    if (get("label")) s.add(get("label"));
    return [...s].sort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, params]);

  const clearAll = () => {
    const next = new URLSearchParams(params);
    for (const k of FILTER_KEYS) next.delete(k);
    setParams(next, { replace: true });
  };

  // a new task from the board inherits the stage / assignee filter, so it stays visible
  const defaults: Partial<Task> = {};
  if (get("stage")) defaults.stage = get("stage") as Task["stage"];
  if (get("priority") && !get("priority").includes(",")) defaults.priority = get("priority") as Task["priority"];
  if (get("label")) defaults.labels = [get("label")];
  if (get("assignee") && get("assignee") !== "none" && get("assignee") !== "me") {
    if (assignees?.agents.some((a) => a.id === get("assignee"))) defaults.assignee_agent_id = get("assignee");
    else defaults.assignee_user_id = get("assignee");
  }

  return (
    <div>
      <PageHeader
        title="Tasks"
        // on phones the list starts right under the title (B3)
        description={
          lite ? (
            <span className="hidden sm:inline">What the team is working on. Drag a card to another lane to change its status.</span>
          ) : (
            <span className="hidden sm:inline">What the team is working on. Drag a card by its handle, or use its “Move” menu, to change its status.</span>
          )
        }
        actions={
          // Lite: tasks are added in a lane ("Add a task") or with "+ New" in the top bar
          canWrite &&
          !lite && (
            <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
              New task
            </Button>
          )
        }
      />

      <FilterBar
        search={{ value: get("q"), onChange: (v) => setParam("q", v.trim()), placeholder: "Filter tasks…", label: "Filter tasks by text" }}
        filters={[
          { id: "assignee", label: "Assignee", value: get("assignee"), onChange: (v) => setParam("assignee", v), anyLabel: "Anyone", options: assigneeFilterOptions, hidden: lite && !get("assignee") },
          // in Lite a filter set by URL still shows (as a chip), so it can be removed
          { id: "stage", label: "Stage", value: get("stage"), onChange: (v) => setParam("stage", v), options: stageOptions, hidden: lite && !get("stage") },
          { id: "priority", label: "Priority", value: get("priority"), onChange: (v) => setParam("priority", v), options: priorityOptions, hidden: lite && !get("priority") },
          { id: "label", label: "Label", value: get("label"), onChange: (v) => setParam("label", v), options: knownLabels.map((l) => ({ value: l, label: l })), hidden: knownLabels.length === 0 || (lite && !get("label")) },
          { id: "due", label: "Due", value: get("due"), onChange: (v) => setParam("due", v), options: DUE_OPTIONS, hidden: lite && !get("due") },
          { id: "status", label: "Status", value: get("status"), onChange: (v) => setParam("status", v), options: statusOptions, hidden: view !== "list" || (lite && !get("status")) },
        ]}
        sort={view === "list" && !lite ? { value: sort, onChange: (v) => setParam("sort", v === "number" ? "" : v), options: SORTS } : undefined}
        // Lite: the board only (a list by status on phones); ?view=list still works
        view={lite && view === "board" ? undefined : {
          value: view,
          onChange: (v) => setParam("view", v === "board" ? "" : v),
          options: [
            { value: "board", label: "Board", icon: <Columns3 size={14} aria-hidden /> },
            { value: "list", label: "List", icon: <List size={14} aria-hidden /> },
          ],
        }}
        onClear={clearAll}
      />

      {isLoading && <PageSpinner label="Loading tasks…" />}
      {error && <ErrorBox error={error} />}
      {data && data.total === 0 && active.length === 0 && view === "list" && (
        <EmptyState
          icon={<SquareKanban />}
          title="No tasks yet"
          action={
            canWrite && (
              <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
                New task
              </Button>
            )
          }
        >
          Tasks are the work the team plans and does. People and agents can claim them.
        </EmptyState>
      )}
      {data && data.total === 0 && active.length > 0 && (
        <EmptyState icon={<Search />} title="No tasks match these filters" action={<Button onClick={clearAll}>Clear filters</Button>} className="mb-4" />
      )}
      {data && view === "board" && !(data.total === 0 && active.length > 0) && (
        <div className={clsx(isFetching && "opacity-90")}>
          {data.total === 0 && <p className="mb-3 text-sm text-muted">{canWrite ? "No tasks yet. Use “Add task” in a column to start." : "No tasks yet."}</p>}
          <KanbanBoard projectSlug={slug} tasks={data.items} canWrite={canWrite} newTaskDefaults={defaults} />
        </div>
      )}
      {data && view === "list" && data.total > 0 && <TaskList slug={slug} tasks={data.items} />}
      {data && data.total > data.items.length && (
        <p className="mt-3 text-xs text-muted">
          Showing {data.items.length} of {data.total} tasks. Use filters to narrow the list.
        </p>
      )}

      <NewTaskModal open={creating} onClose={() => setCreating(false)} projectSlug={slug} />
    </div>
  );
}

const DUE_OPTIONS = [
  { value: "overdue", label: "Overdue" },
  { value: "week", label: "Due in 7 days" },
  { value: "any", label: "Has a due date" },
  { value: "none", label: "No due date" },
];

const SORTS: { value: NonNullable<TaskFilters["sort"]>; label: string }[] = [
  { value: "number", label: "Number" },
  { value: "-number", label: "Newest" },
  { value: "updated", label: "Recently changed" },
  { value: "due", label: "Due date" },
  { value: "priority", label: "Priority" },
];

function TaskList({ slug, tasks }: { slug: string; tasks: Task[] }) {
  const navigate = useNavigate();
  const columns: Column<Task>[] = [
    { key: "number", header: "#", className: "w-12 text-muted", render: (t) => `#${t.number}` },
    {
      key: "title",
      header: "Title",
      render: (t) => (
        <div className="min-w-0">
          <span className={clsx("font-medium text-fg", t.status === "done" && "line-through decoration-muted/60")}>{t.title}</span>
          <div className="mt-1 flex flex-wrap items-center gap-1.5 md:hidden">
            <StatusBadge status={t.status} />
            <PriorityBadge priority={t.priority} />
            <DueDate task={t} />
          </div>
          <LabelChips labels={t.labels} className="mt-1" />
        </div>
      ),
    },
    { key: "status", header: "Status", hideOnMobile: true, render: (t) => <StatusBadge status={t.status} /> },
    { key: "priority", header: "Priority", hideOnMobile: true, render: (t) => <PriorityBadge priority={t.priority} showNormal /> },
    { key: "stage", header: "Stage", hideOnMobile: true, render: (t) => <StageBadge stage={t.stage} /> },
    {
      key: "assignee",
      header: "Assignee",
      render: (t) =>
        t.assignee ? (
          <span className="inline-flex items-center gap-1.5">
            <AssigneeAvatar actor={t.assignee} />
            <span className="hidden truncate text-sm lg:inline">{t.assignee.agent ? t.assignee.agent.name : t.assignee.user?.name}</span>
          </span>
        ) : (
          <span className="text-xs text-muted">—</span>
        ),
    },
    { key: "due", header: "Due", hideOnMobile: true, render: (t) => <DueDate task={t} /> },
    { key: "updated", header: "Changed", hideOnMobile: true, render: (t) => <TimeAgo date={t.updated_at} className="text-xs text-muted" /> },
  ];
  return (
    <div className="rounded-lg border border-line bg-surface">
      <div className="flex items-center justify-between gap-2 border-b border-line px-3 py-2">
        <span className="text-xs text-muted">
          {tasks.length} task{tasks.length === 1 ? "" : "s"} · {Object.entries(countBy(tasks)).map(([s, n]) => `${n} ${TASK_STATUS_LABELS[s as Task["status"]].toLowerCase()}`).join(", ")}
        </span>
      </div>
      <Table columns={columns} rows={tasks} rowKey={(t) => t.id} onRowClick={(t) => navigate(`/p/${slug}/tasks/${t.number}`)} />
    </div>
  );
}

function countBy(tasks: Task[]): Record<string, number> {
  const out: Record<string, number> = {};
  for (const t of tasks) out[t.status] = (out[t.status] ?? 0) + 1;
  return out;
}
