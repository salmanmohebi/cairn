/** Tasks: one board with three lanes (To do, Doing, Done). Filter by text and by assignee. */
import clsx from "clsx";
import { Search } from "lucide-react";
import { useSearchParams } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useAssignees, useTasks, type Task, type TaskFilters } from "@/api/tasks";
import { Button, EmptyState, ErrorBox, PageHeader, PageSpinner, Select } from "@/components";
import { LiteSearch } from "@/layout/LiteParts";
import { KanbanBoard } from "./KanbanBoard";

const FILTER_KEYS = ["q", "assignee"] as const;
type FilterKey = (typeof FILTER_KEYS)[number];

export default function BoardPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [params, setParams] = useSearchParams();

  const get = (k: FilterKey) => params.get(k) ?? "";
  const setParam = (k: string, v: string) => {
    const next = new URLSearchParams(params);
    if (v) next.set(k, v);
    else next.delete(k);
    setParams(next, { replace: true });
  };

  const filters: TaskFilters = { q: get("q") || undefined, assignee: get("assignee") || undefined, sort: "board", limit: 500 };
  const { data, isLoading, error, isFetching } = useTasks(slug, filters);
  const { data: assignees } = useAssignees(slug);
  const active = FILTER_KEYS.filter((k) => get(k));

  const assigneeFilterOptions = [
    { value: "", label: "Anyone" },
    { value: "me", label: "Assigned to me" },
    { value: "none", label: "Unassigned" },
    ...(assignees?.users ?? []).map((u) => ({ value: u.id, label: u.name })),
    ...(assignees?.agents ?? []).map((a) => ({ value: a.id, label: `${a.name} (agent of ${a.owner.name})` })),
  ];

  const clearAll = () => {
    const next = new URLSearchParams(params);
    for (const k of FILTER_KEYS) next.delete(k);
    setParams(next, { replace: true });
  };

  // a new task from the board inherits the assignee filter, so it stays visible
  const defaults: Partial<Task> = {};
  const who = get("assignee");
  if (who && who !== "none" && who !== "me") {
    if (assignees?.agents.some((a) => a.id === who)) defaults.assignee_agent_id = who;
    else defaults.assignee_user_id = who;
  }

  return (
    <div>
      <PageHeader
        title="Tasks"
        // on phones the board starts right under the title
        description={<span className="hidden sm:inline">What the team is working on. Drag a card to another lane to change its status.</span>}
      />

      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Select aria-label="Assignee" className="h-8! text-sm sm:w-48" value={get("assignee")} onChange={(e) => setParam("assignee", e.target.value)} options={assigneeFilterOptions} />
        <LiteSearch value={get("q")} onChange={(v) => setParam("q", v)} placeholder="Search tasks" className="w-full sm:ml-auto sm:w-56" />
      </div>

      {isLoading && <PageSpinner label="Loading tasks…" />}
      {error && <ErrorBox error={error} />}
      {data && data.total === 0 && active.length > 0 && (
        <EmptyState icon={<Search />} title="No tasks match these filters" action={<Button onClick={clearAll}>Clear filters</Button>} className="mb-4" />
      )}
      {data && !(data.total === 0 && active.length > 0) && (
        <div className={clsx(isFetching && "opacity-90")}>
          {data.total === 0 && <p className="mb-3 text-sm text-muted">{canWrite ? "No tasks yet. Use “Add a task” in a lane to start." : "No tasks yet."}</p>}
          <KanbanBoard projectSlug={slug} tasks={data.items} canWrite={canWrite} newTaskDefaults={defaults} />
        </div>
      )}
      {data && data.total > data.items.length && (
        <p className="mt-3 text-xs text-muted">
          Showing {data.items.length} of {data.total} tasks. Use the filters to narrow the board.
        </p>
      )}
    </div>
  );
}
