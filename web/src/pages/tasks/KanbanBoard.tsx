/** The task board: three lanes (To do, Doing, Done). Drag cards between lanes and reorder them. */
import {
  closestCorners,
  DndContext,
  DragOverlay,
  KeyboardSensor,
  MouseSensor,
  TouchSensor,
  useDroppable,
  useSensor,
  useSensors,
  type DragEndEvent,
  type DragOverEvent,
  type Announcements,
  type DragStartEvent,
  type UniqueIdentifier,
} from "@dnd-kit/core";
import { arrayMove, SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import clsx from "clsx";
import { ArrowDown, ArrowUp, CheckCircle2, ChevronsUp, Ellipsis, GripVertical, MoveRight, Plus, X } from "lucide-react";
import { createContext, useContext, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { Link } from "react-router";
import { errorMessage } from "@/api/client";
import { TASK_STATUSES, TASK_STATUS_LABELS, useCreateTask, useMoveTask, type Task, type TaskStatus } from "@/api/tasks";
import { ErrorBox, Menu, type MenuItem } from "@/components";
import { isTyping } from "@/components/collapse";
import { showUndoToast } from "@/components/UndoToast";
import { AgentStateChip } from "@/pages/home/DoingNow";
import { useDoingNow } from "@/pages/home/homeSummary";
import { AssigneeAvatar, DueDate, PriorityBadge } from "./shared";

type Columns = Record<TaskStatus, string[]>;


/**
 * Three lanes (Basecamp / Linear default). Backlog cards show in "To do" and review cards in
 * "Doing", with a small tag; they keep their status until moved to another lane.
 */
export const LANES: TaskStatus[] = ["todo", "doing", "done"];
export function laneOf(status: TaskStatus): TaskStatus {
  return status === "backlog" ? "todo" : status === "review" ? "doing" : status;
}

function groupTasks(tasks: Task[]): Columns {
  const cols = Object.fromEntries(TASK_STATUSES.map((s) => [s, [] as Task[]])) as Record<TaskStatus, Task[]>;
  for (const t of tasks) cols[laneOf(t.status)]?.push(t);
  const out = {} as Columns;
  for (const s of TASK_STATUSES) out[s] = cols[s].sort((a, b) => a.position - b.position || a.number - b.number).map((t) => t.id);
  return out;
}

/** A float between two neighbours (null = no neighbour on that side). */
export function positionBetween(prev: number | null, next: number | null): number {
  if (prev === null && next === null) return 1024;
  if (prev === null) return (next as number) - 1024;
  if (next === null) return prev + 1024;
  return (prev + next) / 2;
}

/** How many done cards show before "Show older" (A13). */
export const DONE_VISIBLE = 20;

/** The done cards to show: the `limit` most recently changed ones, in board order. */
export function visibleDone(ids: string[], byId: Map<string, Task>, limit = DONE_VISIBLE): string[] {
  if (ids.length <= limit) return ids;
  const keep = new Set(
    [...ids]
      .sort((a, b) => (byId.get(b)?.updated_at ?? "").localeCompare(byId.get(a)?.updated_at ?? ""))
      .slice(0, limit),
  );
  return ids.filter((id) => keep.has(id));
}

/** Move a task without dragging: to another column (at the end) or one place up/down/top. */
type MoveFn = (task: Task, to: TaskStatus, where: "end" | "up" | "down" | "top") => void;
const MoveContext = createContext<{ move: MoveFn; lanes: readonly TaskStatus[] } | null>(null);

export function KanbanBoard({ projectSlug, tasks, canWrite, newTaskDefaults }: { projectSlug: string; tasks: Task[]; canWrite: boolean; newTaskDefaults?: Partial<Task> }) {
  const lanes = LANES;
  const byId = useMemo(() => new Map(tasks.map((t) => [t.id, t])), [tasks]);
  const derived = useMemo(() => groupTasks(tasks), [tasks]);
  /** the status a card gets in lane `to`: it keeps its own when it stays in its lane */
  const statusIn = (task: Task, to: TaskStatus): TaskStatus => (laneOf(task.status) === to ? task.status : to);
  const [dragCols, setDragCols] = useState<Columns | null>(null);
  const [activeId, setActiveId] = useState<string | null>(null);
  const pending = useRef(0);
  const move = useMoveTask(projectSlug);
  const cols = dragCols ?? derived;
  const [live, setLive] = useState("");

  // P6: a move to another lane acts at once; Undo moves it back (both events stay in the log)
  const undoMove = (task: Task, to: TaskStatus) => {
    if (to === laneOf(task.status)) return;
    showUndoToast({
      message: `Moved “${task.title}” to ${TASK_STATUS_LABELS[to]}`,
      undo: () => move.mutateAsync({ id: task.id, status: task.status, position: task.position }),
    });
  };

  const moveBy: MoveFn = (task, to, where) => {
    const list = derived[to].filter((id) => id !== task.id);
    let index = list.length;
    if (to === laneOf(task.status)) {
      const cur = derived[to].indexOf(task.id);
      if (where === "top") index = 0;
      else if (where === "up") index = Math.max(0, cur - 1);
      else if (where === "down") index = Math.min(list.length, cur + 1);
      else return;
      if (index === cur) return;
    }
    const prevId = index > 0 ? list[index - 1] : null;
    const nextId = index < list.length ? list[index] : null;
    const position = positionBetween(prevId ? (byId.get(prevId)?.position ?? null) : null, nextId ? (byId.get(nextId)?.position ?? null) : null);
    move.mutate({ id: task.id, status: statusIn(task, to), position }, { onSuccess: () => undoMove(task, to) });
    setLive(to === laneOf(task.status) ? `Moved “${task.title}” to place ${index + 1} in ${TASK_STATUS_LABELS[to]}.` : `Moved “${task.title}” to ${TASK_STATUS_LABELS[to]}.`);
  };

  const sensors = useSensors(
    useSensor(MouseSensor, { activationConstraint: { distance: 6 } }),
    useSensor(TouchSensor, { activationConstraint: { delay: 220, tolerance: 8 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  const containerOf = (id: UniqueIdentifier, from: Columns): TaskStatus | null => {
    if ((lanes as readonly string[]).includes(String(id))) return id as TaskStatus;
    for (const s of lanes) if (from[s].includes(String(id))) return s;
    return null;
  };

  const onDragStart = (e: DragStartEvent) => {
    setActiveId(String(e.active.id));
    setDragCols(derived);
  };

  const onDragOver = ({ active, over }: DragOverEvent) => {
    if (!over) return;
    setDragCols((prev) => {
      const base = prev ?? derived;
      const from = containerOf(active.id, base);
      const to = containerOf(over.id, base);
      if (!from || !to || from === to) return base;
      const toItems = [...base[to]];
      const overIndex = toItems.indexOf(String(over.id));
      const translated = active.rect.current.translated;
      const below = translated && overIndex >= 0 ? translated.top > over.rect.top + over.rect.height / 2 : false;
      const index = overIndex >= 0 ? overIndex + (below ? 1 : 0) : toItems.length;
      toItems.splice(index, 0, String(active.id));
      return { ...base, [from]: base[from].filter((id) => id !== String(active.id)), [to]: toItems };
    });
  };

  const finish = () => {
    setActiveId(null);
  };

  const onDragEnd = ({ active, over }: DragEndEvent) => {
    const base = dragCols ?? derived;
    finish();
    const task = byId.get(String(active.id));
    if (!over || !task) {
      setDragCols(null);
      return;
    }
    const to = containerOf(over.id, base);
    if (!to) {
      setDragCols(null);
      return;
    }
    let list = base[to];
    const oldIndex = list.indexOf(task.id);
    const overIndex = list.indexOf(String(over.id));
    if (oldIndex >= 0 && overIndex >= 0 && oldIndex !== overIndex) list = arrayMove(list, oldIndex, overIndex);
    const finalCols = { ...base, [to]: list };
    const idx = list.indexOf(task.id);
    const prevId = idx > 0 ? list[idx - 1] : null;
    const nextId = idx < list.length - 1 ? list[idx + 1] : null;
    // nothing changed: same column and same neighbours as before
    const before = derived[laneOf(task.status)];
    const bIdx = before.indexOf(task.id);
    if (to === laneOf(task.status) && before[bIdx - 1] === (prevId ?? undefined) && before[bIdx + 1] === (nextId ?? undefined)) {
      setDragCols(null);
      return;
    }
    const position = positionBetween(prevId ? (byId.get(prevId)?.position ?? null) : null, nextId ? (byId.get(nextId)?.position ?? null) : null);
    setDragCols(finalCols); // keep the new order on screen until the server answers
    const token = ++pending.current;
    move.mutate(
      { id: task.id, status: statusIn(task, to), position },
      {
        onSuccess: () => undoMove(task, to),
        onSettled: () => {
          if (pending.current === token) setDragCols((cur) => (cur === finalCols ? null : cur));
        },
      },
    );
  };

  const onDragCancel = () => {
    finish();
    setDragCols(null);
  };

  const active = activeId ? byId.get(activeId) : undefined;

  // screen reader messages with task titles and column names (A13)
  const titleOf = (id: UniqueIdentifier) => byId.get(String(id))?.title ?? "the task";
  const columnOf = (id: UniqueIdentifier | undefined) => {
    if (id === undefined) return "";
    const c = containerOf(id, dragCols ?? derived);
    return c ? TASK_STATUS_LABELS[c] : "";
  };
  const announcements: Announcements = {
    onDragStart: ({ active }) => `Picked up “${titleOf(active.id)}” in ${columnOf(active.id)}.`,
    onDragOver: ({ active, over }) => (over ? `“${titleOf(active.id)}” is over ${columnOf(over.id)}.` : `“${titleOf(active.id)}” is not over a column.`),
    onDragEnd: ({ active, over }) => (over ? `Dropped “${titleOf(active.id)}” in ${columnOf(over.id)}.` : `Dropped “${titleOf(active.id)}”. It did not move.`),
    onDragCancel: ({ active }) => `Moving “${titleOf(active.id)}” was cancelled. It is back in its place.`,
  };

  return (
    <div>
      {move.error && <ErrorBox className="mb-3" error={`Could not move the task: ${errorMessage(move.error)}`} />}
      <p className="sr-only" aria-live="polite">
        {live}
      </p>
      <MoveContext.Provider value={canWrite ? { move: moveBy, lanes } : null}>
      <DndContext
        sensors={sensors}
        collisionDetection={closestCorners}
        onDragStart={onDragStart}
        onDragOver={onDragOver}
        onDragEnd={onDragEnd}
        onDragCancel={onDragCancel}
        accessibility={{
          announcements,
          screenReaderInstructions: {
            draggable: "To move a task, press Space or Enter on its handle, use the arrow keys, then press Space or Enter again to drop it. Escape cancels. You can also use the Move menu, or the [ and ] keys on a card.",
          },
        }}
      >
        <div className="pb-3">
          {/* three lanes side by side; on phones one list grouped by status (no side scroll) */}
          <div className="flex flex-col gap-6 md:grid md:grid-cols-3 md:gap-5">
            {lanes.map((status) => (
              <Column
                key={status}
                projectSlug={projectSlug}
                status={status}
                ids={cols[status]}
                byId={byId}
                canWrite={canWrite}
                newTaskDefaults={newTaskDefaults}
              />
            ))}
          </div>
        </div>
        <DragOverlay dropAnimation={{ duration: 150, easing: "ease-out" }}>{active ? <TaskCard task={active} projectSlug={projectSlug} overlay /> : null}</DragOverlay>
      </DndContext>
      </MoveContext.Provider>
    </div>
  );
}

function Column({
  projectSlug,
  status,
  ids,
  byId,
  canWrite,
  newTaskDefaults,
}: {
  projectSlug: string;
  status: TaskStatus;
  ids: string[];
  byId: Map<string, Task>;
  canWrite: boolean;
  newTaskDefaults?: Partial<Task>;
}) {
  const { setNodeRef, isOver } = useDroppable({ id: status, disabled: !canWrite });
  const [adding, setAdding] = useState(false);
  const [showOlder, setShowOlder] = useState(false);
  const shown = status === "done" && !showOlder ? visibleDone(ids, byId) : ids;
  const hidden = ids.length - shown.length;
  return (
    <section aria-label={TASK_STATUS_LABELS[status]} className="flex min-w-0 flex-col">
      <h2 className="mb-2 flex items-center gap-2 px-1 text-sm font-semibold text-fg">
        {TASK_STATUS_LABELS[status]}
        <span className="text-xs font-normal text-muted tabular-nums">{ids.length}</span>
      </h2>
      <div ref={setNodeRef} className={clsx("flex min-h-16 flex-1 flex-col gap-1.5 rounded-lg p-1 transition-colors", isOver && "bg-accent-soft/40")}>
        <SortableContext items={shown} strategy={verticalListSortingStrategy} disabled={!canWrite}>
          {shown.map((id) => {
            const t = byId.get(id);
            return t ? <SortableCard key={id} task={t} projectSlug={projectSlug} canWrite={canWrite} /> : null;
          })}
        </SortableContext>
        {hidden > 0 && (
          <button type="button" onClick={() => setShowOlder(true)} className="rounded-control px-2 py-1.5 text-left text-meta text-muted hover:bg-subtle hover:text-fg">
            Show older ({hidden})
          </button>
        )}
        {ids.length === 0 && !adding && <p className="px-2 py-3 text-xs text-muted">{status === "done" ? "Nothing done yet." : "Nothing here."}</p>}
        {adding && <QuickAdd projectSlug={projectSlug} status={status} defaults={newTaskDefaults} onClose={() => setAdding(false)} />}
        {canWrite && !adding && status !== "done" && (
          <button type="button" onClick={() => setAdding(true)} className="flex items-center gap-1.5 rounded-md px-2 py-1.5 text-left text-xs text-muted hover:bg-subtle hover:text-fg">
            <Plus size={13} aria-hidden /> Add a task
          </button>
        )}
      </div>
    </section>
  );
}

/** Inline "type a title, press Enter" box at the bottom of a column. Stays open for the next one. */
function QuickAdd({ projectSlug, status, defaults, onClose }: { projectSlug: string; status: TaskStatus; defaults?: Partial<Task>; onClose: () => void }) {
  const create = useCreateTask(projectSlug);
  const [title, setTitle] = useState("");
  const submit = () => {
    const t = title.trim();
    if (!t) return onClose();
    create.mutate(
      {
        title: t,
        status,
        stage: defaults?.stage ?? null,
        priority: defaults?.priority,
        assignee_user_id: defaults?.assignee_user_id ?? null,
        assignee_agent_id: defaults?.assignee_agent_id ?? null,
        labels: defaults?.labels,
      },
      { onSuccess: () => setTitle("") },
    );
  };
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit();
    } else if (e.key === "Escape") onClose();
  };
  return (
    <div className="rounded-md border border-accent/50 bg-surface p-2 shadow-sm">
      <textarea
        autoFocus
        rows={2}
        value={title}
        onChange={(e) => setTitle(e.target.value)}
        onKeyDown={onKey}
        placeholder="Task title, then Enter"
        aria-label="New task title"
        className="w-full resize-none bg-transparent text-sm text-fg placeholder:text-muted focus:outline-none"
        disabled={create.isPending}
      />
      {create.error && <p className="mt-1 text-xs text-danger">{errorMessage(create.error)}</p>}
      <div className="mt-1 flex items-center justify-between">
        <span className="text-meta text-muted">Enter to add · Esc to close</span>
        <button type="button" onClick={onClose} className="rounded p-0.5 text-muted hover:text-fg" aria-label="Close">
          <X size={14} />
        </button>
      </div>
    </div>
  );
}

function SortableCard({ task, projectSlug, canWrite }: { task: Task; projectSlug: string; canWrite: boolean }) {
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } = useSortable({ id: task.id, disabled: !canWrite });
  const style = { transform: CSS.Translate.toString(transform), transition };
  const ctx = useContext(MoveContext);
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    // [ and ] move the focused card one column left / right (A13)
    if (!ctx || isTyping(e.nativeEvent) || (e.key !== "[" && e.key !== "]")) return;
    const i = ctx.lanes.indexOf(laneOf(task.status));
    const to = ctx.lanes[i + (e.key === "]" ? 1 : -1)];
    if (!to) return;
    e.preventDefault();
    ctx.move(task, to, "end");
  };
  return (
    <div ref={setNodeRef} style={style} onKeyDown={onKeyDown} className={clsx(isDragging && "opacity-40")}>
      <TaskCard
        task={task}
        projectSlug={projectSlug}
        handle={
          canWrite ? (
            <button
              type="button"
              ref={setActivatorNodeRef}
              {...attributes}
              {...listeners}
              aria-label={`Drag “${task.title}”`}
              className={clsx(
                "pointer-fine:opacity-0 absolute top-2 left-0 group-hover:opacity-100 focus-visible:opacity-100",
                "z-10 flex h-6 w-5 shrink-0 cursor-grab touch-none items-center justify-center rounded text-muted hover:bg-subtle hover:text-fg active:cursor-grabbing",
              )}
            >
              <GripVertical size={14} aria-hidden />
            </button>
          ) : undefined
        }
      />
    </div>
  );
}

function MoveMenu({ task }: { task: Task }) {
  const ctx = useContext(MoveContext);
  if (!ctx) return null;
  const moveBy = ctx.move;
  const lane = laneOf(task.status);
  const items: MenuItem[] = [
    { heading: "Move to" },
    ...ctx.lanes.filter((st) => st !== lane).map((st) => ({ label: TASK_STATUS_LABELS[st], icon: <MoveRight size={14} aria-hidden />, onClick: () => moveBy(task, st, "end") })),
    { divider: true },
    { label: "Move to the top", icon: <ChevronsUp size={14} aria-hidden />, onClick: () => moveBy(task, lane, "top") },
    { label: "Move up", icon: <ArrowUp size={14} aria-hidden />, onClick: () => moveBy(task, lane, "up") },
    { label: "Move down", icon: <ArrowDown size={14} aria-hidden />, onClick: () => moveBy(task, lane, "down") },
  ];
  return (
    <Menu
      label={`Move “${task.title}”`}
      className="relative z-10"
      trigger={
        <span className="flex h-6 w-6 items-center justify-center rounded text-muted group-hover:opacity-100 group-focus-within:opacity-100 hover:bg-subtle hover:text-fg pointer-fine:opacity-0">
          <Ellipsis size={14} aria-hidden />
        </span>
      }
      items={items}
    />
  );
}

/**
 * One card. The title is the only link and covers the card (a "stretched" link), so the card has
 * no nested controls: the drag handle and the Move menu sit above the link as siblings. Below the
 * title, one quiet line: number, a "Backlog"/"Review" tag, priority (if not normal), due date and
 * the assignee. Stage and labels are on the task page.
 */
export function TaskCard({ task, projectSlug, overlay, handle }: { task: Task; projectSlug: string; overlay?: boolean; handle?: ReactNode }) {
  const url = `/p/${projectSlug}/tasks/${task.number}`;
  const done = task.status === "done";
  // the agent state of a task an agent works on ("Waiting for you"): one request per board
  const doing = useDoingNow(projectSlug, task.status === "doing" && !!task.assignee_agent_id);
  const agentState = doing.data?.task_states?.[task.id];
  return (
    <article
      className={clsx(
        "group relative rounded-md border border-line bg-surface px-2.5 py-2 text-sm transition-shadow hover:border-line-strong hover:shadow-xs focus-within:ring-2 focus-within:ring-accent/30",
        overlay && "rotate-1 cursor-grabbing shadow-lg ring-1 ring-accent/30",
      )}
    >
      <div className="flex items-start gap-1">
        {handle}
        {overlay ? (
          <span className="min-w-0 flex-1 font-medium break-words text-fg">{task.title}</span>
        ) : (
          <Link to={url} className={clsx("min-w-0 flex-1 font-medium break-words after:absolute after:inset-0 after:rounded-md hover:text-accent focus-visible:outline-none", done ? "text-muted" : "text-fg")}>
            {task.title}
          </Link>
        )}
        {!overlay && <MoveMenu task={task} />}
      </div>
      <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-meta text-muted">
        <span>
          {done && <CheckCircle2 size={12} className="mr-0.5 inline-block -translate-y-px text-ok" aria-label="Done" />}#{task.number}
        </span>
        {(task.status === "backlog" || task.status === "review") && <span className="rounded bg-subtle px-1.5 py-px text-meta text-muted">{TASK_STATUS_LABELS[task.status]}</span>}
        {task.priority !== "normal" && <PriorityBadge priority={task.priority} />}
        <DueDate task={task} />
        {agentState && <AgentStateChip state={agentState.state} label={agentState.label} personId={agentState.person?.id} title={agentState.note || undefined} />}
        <span className="ml-auto">
          <AssigneeAvatar actor={task.assignee} />
        </span>
      </div>
    </article>
  );
}
