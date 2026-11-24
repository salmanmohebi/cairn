import clsx from "clsx";
import { CalendarDays, CheckSquare, FileText, Gavel, MoreHorizontal, Pencil, Sparkles, Trash2, Users } from "lucide-react";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { ApiError } from "@/api/client";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useDeleteMeeting, useExtractMeeting, useMeeting, useUpdateMeeting, type ExtractedItem, type Meeting, type ParsedItem } from "@/api/docs";
import {
  ActorBadge,
  Avatar,
  Badge,
  Button,
  ButtonLink,
  Card,
  EmptyState,
  DocumentView,
  ErrorBox,
  formatDate,
  Input,
  Menu,
  Modal,
  PageSpinner,
  SideProp,
  Spinner,
  StatusBadge,
  Tabs,
  TimeAgo,
  useTabParam,
} from "@/components";
import { DocShell } from "./DocLayout";
import { LazyMarkdownEditor as MarkdownEditor } from "@/components/LazyMarkdownEditor";
import { ConfirmDialog } from "./shared";
import { useLite } from "@/layout/lite";

/** "2026-11-03" as a local date (new Date("2026-11-03") would be UTC midnight). */
export function localDate(iso: string): Date {
  return new Date(`${iso.slice(0, 10)}T00:00:00`);
}

export function meetingTitle(m: Pick<Meeting, "title" | "date">): string {
  return m.title || `Meeting on ${formatDate(localDate(m.date), "EEE d MMM yyyy")}`;
}

export default function MeetingPage() {
  const slug = useProjectSlug();
  const { meetingId } = useParams();
  const { data: m, isLoading, error } = useMeeting(slug, meetingId);
  const canWrite = useCanWrite(slug);
  const [params, setParams] = useSearchParams();
  const editing = canWrite && params.get("edit") === "1";
  const setEditing = (on: boolean) => {
    const next = new URLSearchParams(params);
    if (on) next.set("edit", "1");
    else next.delete("edit");
    setParams(next, { replace: true });
  };

  if (isLoading) return <PageSpinner />;
  if (error || !m) {
    if (error instanceof ApiError && error.status === 404)
      return (
        <EmptyState icon={<CalendarDays />} title="Meeting not found" action={<ButtonLink to={`/p/${slug}/meetings`}>All meetings</ButtonLink>}>
          This meeting does not exist or was deleted.
        </EmptyState>
      );
    return <ErrorBox error={error ?? "Could not load this meeting."} />;
  }
  return <MeetingView m={m} slug={slug} canWrite={canWrite} editing={editing} setEditing={setEditing} />;
}

function MeetingView({ m, slug, canWrite, editing, setEditing }: { m: Meeting; slug: string; canWrite: boolean; editing: boolean; setEditing: (on: boolean) => void }) {
  const navigate = useNavigate();
  const [tab, setTab] = useTabParam("notes");
  const [extractOpen, setExtractOpen] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const del = useDeleteMeeting(slug);
  const update = useUpdateMeeting(slug, m.id);
  const extracted = m.tasks.length + m.decisions.length;
  const target = useMemo(() => ({ type: "meeting", id: m.id }), [m.id]);
  const saveNotes = useCallback((notes: string) => update.mutateAsync({ notes }), [update]);
  const [lite] = useLite();

  return (
    <DocShell
      projectSlug={slug}
      targetType="meeting"
      targetId={m.id}
      title={meetingTitle(m)}
      badges={m.has_raw ? <Badge tone="neutral">pasted minutes</Badge> : undefined}
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-x-2">
          <span className="inline-flex items-center gap-1">
            <CalendarDays size={13} aria-hidden /> {formatDate(localDate(m.date), "EEEE d MMMM yyyy")}
          </span>
          {m.attendees.length > 0 && (
            <span className="inline-flex items-center gap-1" title={m.attendees.join(", ")}>
              · <Users size={13} aria-hidden />{" "}
              {lite && m.attendees.length <= 4 ? m.attendees.join(", ") : `${m.attendees.length} attendee${m.attendees.length === 1 ? "" : "s"}`}
            </span>
          )}
        </span>
      }
      breadcrumbs={[{ label: "Meetings", to: `/p/${slug}/meetings` }, { label: meetingTitle(m) }]}
      actions={
        canWrite && (
          <>
            {!editing && (
              <Button icon={<Pencil size={15} />} onClick={() => setEditing(true)} title="Edit the title, date, attendees and notes">
                Edit details
              </Button>
            )}
            <Button variant="primary" icon={<Sparkles size={15} />} onClick={() => setExtractOpen(true)} disabled={editing}>
              Extract items
            </Button>
            <Menu
              label="More actions"
              trigger={
                <span className="inline-flex h-9 w-9 items-center justify-center rounded-md border border-line bg-surface text-muted hover:bg-subtle hover:text-fg">
                  <MoreHorizontal size={16} />
                </span>
              }
              items={[{ label: "Delete meeting", icon: <Trash2 size={14} />, danger: true, onClick: () => setConfirmDelete(true) }]}
            />
          </>
        )
      }
      liteActions={
        canWrite &&
        !editing && (
          <Button icon={<Pencil size={15} />} onClick={() => setEditing(true)} title="Edit the title, date, attendees and notes">
            Edit
          </Button>
        )
      }
      liteMoreItems={
        canWrite
          ? [
              ...(editing ? [] : [{ label: "Extract tasks and decisions", icon: <Sparkles size={14} />, onClick: () => setExtractOpen(true) }]),
              { label: "Delete meeting", icon: <Trash2 size={14} />, danger: true, onClick: () => setConfirmDelete(true) },
            ]
          : undefined
      }
      side={
        <section>
          {!lite && <h3 className="mb-1.5 text-xs font-semibold tracking-wide text-muted uppercase">Details</h3>}
          <SideProp label="Date">{formatDate(localDate(m.date))}</SideProp>
          <SideProp label="Tasks">{m.tasks.length}</SideProp>
          <SideProp label="Decisions">{m.decisions.length}</SideProp>
          <SideProp label="Added">
            <TimeAgo date={m.created_at} />
          </SideProp>
          <SideProp label="By">
            <ActorBadge actor={m.created_by} size="sm" />
          </SideProp>
        </section>
      }
      below={
      lite ? (
        <LiteFromMeeting m={m} canWrite={canWrite} />
      ) : (
      <Card
        title="From this meeting"
        actions={
          canWrite &&
          extracted > 0 && (
            <Button size="sm" variant="ghost" icon={<Sparkles size={13} />} onClick={() => setExtractOpen(true)}>
              Extract again
            </Button>
          )
        }
      >
        {extracted === 0 ? (
          <div className="space-y-2 text-sm text-muted">
            <p>No tasks or decisions yet.</p>
            <p>
              Write action items under a <strong className="text-fg">## Action items</strong> heading, one per line (for example <code className="rounded bg-subtle px-1">- Ana: rerun the baseline</code>), and
              decisions as lines that start with <code className="rounded bg-subtle px-1">Decision:</code>. Then press <strong className="text-fg">Extract items</strong>.
            </p>
          </div>
        ) : (
          <div className="grid gap-5 md:grid-cols-2">
            <ExtractedList title="Tasks" icon={<CheckSquare size={14} aria-hidden />} items={m.tasks} empty="No tasks." />
            <ExtractedList title="Decisions" icon={<Gavel size={14} aria-hidden />} items={m.decisions} empty="No decisions." />
          </div>
        )}
      </Card>
      )
      }
    >
      {editing ? (
        <MeetingEditForm m={m} slug={slug} onDone={() => setEditing(false)} />
      ) : (
        <>
          {!lite && m.attendees.length > 0 && (
            <ul className="flex flex-wrap gap-1.5" aria-label="Attendees">
              {m.attendees.map((a) => (
                <li key={a} className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface py-0.5 pr-2.5 pl-0.5 text-sm">
                  <Avatar name={a} size={20} /> {a}
                </li>
              ))}
            </ul>
          )}
          {!lite && m.has_raw && (
            <Tabs
              tabs={[
                { id: "notes", label: "Notes" },
                { id: "raw", label: "Pasted minutes" },
              ]}
              value={tab === "raw" ? "raw" : "notes"}
              onChange={setTab}
            />
          )}
          {!lite && tab === "raw" && m.has_raw ? (
            <pre className="overflow-x-auto rounded-lg border border-line bg-surface p-4 font-mono text-xs leading-5 whitespace-pre-wrap text-fg">{m.raw}</pre>
          ) : (
            <DocumentView
              projectSlug={slug}
              markdown={m.notes}
              target={target}
              editable={canWrite}
              onEdit={saveNotes}
              title={meetingTitle(m)}
              onSourceMode={() => setEditing(true)}
              lite={lite}
              showEdit={!lite}
              empty={
                <EmptyState
                  icon={<FileText />}
                  title="No notes yet"
                  action={
                    canWrite && (
                      <Button variant="primary" icon={<Pencil size={15} />} onClick={() => setEditing(true)}>
                        Write notes
                      </Button>
                    )
                  }
                />
              }
            />
          )}
          {lite && m.has_raw && (
            <details className="group">
              <summary className="inline-flex cursor-pointer list-none items-center gap-1.5 text-sm font-semibold text-muted select-none hover:text-fg [&::-webkit-details-marker]:hidden">
                Pasted minutes
                <span className="font-normal text-accent group-open:hidden">Show</span>
                <span className="hidden font-normal text-accent group-open:inline">Hide</span>
              </summary>
              <pre className="mt-3 overflow-x-auto rounded-lg bg-subtle p-4 font-mono text-xs leading-5 whitespace-pre-wrap text-fg">{m.raw}</pre>
            </details>
          )}
        </>
      )}
      {extractOpen && <ExtractModal m={m} slug={slug} onClose={() => setExtractOpen(false)} />}
      <ConfirmDialog
        open={confirmDelete}
        title="Delete this meeting?"
        loading={del.isPending}
        error={del.error}
        onClose={() => setConfirmDelete(false)}
        onConfirm={() => del.mutate(m.id, { onSuccess: () => navigate(`/p/${slug}/meetings`, { replace: true }) })}
      >
        The notes and their comments will be deleted. Tasks and decisions made from this meeting stay. This cannot be undone.
      </ConfirmDialog>
    </DocShell>
  );
}

/** Lite: what the meeting made, as one plain line ("Made 3 tasks and 1 decision") with the links on demand. */
function LiteFromMeeting({ m, canWrite }: { m: Meeting; canWrite: boolean }) {
  const n = (k: number, one: string) => `${k} ${one}${k === 1 ? "" : "s"}`;
  const items = [...m.tasks, ...m.decisions];
  if (items.length === 0)
    return canWrite ? (
      <p className="text-sm text-muted">
        No tasks or decisions made from this meeting yet. Use <span className="text-fg">…</span> &gt; Extract tasks and decisions.
      </p>
    ) : null;
  const parts = [m.tasks.length ? n(m.tasks.length, "task") : "", m.decisions.length ? n(m.decisions.length, "decision") : ""].filter(Boolean);
  return (
    <details className="group">
      <summary className="inline-flex cursor-pointer list-none items-center gap-1.5 text-sm text-muted select-none hover:text-fg [&::-webkit-details-marker]:hidden">
        Made {parts.join(" and ")} from this meeting.
        <span className="text-accent group-open:hidden">Show</span>
        <span className="hidden text-accent group-open:inline">Hide</span>
      </summary>
      <ul className="mt-2 space-y-1">
        {items.map((it) => (
          <li key={it.id} className="flex items-baseline gap-2 text-sm">
            <span className="w-9 shrink-0 text-right text-xs text-muted tabular-nums">{it.type === "decision" ? `D${it.number}` : `#${it.number}`}</span>
            <Link to={it.url} className="min-w-0 truncate text-accent hover:underline">
              {it.title}
            </Link>
          </li>
        ))}
      </ul>
    </details>
  );
}

function ExtractedList({ title, icon, items, empty }: { title: string; icon: ReactNode; items: ExtractedItem[]; empty: string }) {
  return (
    <div className="min-w-0">
      <h4 className="mb-2 flex items-center gap-1.5 text-xs font-semibold tracking-wide text-muted uppercase">
        {icon} {title} <span className="font-normal">({items.length})</span>
      </h4>
      {items.length === 0 ? (
        <p className="text-sm text-muted">{empty}</p>
      ) : (
        <ul className="space-y-2">
          {items.map((it) => (
            <li key={it.id} className="flex items-start gap-2 text-sm">
              <span className="w-9 shrink-0 pt-px text-right text-xs text-muted tabular-nums">{it.type === "decision" ? `D${it.number}` : `#${it.number}`}</span>
              <div className="min-w-0 flex-1">
                <Link to={it.url} className="font-medium text-fg hover:text-accent hover:underline">
                  {it.title}
                </Link>
                <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-muted">
                  <StatusBadge status={it.status} />
                  {it.assignee ? (
                    <span className="inline-flex items-center gap-1">
                      <Avatar name={it.assignee.name} size={14} /> {it.assignee.name}
                    </span>
                  ) : it.owner_guess ? (
                    <span title="Named in the notes, but not matched to a project member">{it.owner_guess} (in notes)</span>
                  ) : null}
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function MeetingEditForm({ m, slug, onDone }: { m: Meeting; slug: string; onDone: () => void }) {
  const [date, setDate] = useState(m.date);
  const [title, setTitle] = useState(m.title);
  const [attendees, setAttendees] = useState(m.attendees.join(", "));
  const [notes, setNotes] = useState(m.notes);
  const update = useUpdateMeeting(slug, m.id);
  const save = () =>
    update.mutate(
      { date, title: title.trim(), attendees: attendees.split(/[,;\n]/).map((a) => a.trim()).filter(Boolean), notes },
      { onSuccess: onDone },
    );
  const dirty = date !== m.date || title !== m.title || attendees !== m.attendees.join(", ") || notes !== m.notes;
  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        save();
      }}
    >
      <div className="grid gap-4 sm:grid-cols-[10rem_1fr]">
        <Input label="Date" type="date" value={date} onChange={(e) => setDate(e.target.value)} required />
        <Input label="Title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Weekly sync" />
      </div>
      <Input label="Attendees" value={attendees} onChange={(e) => setAttendees(e.target.value)} placeholder="Ana, Ben, Chen" hint="Names separated by commas." />
      <div>
        <p className="mb-1.5 text-sm font-medium text-fg">Notes</p>
        <div className="overflow-hidden rounded-lg border border-line bg-surface focus-within:border-accent focus-within:ring-2 focus-within:ring-accent/20">
          <MarkdownEditor value={notes} onChange={setNotes} projectSlug={slug} minHeight="40vh" onSave={() => dirty && save()} autoFocus ariaLabel="Meeting notes" placeholder="## Notes …" />
        </div>
        <p className="mt-1.5 text-xs text-muted">
          Action items go under <code>## Action items</code>, one per line, e.g. <code>- Ana: rerun the baseline by 2026-12-01</code>. Decisions are lines that start with <code>Decision:</code>.
        </p>
      </div>
      {update.error ? <ErrorBox error={update.error} /> : null}
      <div className="flex justify-end gap-2">
        <Button variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" variant="primary" loading={update.isPending} disabled={!dirty || !date}>
          Save notes
        </Button>
      </div>
    </form>
  );
}

function ExtractModal({ m, slug, onClose }: { m: Meeting; slug: string; onClose: () => void }) {
  const preview = useExtractMeeting(slug, m.id);
  const run = useExtractMeeting(slug, m.id);
  const { mutate: runPreview } = preview;
  useEffect(() => runPreview(true), [runPreview]);
  const items = preview.data?.items ?? [];
  const fresh = items.filter((i) => !i.exists);
  const nTasks = fresh.filter((i) => i.type === "task").length;
  const nDecisions = fresh.length - nTasks;
  const done = run.data && !run.data.dry_run;

  return (
    <Modal
      open
      onClose={onClose}
      size="lg"
      title="Extract tasks and decisions"
      footer={
        done ? (
          <Button variant="primary" onClick={onClose}>
            Close
          </Button>
        ) : (
          <>
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button variant="primary" loading={run.isPending} disabled={!fresh.length || preview.isPending} onClick={() => run.mutate(false)}>
              {fresh.length
                ? `Create ${[nTasks && `${nTasks} task${nTasks === 1 ? "" : "s"}`, nDecisions && `${nDecisions} decision${nDecisions === 1 ? "" : "s"}`].filter(Boolean).join(" and ")}`
                : "Nothing new"}
            </Button>
          </>
        )
      }
    >
      {preview.isPending ? (
        <div className="flex items-center gap-2 py-6 text-sm text-muted">
          <Spinner size={14} /> Reading the notes…
        </div>
      ) : preview.error ? (
        <ErrorBox error={preview.error} />
      ) : done ? (
        <div className="space-y-2 text-sm">
          <p className="text-fg">
            Created {run.data!.created.length} item{run.data!.created.length === 1 ? "" : "s"}
            {run.data!.skipped > 0 && <> ({run.data!.skipped} were already there)</>}.
          </p>
          <ul className="space-y-1">
            {run.data!.created.map((c) => (
              <li key={c.id} className="flex items-center gap-2">
                {c.type === "task" ? <CheckSquare size={14} className="text-muted" aria-hidden /> : <Gavel size={14} className="text-muted" aria-hidden />}
                <Link to={c.url} className="font-medium text-accent hover:underline" onClick={onClose}>
                  {c.type === "decision" ? `D${c.number}` : `#${c.number}`} {c.title}
                </Link>
              </li>
            ))}
          </ul>
        </div>
      ) : items.length === 0 ? (
        <div className="space-y-2 text-sm text-muted">
          <p className="text-fg">No action items or decisions found in the notes.</p>
          <p>
            Put action items under a <code>## Action items</code> heading (one per line) and start decision lines with <code>Decision:</code>.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          <p className="text-sm text-muted">
            Cairn found these lines. The owner is only a guess from the text; a task is assigned only when the name matches one project member.
          </p>
          <ul className="divide-y divide-line rounded-lg border border-line">
            {items.map((it, i) => (
              <ParsedRow key={i} it={it} />
            ))}
          </ul>
          {run.error ? <ErrorBox error={run.error} /> : null}
        </div>
      )}
    </Modal>
  );
}

function ParsedRow({ it }: { it: ParsedItem }) {
  return (
    <li className={clsx("flex items-start gap-2.5 px-3 py-2 text-sm", it.exists && "opacity-55")}>
      {it.type === "task" ? <CheckSquare size={15} className="mt-0.5 shrink-0 text-info" aria-hidden /> : <Gavel size={15} className="mt-0.5 shrink-0 text-violet" aria-hidden />}
      <div className="min-w-0 flex-1">
        <p className="text-fg">{it.title}</p>
        <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-muted">
          <span>{it.type === "task" ? "Task" : "Decision"}</span>
          {it.assignee ? (
            <Badge tone="ok">for {it.assignee.name}</Badge>
          ) : it.owner_guess ? (
            <Badge tone="neutral" title="Not matched to a project member; kept as text">
              owner: {it.owner_guess}
            </Badge>
          ) : null}
          {it.due_date && <Badge tone="info">due {formatDate(localDate(it.due_date))}</Badge>}
          {it.done && <Badge tone="ok">done</Badge>}
          {it.exists && <Badge tone="neutral">already created</Badge>}
        </div>
      </div>
    </li>
  );
}
