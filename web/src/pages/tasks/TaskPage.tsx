/** One task: description, properties, claim, links, comments and history (module D). */
import { FormattingHelp } from "@/pages/docs/FormattingHelp";
import { Bot, CalendarDays, Check, ChevronDown, Hand, Pencil, Trash, UserRound } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { ApiError, errorMessage } from "@/api/client";
import { useCanWrite, useMe, useProjectSlug, type Stage } from "@/api/core";
import { TASK_STATUS_LABELS, useAssignees, useClaimTask, useDeleteTask, useTask, useUpdateTask, type Priority, type Task, type TaskPatch, type TaskStatus } from "@/api/tasks";
import {
  ActorBadge,
  Button,
  ButtonLink,
  DocumentView,
  EmptyState,
  EntityPageShell,
  ErrorBox,
  Input,
  MentionTextarea,
  Menu,
  Modal,
  PageSpinner,
  StageBadge,
  StatusBadge,
  TimeAgo,
  formatDate,
  type MenuItem,
} from "@/components";
import type { PropertiesPanelProps } from "@/components/PropertiesPanel";
import { useLite } from "@/layout/lite";
import { assigneeFields, assigneeOptions, assigneeValue, DueDate, EntityHistory, isOverdue, LabelChips, parseLabels, PriorityBadge, priorityOptions, stageOptions, statusOptions } from "./shared";

export default function TaskPage() {
  const slug = useProjectSlug();
  const { number } = useParams();
  const { data: task, isLoading, error } = useTask(slug, number);

  if (isLoading) return <PageSpinner label="Loading task…" />;
  if (error || !task) {
    const missing = error instanceof ApiError && error.status === 404;
    return missing ? (
      <EmptyState title="Task not found" action={<ButtonLink to={`/p/${slug}/tasks`}>Back to tasks</ButtonLink>}>
        There is no task #{number} in this project. It may have been deleted.
      </EmptyState>
    ) : (
      <ErrorBox error={error ?? "Could not load the task."} />
    );
  }
  return <TaskView slug={slug} task={task} />;
}

function TaskView({ slug, task }: { slug: string; task: Task }) {
  const canWrite = useCanWrite(slug);
  const key = String(task.number);
  const update = useUpdateTask(slug, key);
  const [editing, setEditing] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [lite] = useLite();
  const { data: me } = useMe();
  const claim = useClaimTask(slug, key);
  const save = (patch: TaskPatch) => update.mutate(patch);
  const properties = useTaskProperties(slug, task, canWrite, save, update.isPending);
  const mine = !!me?.user && task.assignee_user_id === me.user.id && !task.assignee_agent_id;

  return (
    <EntityPageShell
      projectSlug={slug}
      targetType="task"
      targetId={task.id}
      breadcrumbs={[{ label: "Tasks", to: `/p/${slug}/tasks` }, { label: `#${task.number}` }]}
      title={
        <span className={task.status === "done" ? "text-muted line-through decoration-muted/50" : undefined}>
          <span className="mr-2 font-normal text-muted">#{task.number}</span>
          {task.title}
        </span>
      }
      badges={
        <>
          <StatusBadge status={task.status} />
          <PriorityBadge priority={task.priority} />
          <StageBadge stage={task.stage} />
          <DueDate task={task} />
        </>
      }
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-1">
          Created by <ActorBadge actor={task.created_by} size="sm" /> <TimeAgo date={task.created_at} />
        </span>
      }
      actions={
        canWrite && (
          <>
            <ClaimButton slug={slug} task={task} />
            {task.status !== "done" ? (
              <Button size="md" icon={<Check size={15} />} onClick={() => save({ status: "done" })} loading={update.isPending && update.variables?.status === "done"}>
                Mark done
              </Button>
            ) : (
              <Button size="md" onClick={() => save({ status: "todo" })}>
                Reopen
              </Button>
            )}
          </>
        )
      }
      moreItems={
        canWrite
          ? [
              ...(lite ? [] : [{ label: "Edit title and details", icon: <Pencil size={14} />, onClick: () => setEditing(true) }, { divider: true as const }]),
              { label: "Delete task", icon: <Trash size={14} />, danger: true, onClick: () => setConfirmDelete(true) },
            ]
          : undefined
      }
      liteActions={
        canWrite &&
        !editing && (
          <Button icon={<Pencil size={15} />} onClick={() => setEditing(true)}>
            Edit
          </Button>
        )
      }
      liteMoreItems={
        canWrite
          ? [
              task.status !== "done"
                ? { label: "Mark done", icon: <Check size={14} />, onClick: () => save({ status: "done" }) }
                : { label: "Reopen", icon: <Check size={14} />, onClick: () => save({ status: "todo" }) },
              ...(me?.user && !mine ? [{ label: "Assign to me", icon: <UserRound size={14} />, onClick: () => claim.mutate({}) }] : []),
            ]
          : undefined
      }
      properties={properties}
      side={lite ? <EntityHistory projectSlug={slug} entityType="task" entityId={task.id} /> : undefined}
    >
      {update.error && <ErrorBox error={errorMessage(update.error)} />}
      {claim.error && <ErrorBox error={errorMessage(claim.error)} />}
      {editing ? (
        <EditTask slug={slug} task={task} onDone={() => setEditing(false)} />
      ) : (
        <section className="group relative">
          {task.body.trim() ? (
            <DocumentView
              projectSlug={slug}
              markdown={task.body}
              target={{ type: "task", id: task.id }}
              variant="plain"
              editable={canWrite}
              onEdit={(body) => update.mutateAsync({ body })}
              showEdit={false}
              lite={lite}
            />
          ) : (
            <div className={lite ? "text-sm text-muted" : "rounded-lg border border-dashed border-line px-4 py-6 text-center text-sm text-muted"}>
              No details yet.
              {canWrite && (
                <>
                  {" "}
                  <button type="button" className="font-medium text-accent hover:underline" onClick={() => setEditing(true)}>
                    Add details
                  </button>
                </>
              )}
            </div>
          )}
          {canWrite && task.body.trim() && !lite && (
            <Button size="sm" variant="ghost" icon={<Pencil size={13} />} className="mt-2" onClick={() => setEditing(true)}>
              Edit
            </Button>
          )}
        </section>
      )}
      {!lite && (
        <div className="border-t border-line pt-6">
          <EntityHistory projectSlug={slug} entityType="task" entityId={task.id} />
        </div>
      )}
      <DeleteTaskModal slug={slug} task={task} open={confirmDelete} onClose={() => setConfirmDelete(false)} />
    </EntityPageShell>
  );
}

function EditTask({ slug, task, onDone }: { slug: string; task: Task; onDone: () => void }) {
  const update = useUpdateTask(slug, String(task.number));
  const [title, setTitle] = useState(task.title);
  const [body, setBody] = useState(task.body);
  const submit = () => update.mutate({ title: title.trim(), body }, { onSuccess: onDone });
  return (
    <form
      className="space-y-3 rounded-lg border border-line bg-surface p-4"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) submit();
        if (e.key === "Escape") onDone();
      }}
    >
      <Input label="Title" value={title} onChange={(e) => setTitle(e.target.value)} autoFocus />
      <MentionTextarea projectSlug={slug} label="Details" hint={<>Markdown works. Ctrl/⌘ + Enter saves. <FormattingHelp /></>} rows={10} value={body} onChange={(e) => setBody(e.target.value)} />
      {update.error && <ErrorBox error={errorMessage(update.error)} />}
      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" loading={update.isPending} disabled={!title.trim()}>
          Save
        </Button>
      </div>
    </form>
  );
}

/** "Claim" = assign the task to me, or to one of my agents. */
function ClaimButton({ slug, task }: { slug: string; task: Task }) {
  const { data: me } = useMe();
  const { data: assignees } = useAssignees(slug);
  const claim = useClaimTask(slug, String(task.number));
  const myId = me?.user?.id;
  if (!myId) return null;
  const myAgents = (assignees?.agents ?? []).filter((a) => a.owner.id === myId);
  const mineNow = task.assignee_user_id === myId && !task.assignee_agent_id;
  const start = task.status === "backlog" || task.status === "todo";
  const items: MenuItem[] = [
    { heading: "Assign to" },
    { label: mineNow ? "Me (already)" : "Me", icon: <UserRound size={14} />, onClick: () => claim.mutate({}) },
    ...(start ? [{ label: "Me, and start now", icon: <Hand size={14} />, onClick: () => claim.mutate({ start: true }) }] : []),
    ...(myAgents.length
      ? ([{ divider: true }, { heading: "My agents" }] as MenuItem[]).concat(
          myAgents.map((a) => ({
            label: task.assignee_agent_id === a.id ? `${a.name} (already)` : a.name,
            icon: <Bot size={14} />,
            onClick: () => claim.mutate({ agent_id: a.id }),
          })),
        )
      : []),
  ];
  return (
    <>
      <Menu
        label="Claim this task"
        trigger={
          <span className="inline-flex h-9 items-center gap-1.5 rounded-md bg-accent px-3.5 text-sm font-medium text-accent-fg shadow-sm hover:bg-accent-hover">
            <Hand size={15} aria-hidden /> Claim <ChevronDown size={14} aria-hidden />
          </span>
        }
        items={items}
      />
      {claim.error && <span className="text-xs text-danger">{errorMessage(claim.error)}</span>}
    </>
  );
}

/** The properties box (Full: side column; Lite: status in the header, assignee, priority and due date under the title). */
function useTaskProperties(slug: string, task: Task, canWrite: boolean, onSave: (p: TaskPatch) => void, saving: boolean): PropertiesPanelProps {
  const { data: assignees } = useAssignees(slug);
  return {
      title: "Task properties",
      canEdit: canWrite,
      saving,
      rows: [
        { label: "Status", value: <StatusBadge status={task.status} />, edit: { type: "select", value: task.status, options: statusOptions, onChange: (v) => onSave({ status: v as TaskStatus }) } },
        {
          label: "Assignee",
          inline: true,
          value: task.assignee ? <ActorBadge actor={task.assignee} size="sm" /> : <span className="text-muted">Nobody</span>,
          edit: { type: "select", value: assigneeValue(task), options: assigneeOptions(assignees, task), placeholder: "Nobody", onChange: (v) => onSave(assigneeFields(v)) },
        },
        // Lite: the default "normal" priority is not shown under the title (it is in Details)
        { label: "Priority", inline: task.priority !== "normal", value: <PriorityBadge priority={task.priority} showNormal />, edit: { type: "select", value: task.priority, options: priorityOptions, onChange: (v) => onSave({ priority: v as Priority }) } },
        {
          label: "Stage",
          value: task.stage ? <StageBadge stage={task.stage} /> : <span className="text-muted">No stage</span>,
          edit: { type: "select", value: task.stage ?? "", options: stageOptions, placeholder: "No stage", onChange: (v) => onSave({ stage: (v || null) as Stage | null }) },
        },
        {
          label: "Due date",
          inline: true,
          value: task.due_date ? <span className={isOverdue(task) ? "text-danger" : undefined}>{formatDate(task.due_date + "T00:00:00")}</span> : undefined,
          edit: { type: "date", value: task.due_date ?? "", onChange: (v) => onSave({ due_date: v || null }) },
        },
        {
          label: "Labels",
          value: task.labels.length ? <LabelChips labels={task.labels} /> : undefined,
          edit: {
            type: "text",
            value: task.labels.join(", "),
            placeholder: "e.g. paper, gpu",
            onChange: (v) => {
              const next = parseLabels(v);
              if (next.join(",") !== task.labels.join(",")) onSave({ labels: next });
            },
          },
        },
      ],
      footer: (
        <>
          {task.source_meeting && (
            <p className="flex items-center gap-1">
              <CalendarDays size={12} aria-hidden /> From meeting{" "}
              <Link to={`/p/${slug}/meetings/${task.source_meeting.id}`} className="font-medium text-accent hover:underline">
                {task.source_meeting.title}
              </Link>
            </p>
          )}
          <p>
            Updated <TimeAgo date={task.updated_at} /> · in {TASK_STATUS_LABELS[task.status].toLowerCase()}
          </p>
        </>
      ),
  };
}

function DeleteTaskModal({ slug, task, open, onClose }: { slug: string; task: Task; open: boolean; onClose: () => void }) {
  const del = useDeleteTask(slug);
  const navigate = useNavigate();
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Delete this task?"
      size="sm"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="danger" loading={del.isPending} onClick={() => del.mutate(task.id, { onSuccess: () => navigate(`/p/${slug}/tasks`, { replace: true }) })}>
            Delete task
          </Button>
        </>
      }
    >
      <p className="text-sm text-muted">
        Task #{task.number} “{task.title}” and its links will be removed. The project log keeps a record that it existed. If the work is finished, mark it done instead.
      </p>
      {del.error && <ErrorBox className="mt-3" error={errorMessage(del.error)} />}
    </Modal>
  );
}
