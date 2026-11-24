import { Plus } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useMeetings } from "@/api/docs";
import { Button, ErrorBox, Input, Modal, PageHeader, Select, Spinner } from "@/components";
import { LiteEmpty, LiteList, LiteRow, LiteSearch } from "@/layout/LiteParts";
import { useCreateMeetingPro, useFollowUp } from "./proApi";

function today(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function dateParts(iso: string) {
  const d = new Date(`${iso}T00:00:00`);
  return {
    day: d.getDate(),
    month: d.toLocaleString(undefined, { month: "short" }),
    year: d.getFullYear(),
    weekday: d.toLocaleString(undefined, { weekday: "short" }),
  };
}

/** Meetings: one primary action ("New meeting") and a calm list: date, title, who came, and what
 * came out of it. To use minutes you already have, paste them into the notes of a new meeting
 * and use "Extract tasks and decisions" on the meeting page. */
export default function MeetingsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [q, setQ] = useState("");
  const { data, isLoading, error } = useMeetings(slug, q);
  const [creating, setCreating] = useState(false);
  const thisYear = new Date().getFullYear();
  const items = data?.items ?? [];
  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="Meetings"
        description="Meeting notes. Action items become tasks and “Decision:” lines become decisions."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
              New meeting
            </Button>
          )
        }
      />
      <LiteSearch value={q} onChange={setQ} placeholder="Search meeting notes" className="mb-4 sm:max-w-xs" />
      {error ? (
        <ErrorBox error={error} />
      ) : isLoading ? (
        <div className="flex justify-center py-12">
          <Spinner label="Loading meetings" />
        </div>
      ) : items.length === 0 ? (
        <LiteEmpty>{q ? "No meetings match." : "No meetings yet. Start notes from the template."}</LiteEmpty>
      ) : (
        <LiteList>
          {items.map((m) => {
            const p = dateParts(m.date);
            const outcome = [m.task_count > 0 && `${m.task_count} task${m.task_count === 1 ? "" : "s"}`, m.decision_count > 0 && `${m.decision_count} decision${m.decision_count === 1 ? "" : "s"}`].filter(Boolean);
            return (
              <LiteRow
                key={m.id}
                to={`/p/${slug}/meetings/${m.id}`}
                leading={
                  <span className="block w-12 text-meta leading-tight text-muted tabular-nums">
                    <span className="block font-medium text-fg">
                      {p.day} {p.month}
                    </span>
                    {p.year !== thisYear ? p.year : p.weekday}
                  </span>
                }
                title={m.title || `Meeting on ${p.weekday} ${p.day} ${p.month}`}
                meta={
                  (m.attendees.length > 0 || outcome.length > 0) && (
                    <>
                      {m.attendees.length > 0 && <span className="truncate">{m.attendees.length <= 3 ? m.attendees.join(", ") : `${m.attendees.slice(0, 3).join(", ")} +${m.attendees.length - 3}`}</span>}
                      {m.attendees.length > 0 && outcome.length > 0 && <span aria-hidden>·</span>}
                      {outcome.length > 0 && <span>{outcome.join(", ")}</span>}
                    </>
                  )
                }
              />
            );
          })}
        </LiteList>
      )}
      <NewMeetingModal open={creating} onClose={() => setCreating(false)} slug={slug} />
    </div>
  );
}

/** "New meeting". A meeting can follow up an earlier one (M8): by default the newest meeting with
 * the same title. Its notes then start with the open tasks from last time and what each person
 * recorded since (the server writes them). */
export function NewMeetingModal({ open, onClose, slug, followUpOf }: { open: boolean; onClose: () => void; slug: string; followUpOf?: { id: string; title: string } }) {
  const [date, setDate] = useState(today);
  const [title, setTitle] = useState(followUpOf?.title ?? "");
  // null: not chosen by hand (follow the title); "": not a follow-up; else a meeting id
  const [picked, setPicked] = useState<string | null>(followUpOf?.id ?? null);
  const create = useCreateMeetingPro(slug);
  const { data: list } = useMeetings(slug, "");
  const navigate = useNavigate();
  const recent = (list?.items ?? []).slice(0, 30);
  const sameTitle = title.trim() ? recent.find((m) => m.title.trim().toLowerCase() === title.trim().toLowerCase()) : undefined;
  const of = picked ?? sameTitle?.id ?? "";
  const { data: follow } = useFollowUp(slug, { of }, open && !!of);
  const options = [
    { value: "", label: "Not a follow-up" },
    ...recent.map((m) => {
      const p = dateParts(m.date);
      return { value: m.id, label: `${m.title || "Meeting"} (${p.day} ${p.month} ${p.year})` };
    }),
  ];
  if (followUpOf && !recent.some((m) => m.id === followUpOf.id)) options.splice(1, 0, { value: followUpOf.id, label: followUpOf.title || "Meeting" });
  const submit = () =>
    create.mutate(
      {
        date: date || null,
        title: title.trim(),
        attendees: [],
        from_template: true,
        follow_up_of: of || null,
      },
      {
        onSuccess: (m) => {
          onClose();
          setTitle("");
          setPicked(null);
          navigate(`/p/${slug}/meetings/${m.id}?edit=1`);
        },
      },
    );
  const openCount = follow?.open_tasks.length ?? 0;
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="New meeting"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={create.isPending} onClick={submit}>
            Create and write notes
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
      >
        <div className="grid gap-4 sm:grid-cols-[10rem_1fr]">
          <Input label="Date" type="date" value={date} onChange={(e) => setDate(e.target.value)} required />
          <Input label="Title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Weekly sync" />
        </div>
        {recent.length > 0 && (
          <Select
            label="Follow-up of"
            value={of}
            onChange={(e) => setPicked(e.target.value)}
            options={options}
            hint={
              of && follow?.previous
                ? `Starts with ${openCount === 0 ? "no open tasks" : openCount === 1 ? "1 open task" : `${openCount} open tasks`} from last time and what each person recorded since.`
                : undefined
            }
          />
        )}
        <p className="text-xs text-muted">The notes start from a short template (discussion, action items, decisions).</p>
        {create.error ? <ErrorBox error={create.error} /> : null}
      </form>
    </Modal>
  );
}
