/** Shared pieces of the tasks and decisions pages (module D). */
import { FormattingHelp } from "@/pages/docs/FormattingHelp";
import clsx from "clsx";
import { ArrowDown, ArrowUp, Bot, CalendarClock, History } from "lucide-react";
import { useState, type ReactNode } from "react";
import { STAGES, useEvents, useMe, type ActorRef } from "@/api/core";
import { errorMessage } from "@/api/client";
import {
  PRIORITIES,
  TASK_STATUSES,
  TASK_STATUS_LABELS,
  useAssignees,
  useCreateTask,
  type Assignees,
  type Priority,
  type Task,
  type TaskInput,
  type TaskStatus,
} from "@/api/tasks";
import { ActorBadge, Avatar, Badge, Button, ErrorBox, Input, MentionTextarea, Modal, Select, Spinner, TimeAgo, formatDate } from "@/components";
import type { Stage } from "@/api/core";

// ---------------------------------------------------------------- assignee helpers

/** Assignee value for selects: "" (nobody), "u:<user id>" or "a:<agent id>". */
export function assigneeValue(task: Pick<Task, "assignee_user_id" | "assignee_agent_id">): string {
  if (task.assignee_agent_id) return `a:${task.assignee_agent_id}`;
  if (task.assignee_user_id) return `u:${task.assignee_user_id}`;
  return "";
}

export function assigneeFields(value: string): { assignee_user_id: string | null; assignee_agent_id: string | null } {
  if (value.startsWith("a:")) return { assignee_user_id: null, assignee_agent_id: value.slice(2) };
  if (value.startsWith("u:")) return { assignee_user_id: value.slice(2), assignee_agent_id: null };
  return { assignee_user_id: null, assignee_agent_id: null };
}

export function assigneeOptions(data: Assignees | undefined, current?: Task) {
  const opts: { value: string; label: string }[] = [];
  for (const u of data?.users ?? []) opts.push({ value: `u:${u.id}`, label: u.name });
  for (const a of data?.agents ?? []) opts.push({ value: `a:${a.id}`, label: `${a.name} (for ${a.owner.name})` });
  // keep the current assignee visible even if they left the project
  if (current?.assignee && !opts.some((o) => o.value === assigneeValue(current))) {
    const a = current.assignee;
    opts.push({ value: assigneeValue(current), label: a.agent ? `${a.agent.name} (for ${a.user?.name ?? "?"})` : (a.user?.name ?? "?") });
  }
  return opts;
}

/** Small avatar (person) or bot icon (agent) for an assignee. */
export function AssigneeAvatar({ actor, size = 20 }: { actor: ActorRef | null; size?: number }) {
  if (!actor) return null;
  const title = actor.agent ? `${actor.agent.name} (for ${actor.user?.name ?? "someone"})` : (actor.user?.name ?? "");
  if (actor.agent)
    return (
      <span title={title} className="relative inline-flex shrink-0 items-center justify-center rounded-full bg-violet-soft text-violet" style={{ width: size, height: size }}>
        <Bot size={size * 0.65} aria-hidden />
        <span className="sr-only">{title}</span>
      </span>
    );
  return (
    <span title={title} className="relative inline-flex shrink-0">
      <Avatar name={actor.user?.name ?? "?"} size={size} />
      <span className="sr-only">{title}</span>
    </span>
  );
}

// ---------------------------------------------------------------- small badges

export function PriorityBadge({ priority, showNormal = false }: { priority: Priority; showNormal?: boolean }) {
  if (priority === "high")
    return (
      <Badge tone="warn" icon={<ArrowUp size={11} aria-hidden />}>
        high
      </Badge>
    );
  if (priority === "low")
    return (
      <Badge tone="neutral" icon={<ArrowDown size={11} aria-hidden />}>
        low
      </Badge>
    );
  return showNormal ? <Badge>normal</Badge> : null;
}

export function isOverdue(task: Pick<Task, "due_date" | "status">): boolean {
  if (!task.due_date || task.status === "done") return false;
  const today = new Date();
  const iso = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
  return task.due_date < iso;
}

/** Due date as a short label; red when overdue. */
export function DueDate({ task, className }: { task: Pick<Task, "due_date" | "status">; className?: string }) {
  if (!task.due_date) return null;
  const late = isOverdue(task);
  return (
    <span className={clsx("inline-flex items-center gap-1 text-xs", late ? "font-medium text-danger" : "text-muted", className)} title={late ? "Overdue" : "Due date"}>
      <CalendarClock size={12} aria-hidden />
      {formatDate(task.due_date + "T00:00:00", "d MMM")}
    </span>
  );
}

export function LabelChips({ labels, className }: { labels: string[]; className?: string }) {
  if (!labels.length) return null;
  return (
    <span className={clsx("flex flex-wrap gap-1", className)}>
      {labels.map((l) => (
        <span key={l} className="rounded bg-subtle px-1.5 py-px text-meta text-muted">
          {l}
        </span>
      ))}
    </span>
  );
}

export function parseLabels(text: string): string[] {
  return [...new Set(text.split(",").map((s) => s.trim().toLowerCase()).filter(Boolean))];
}

export const statusOptions = TASK_STATUSES.map((s) => ({ value: s, label: TASK_STATUS_LABELS[s] }));
export const priorityOptions = PRIORITIES.map((p) => ({ value: p, label: p[0].toUpperCase() + p.slice(1) }));
export const stageOptions = STAGES.map((s) => ({ value: s, label: s }));

// ---------------------------------------------------------------- new task modal

export function NewTaskModal({
  open,
  onClose,
  projectSlug,
  defaultStatus = "todo",
  sourceMeetingId,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  projectSlug: string;
  defaultStatus?: TaskStatus;
  sourceMeetingId?: string;
  onCreated?: (task: Task) => void;
}) {
  const create = useCreateTask(projectSlug);
  const { data: assignees } = useAssignees(projectSlug);
  const empty = { title: "", body: "", status: defaultStatus as TaskStatus, priority: "normal" as Priority, stage: "", assignee: "", due: "", labels: "" };
  const [f, setF] = useState(empty);
  const set = (patch: Partial<typeof empty>) => setF((prev) => ({ ...prev, ...patch }));
  const close = () => {
    setF({ ...empty });
    create.reset();
    onClose();
  };
  const submit = () => {
    if (!f.title.trim()) return;
    const body: TaskInput = {
      title: f.title.trim(),
      body: f.body,
      status: f.status,
      priority: f.priority,
      stage: (f.stage || null) as Stage | null,
      due_date: f.due || null,
      labels: parseLabels(f.labels),
      source_meeting_id: sourceMeetingId ?? null,
      ...assigneeFields(f.assignee),
    };
    create.mutate(body, {
      onSuccess: (task) => {
        onCreated?.(task);
        close();
      },
    });
  };
  return (
    <Modal
      open={open}
      onClose={close}
      title="New task"
      size="lg"
      footer={
        <>
          <Button variant="ghost" onClick={close}>
            Cancel
          </Button>
          <Button variant="primary" onClick={submit} loading={create.isPending} disabled={!f.title.trim()}>
            Create task
          </Button>
        </>
      }
    >
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) submit();
        }}
      >
        <Input label="Title" value={f.title} onChange={(e) => set({ title: e.target.value })} placeholder="What needs to be done?" autoFocus />
        <MentionTextarea
          projectSlug={projectSlug}
          label="Details"
          hint={<>Markdown works. <FormattingHelp /></>}
          rows={5}
          value={f.body}
          onChange={(e) => set({ body: e.target.value })}
        />
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <Select label="Status" value={f.status} onChange={(e) => set({ status: e.target.value as TaskStatus })} options={statusOptions} />
          <Select label="Priority" value={f.priority} onChange={(e) => set({ priority: e.target.value as Priority })} options={priorityOptions} />
          <Select label="Stage" value={f.stage} onChange={(e) => set({ stage: e.target.value })} options={stageOptions} placeholder="No stage" />
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <Select label="Assignee" value={f.assignee} onChange={(e) => set({ assignee: e.target.value })} options={assigneeOptions(assignees)} placeholder="Nobody" />
          <Input label="Due date" type="date" value={f.due} onChange={(e) => set({ due: e.target.value })} />
          <Input label="Labels" value={f.labels} onChange={(e) => set({ labels: e.target.value })} placeholder="e.g. paper, gpu" hint="Separate with commas" />
        </div>
        {create.error && <ErrorBox error={errorMessage(create.error)} />}
        <button type="submit" className="hidden" />
      </form>
    </Modal>
  );
}

// ---------------------------------------------------------------- history

/** The event log of one entity (newest first). */
export function EntityHistory({ projectSlug, entityType, entityId }: { projectSlug: string; entityType: string; entityId: string }) {
  const [limit, setLimit] = useState(20);
  const { data, isLoading, error } = useEvents(projectSlug, { entity_type: entityType, entity_id: entityId, limit });
  return (
    <section>
      <h2 className="mb-3 flex items-center gap-1.5 text-sm font-semibold text-fg">
        <History size={15} aria-hidden /> History
      </h2>
      {isLoading && <Spinner label="Loading history…" />}
      {error && <ErrorBox error={error} />}
      {data && data.items.length === 0 && <p className="text-sm text-muted">No history yet.</p>}
      {data && data.items.length > 0 && (
        <ol className="relative space-y-3 border-l border-line pl-4">
          {data.items.map((ev) => (
            <li key={ev.id} className="relative text-sm">
              <span className="absolute -left-[21px] top-1.5 h-2 w-2 rounded-full border border-line-strong bg-surface" aria-hidden />
              <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                <ActorBadge actor={ev.actor} size="sm" />
                <TimeAgo date={ev.ts} className="text-xs text-muted" />
              </div>
              <p className="mt-0.5 break-words text-muted">{ev.summary}</p>
            </li>
          ))}
        </ol>
      )}
      {data && data.total > data.items.length && (
        <Button size="sm" variant="ghost" className="mt-3" onClick={() => setLimit((l) => l + 30)}>
          Show older events
        </Button>
      )}
    </section>
  );
}

/** "Signed in user's id" or null; small wrapper so pages read clearly. */
export function useMyUserId(): string | null {
  const { data } = useMe();
  return data?.user?.id ?? null;
}

/** A label/value row used in the side panel with an editable control. */
export function PropRow({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[6rem_minmax(0,1fr)] items-center gap-2 py-1 text-sm">
      <span className="text-muted">{label}</span>
      <div className="min-w-0">{children}</div>
    </div>
  );
}
