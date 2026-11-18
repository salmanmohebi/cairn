/** Tasks: kanban board and list view with filters (module D). */
import clsx from "clsx";
import { Columns3, List, Plus, Search, SquareKanban, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { TASK_STATUS_LABELS, useAssignees, useTasks, type Task, type TaskFilters } from "@/api/tasks";
import { Button, EmptyState, ErrorBox, Input, PageHeader, PageSpinner, Select, StageBadge, StatusBadge, Table, TimeAgo, type Column } from "@/components";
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

  const get = (k: FilterKey) => params.get(k) ?? "";
  const setParam = (k: string, v: string) => {
    const next = new URLSearchParams(params);
    if (v) next.set(k, v);
    else next.delete(k);
    setParams(next, { replace: true });
  };

  // debounce the text box so typing does not fire a request per key
  const [qText, setQText] = useState(get("q"));
  useEffect(() => {
    const id = setTimeout(() => qText !== get("q") && setParam("q", qText.trim()), 250);
    return () => clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [qText]);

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
    setQText("");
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
        description="What the team is working on. Drag cards to change their status or order."
        actions={
          <>
            <div role="tablist" aria-label="View" className="inline-flex rounded-md border border-line bg-surface p-0.5">
              {(
                [
                  ["board", "Board", <Columns3 key="b" size={14} />],
                  ["list", "List", <List key="l" size={14} />],
                ] as const
              ).map(([id, label, icon]) => (
                <button
                  key={id}
                  role="tab"
                  aria-selected={view === id}
                  type="button"
                  onClick={() => setParam("view", id === "board" ? "" : id)}
                  className={clsx("inline-flex h-7 items-center gap-1.5 rounded px-2.5 text-xs font-medium", view === id ? "bg-subtle text-fg" : "text-muted hover:text-fg")}
                >
                  {icon}
                  {label}
                </button>
              ))}
            </div>
            {canWrite && (
              <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
                New task
              </Button>
            )}
          </>
        }
      />

      <div className="mb-4 grid grid-cols-2 items-center gap-2 sm:flex sm:flex-wrap">
        <div className="relative col-span-2 sm:w-56">
          <Search size={14} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted" aria-hidden />
          <Input value={qText} onChange={(e) => setQText(e.target.value)} placeholder="Filter tasks…" aria-label="Filter tasks by text" className="pl-8" />
        </div>
        <FilterSelect label="Assignee" value={get("assignee")} onChange={(v) => setParam("assignee", v)} placeholder="Anyone" options={assigneeFilterOptions} />
        <FilterSelect label="Stage" value={get("stage")} onChange={(v) => setParam("stage", v)} placeholder="Any stage" options={stageOptions} />
        <FilterSelect label="Priority" value={get("priority")} onChange={(v) => setParam("priority", v)} placeholder="Any priority" options={priorityOptions} />
        {knownLabels.length > 0 && <FilterSelect label="Label" value={get("label")} onChange={(v) => setParam("label", v)} placeholder="Any label" options={knownLabels} />}
        <FilterSelect
          label="Due"
          value={get("due")}
          onChange={(v) => setParam("due", v)}
          placeholder="Any due date"
          options={[
            { value: "overdue", label: "Overdue" },
            { value: "week", label: "Due in 7 days" },
            { value: "any", label: "Has a due date" },
            { value: "none", label: "No due date" },
          ]}
        />
        {view === "list" && <FilterSelect label="Status" value={get("status")} onChange={(v) => setParam("status", v)} placeholder="Any status" options={statusOptions} />}
        {active.length > 0 && (
          <Button size="sm" variant="ghost" icon={<X size={13} />} onClick={clearAll} className="justify-self-start">
            Clear filters
          </Button>
        )}
      </div>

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
      {data && view === "list" && data.total > 0 && <TaskList slug={slug} tasks={data.items} sort={sort} onSort={(s) => setParam("sort", s === "number" ? "" : s)} />}
      {data && data.total > data.items.length && (
        <p className="mt-3 text-xs text-muted">
          Showing {data.items.length} of {data.total} tasks. Use filters to narrow the list.
        </p>
      )}

      <NewTaskModal open={creating} onClose={() => setCreating(false)} projectSlug={slug} />
    </div>
  );
}

function FilterSelect({ label, value, onChange, placeholder, options }: { label: string; value: string; onChange: (v: string) => void; placeholder: string; options: Array<string | { value: string; label: string }> }) {
  return (
    <div className="min-w-0 sm:w-36">
      <Select
        aria-label={label}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder={placeholder}
        options={options}
        className={clsx("text-sm", value && "border-accent/60 bg-accent-soft/40 font-medium")}
      />
    </div>
  );
}

const SORTS: { value: NonNullable<TaskFilters["sort"]>; label: string }[] = [
  { value: "number", label: "Number" },
  { value: "-number", label: "Newest" },
  { value: "updated", label: "Recently changed" },
  { value: "due", label: "Due date" },
  { value: "priority", label: "Priority" },
];

function TaskList({ slug, tasks, sort, onSort }: { slug: string; tasks: Task[]; sort: string; onSort: (s: string) => void }) {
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
        <div className="w-40 shrink-0">
          <Select aria-label="Sort by" value={sort} onChange={(e) => onSort(e.target.value)} options={SORTS} className="h-7 text-xs" />
        </div>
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
