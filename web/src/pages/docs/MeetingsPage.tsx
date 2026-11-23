import { CalendarDays, CheckSquare, ClipboardPaste, Gavel, MoreHorizontal, Plus, Search, Users } from "lucide-react";
import { useDeferredValue, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { api, errorMessage } from "@/api/client";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { parseMinutes, useCreateMeeting, useMeetings, type ParsedMinutes } from "@/api/docs";
import { Badge, Button, EmptyState, ErrorBox, Input, Menu, Modal, PageHeader, Spinner, Textarea } from "@/components";
import { useLite } from "@/layout/lite";
import { LiteEmpty, LiteList, LiteRow, LiteSearch } from "@/layout/LiteParts";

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

export default function MeetingsPage() {
  const [lite] = useLite();
  return lite ? <LiteMeetingsPage /> : <FullMeetingsPage />;
}

/** Meetings in Cairn Lite (layout/lite.ts): one primary action ("New meeting"); pasting minutes
 * is in the "…" menu. A calm list: date, title, who came, and what came out of it. */
function LiteMeetingsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [q, setQ] = useState("");
  const { data, isLoading, error } = useMeetings(slug, q);
  const [modal, setModal] = useState<"new" | "paste" | null>(null);
  const thisYear = new Date().getFullYear();
  const items = data?.items ?? [];
  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="Meetings"
        description="Meeting notes. Action items become tasks and “Decision:” lines become decisions."
        actions={
          canWrite && (
            <>
              <Button variant="primary" icon={<Plus size={16} />} onClick={() => setModal("new")}>
                New meeting
              </Button>
              <Menu
                label="More actions"
                trigger={
                  <span className="flex h-9 w-9 items-center justify-center rounded-md text-muted hover:bg-subtle hover:text-fg">
                    <MoreHorizontal size={16} aria-hidden />
                  </span>
                }
                items={[{ label: "Paste minutes you already have", icon: <ClipboardPaste size={15} />, onClick: () => setModal("paste") }]}
              />
            </>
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
        <LiteEmpty>{q ? "No meetings match." : "No meetings yet. Start notes from the template, or paste minutes you already have."}</LiteEmpty>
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
      <NewMeetingModal open={modal === "new"} onClose={() => setModal(null)} slug={slug} />
      {modal === "paste" && <PasteMinutesModal onClose={() => setModal(null)} slug={slug} />}
    </div>
  );
}

function FullMeetingsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [q, setQ] = useState("");
  const query = useDeferredValue(q.trim());
  const { data, isLoading, error } = useMeetings(slug, query);
  const [modal, setModal] = useState<"new" | "paste" | null>(null);
  const thisYear = new Date().getFullYear();

  return (
    <div>
      <PageHeader
        title="Meetings"
        description="Meeting notes with their action items and decisions. Cairn turns action items into tasks and “Decision:” lines into decisions."
        actions={
          canWrite && (
            <>
              <Button icon={<ClipboardPaste size={15} />} onClick={() => setModal("paste")}>
                Paste minutes
              </Button>
              <Button variant="primary" icon={<Plus size={16} />} onClick={() => setModal("new")}>
                New meeting
              </Button>
            </>
          )
        }
      />

      <div className="relative mb-4">
        <Search size={15} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted" aria-hidden />
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search meeting notes" aria-label="Search meetings" className="h-9 pl-9" />
      </div>

      {error ? (
        <ErrorBox error={error} />
      ) : isLoading ? (
        <div className="flex justify-center py-12">
          <Spinner label="Loading meetings" />
        </div>
      ) : !data?.items.length ? (
        query ? (
          <EmptyState icon={<Search />} title="No meetings match">
            Try other words.
          </EmptyState>
        ) : (
          <EmptyState
            icon={<CalendarDays />}
            title="No meetings yet"
            action={
              canWrite && (
                <div className="flex flex-wrap justify-center gap-2">
                  <Button icon={<ClipboardPaste size={15} />} onClick={() => setModal("paste")}>
                    Paste minutes
                  </Button>
                  <Button variant="primary" icon={<Plus size={16} />} onClick={() => setModal("new")}>
                    New meeting
                  </Button>
                </div>
              )
            }
          >
            Keep the notes of team meetings here. Start from the template, or paste minutes you already have.
          </EmptyState>
        )
      ) : (
        <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
          {data.items.map((m) => {
            const p = dateParts(m.date);
            return (
              <li key={m.id}>
                <Link to={`/p/${slug}/meetings/${m.id}`} className="group flex items-center gap-3 px-3 py-3 hover:bg-subtle/60 sm:gap-4 sm:px-4">
                  <div className="flex w-12 shrink-0 flex-col items-center rounded-md border border-line bg-bg py-1 leading-tight">
                    <span className="text-meta font-medium text-muted uppercase">{p.month}</span>
                    <span className="text-lg font-semibold text-fg">{p.day}</span>
                    {p.year !== thisYear && <span className="text-meta text-muted">{p.year}</span>}
                  </div>
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-medium text-fg group-hover:text-accent">{m.title || `Meeting on ${p.weekday} ${p.day} ${p.month}`}</p>
                    <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
                      {m.attendees.length > 0 && (
                        <span className="inline-flex min-w-0 items-center gap-1" title={m.attendees.join(", ")}>
                          <Users size={12} aria-hidden />
                          <span className="truncate">{m.attendees.length <= 3 ? m.attendees.join(", ") : `${m.attendees.slice(0, 3).join(", ")} +${m.attendees.length - 3}`}</span>
                        </span>
                      )}
                      {m.task_count > 0 && (
                        <span className="inline-flex items-center gap-1">
                          <CheckSquare size={12} aria-hidden /> {m.task_count} task{m.task_count === 1 ? "" : "s"}
                        </span>
                      )}
                      {m.decision_count > 0 && (
                        <span className="inline-flex items-center gap-1">
                          <Gavel size={12} aria-hidden /> {m.decision_count} decision{m.decision_count === 1 ? "" : "s"}
                        </span>
                      )}
                      {m.has_raw && <Badge tone="neutral">pasted minutes</Badge>}
                    </div>
                  </div>
                </Link>
              </li>
            );
          })}
        </ul>
      )}

      <NewMeetingModal open={modal === "new"} onClose={() => setModal(null)} slug={slug} />
      {modal === "paste" && <PasteMinutesModal onClose={() => setModal(null)} slug={slug} />}
    </div>
  );
}

export function NewMeetingModal({ open, onClose, slug }: { open: boolean; onClose: () => void; slug: string }) {
  const [date, setDate] = useState(today);
  const [title, setTitle] = useState("");
  const [attendees, setAttendees] = useState("");
  const create = useCreateMeeting(slug);
  const navigate = useNavigate();
  const submit = () =>
    create.mutate(
      {
        date: date || null,
        title: title.trim(),
        attendees: attendees.split(/[,;\n]/).map((a) => a.trim()).filter(Boolean),
        from_template: true,
      },
      {
        onSuccess: (m) => {
          onClose();
          setTitle("");
          setAttendees("");
          navigate(`/p/${slug}/meetings/${m.id}?edit=1`);
        },
      },
    );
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
        <Input label="Attendees" value={attendees} onChange={(e) => setAttendees(e.target.value)} placeholder="Ana, Ben, Chen" hint="Names separated by commas." />
        <p className="rounded-md bg-subtle px-3 py-2 text-xs text-muted">
          The notes start from the template: <strong>Notes</strong>, <strong>Action items</strong> (one per line, e.g. “Ana: rerun the baseline”) and <strong>Decisions</strong> (lines that start with
          “Decision:”).
        </p>
        {create.error ? <ErrorBox error={create.error} /> : null}
      </form>
    </Modal>
  );
}

const EXAMPLE = `# Weekly sync
Date: 2026-11-03
Attendees: Ana, Ben

## Notes
- The new grid works well.
Decision: we use the 2 km grid from now on

## Action items
- [ ] Ana: rerun the baseline by 2026-11-10
- Ben - check the snow mask`;

function PasteMinutesModal({ onClose, slug }: { onClose: () => void; slug: string }) {
  const [raw, setRaw] = useState("");
  const [date, setDate] = useState("");
  const [title, setTitle] = useState("");
  const [extract, setExtract] = useState(true);
  const [preview, setPreview] = useState<ParsedMinutes | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [parsing, setParsing] = useState(false);
  const create = useCreateMeeting(slug);
  const navigate = useNavigate();
  const deferred = useDeferredValue(raw);

  useEffect(() => {
    if (!deferred.trim()) {
      setPreview(null);
      return;
    }
    let stop = false;
    setParsing(true);
    const t = window.setTimeout(() => {
      parseMinutes(slug, deferred)
        .then((p) => !stop && (setPreview(p), setPreviewError(null)))
        .catch((e) => !stop && setPreviewError(errorMessage(e)))
        .finally(() => !stop && setParsing(false));
    }, 400);
    return () => {
      stop = true;
      window.clearTimeout(t);
    };
  }, [deferred, slug]);

  const tasks = preview?.items.filter((i) => i.type === "task") ?? [];
  const decisions = preview?.items.filter((i) => i.type === "decision") ?? [];

  const submit = () =>
    create.mutate(
      { raw, date: date || null, title: title.trim() },
      {
        onSuccess: async (m) => {
          if (extract && (tasks.length || decisions.length)) {
            // If this fails, the meeting page still offers "Extract".
            await api.post(`/projects/${slug}/meetings/${m.id}/extract`, {}).catch(() => undefined);
          }
          onClose();
          navigate(`/p/${slug}/meetings/${m.id}`);
        },
      },
    );

  return (
    <Modal
      open
      onClose={onClose}
      size="xl"
      title="Paste meeting minutes"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={create.isPending} disabled={!raw.trim()} onClick={submit}>
            Add meeting
          </Button>
        </>
      }
    >
      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_17rem]">
        <div className="space-y-3">
          <Textarea
            label="Minutes"
            value={raw}
            onChange={(e) => setRaw(e.target.value)}
            rows={16}
            className="font-mono text-xs leading-5"
            placeholder={EXAMPLE}
            hint="Markdown or plain text. Cairn reads Date, Attendees, “Action items” and lines that start with “Decision:”. The text is kept as it is."
          />
          <div className="grid gap-3 sm:grid-cols-[10rem_1fr]">
            <Input label="Date" type="date" value={date} onChange={(e) => setDate(e.target.value)} hint={preview?.date ? `Found: ${preview.date}` : "Today if not found"} />
            <Input label="Title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder={preview?.title || "Optional"} />
          </div>
        </div>
        <aside className="space-y-3 rounded-lg border border-line bg-bg p-3 text-sm">
          <h3 className="flex items-center gap-2 text-xs font-semibold tracking-wide text-muted uppercase">What Cairn found {parsing && <Spinner size={12} />}</h3>
          {previewError ? (
            <p className="text-danger">{previewError}</p>
          ) : !preview ? (
            <p className="text-muted">Paste the minutes to see a preview.</p>
          ) : (
            <>
              <dl className="space-y-1">
                <div className="flex gap-2">
                  <dt className="w-20 shrink-0 text-muted">Date</dt>
                  <dd>{preview.date ?? <span className="text-muted">not found</span>}</dd>
                </div>
                <div className="flex gap-2">
                  <dt className="w-20 shrink-0 text-muted">Title</dt>
                  <dd className="min-w-0 truncate">{preview.title || <span className="text-muted">none</span>}</dd>
                </div>
                <div className="flex gap-2">
                  <dt className="w-20 shrink-0 text-muted">Attendees</dt>
                  <dd className="min-w-0">{preview.attendees.join(", ") || <span className="text-muted">none</span>}</dd>
                </div>
              </dl>
              <div>
                <p className="mb-1 font-medium">
                  {tasks.length} action item{tasks.length === 1 ? "" : "s"}
                </p>
                <ul className="space-y-1 text-xs">
                  {tasks.slice(0, 8).map((t, i) => (
                    <li key={i} className="flex gap-1.5">
                      <CheckSquare size={12} className="mt-0.5 shrink-0 text-muted" aria-hidden />
                      <span className="min-w-0">
                        {t.title}
                        {t.owner_guess && <span className="text-muted"> — {t.assignee ? t.assignee.name : t.owner_guess}</span>}
                      </span>
                    </li>
                  ))}
                  {tasks.length > 8 && <li className="text-muted">and {tasks.length - 8} more</li>}
                </ul>
              </div>
              <div>
                <p className="mb-1 font-medium">
                  {decisions.length} decision{decisions.length === 1 ? "" : "s"}
                </p>
                <ul className="space-y-1 text-xs">
                  {decisions.slice(0, 5).map((d, i) => (
                    <li key={i} className="flex gap-1.5">
                      <Gavel size={12} className="mt-0.5 shrink-0 text-muted" aria-hidden />
                      <span className="min-w-0">{d.title}</span>
                    </li>
                  ))}
                </ul>
              </div>
              {(tasks.length > 0 || decisions.length > 0) && (
                <label className="flex items-start gap-2 text-xs">
                  <input type="checkbox" checked={extract} onChange={(e) => setExtract(e.target.checked)} className="mt-0.5 accent-[var(--c-accent)]" />
                  <span>Create these tasks and decisions now (you can also do it later).</span>
                </label>
              )}
            </>
          )}
        </aside>
      </div>
      {create.error ? <ErrorBox error={create.error} className="mt-3" /> : null}
    </Modal>
  );
}
