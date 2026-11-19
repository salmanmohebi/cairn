/** One submission (module O1): status, deadline, linked paper and repos, and the rebuttal:
 * every reviewer point with our response, grouped by reviewer, with progress and export. */
import { FormattingHelp } from "@/pages/docs/FormattingHelp";
import clsx from "clsx";
import {
  Check,
  ClipboardCopy,
  ClipboardPaste,
  Download,
  Ellipsis,
  ExternalLink,
  FilePlus2,
  FileText,
  Link2,
  ListPlus,
  MessageSquareQuote,
  Pencil,
  Plus,
  Trash,
  X,
} from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { ApiError, errorMessage } from "@/api/client";
import { useCanWrite, useProject, useProjectSlug, type EntityType } from "@/api/core";
import { useDocs } from "@/api/docs";
import {
  fetchRebuttalMarkdown,
  POINT_STATUS_LABELS,
  POINT_STATUSES,
  rebuttalDownloadUrl,
  REVIEW_CATEGORIES,
  REVIEW_CATEGORY_LABELS,
  useAddPoint,
  useAddPointsBulk,
  useDeletePoint,
  useDeleteSubmission,
  usePointLink,
  usePointTask,
  useRebuttalDoc,
  useSubmission,
  useSubmissionLink,
  useUpdatePoint,
  useUpdateSubmission,
  type LinkedRef,
  type PointStatus,
  type ReviewCategory,
  type ReviewPoint,
  type SubmissionDetail,
  type SubmissionStatus,
} from "@/api/extras";
import {
  ActorBadge,
  Badge,
  Button,
  ButtonLink,
  DocumentView,
  EmptyState,
  EntityPageShell,
  ErrorBox,
  Input,
  Markdown,
  MentionTextarea,
  Menu,
  Modal,
  PageSpinner,
  Select,
  Tabs,
  Textarea,
  TimeAgo,
  formatDate,
  useTabParam,
  type MenuItem,
  typeLabel,
 } from "@/components";
import { EntityPicker } from "@/pages/data/EntityPicker";
import { PropertiesPanel } from "@/components/PropertiesPanel";
import { DeadlineChip, PointStatusBadge, ProgressBar, statusOptions, SubmissionFormModal, SubmissionStatusBadge } from "./shared";

const SUBMISSION_LINK_TYPES: EntityType[] = ["repo", "task", "run", "doc", "finding", "decision", "issue", "dataset", "paper", "chapter"];
const POINT_LINK_TYPES: EntityType[] = ["task", "run", "finding", "doc", "decision", "issue", "step"];

export default function SubmissionPage() {
  const slug = useProjectSlug();
  const { submissionId } = useParams();
  const { data, isLoading, error } = useSubmission(slug, submissionId);
  if (isLoading) return <PageSpinner label="Loading submission…" />;
  if (error || !data) {
    const missing = error instanceof ApiError && error.status === 404;
    return missing ? (
      <EmptyState title="Submission not found" action={<ButtonLink to={`/p/${slug}/submissions`}>Back to submissions</ButtonLink>}>
        This submission does not exist, or it was deleted.
      </EmptyState>
    ) : (
      <ErrorBox error={error ?? "Could not load the submission."} />
    );
  }
  return <SubmissionView slug={slug} s={data} />;
}

function SubmissionView({ slug, s }: { slug: string; s: SubmissionDetail }) {
  const canWrite = useCanWrite(slug);
  const { data: project } = useProject(slug);
  const isOwner = project?.my_role === "owner";
  const update = useUpdateSubmission(slug, s.id);
  const [tab, setTab] = useTabParam("rebuttal");
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const menu: MenuItem[] = [
    { label: "Edit details", icon: <Pencil size={14} />, onClick: () => setEditing(true) },
    ...(isOwner ? ([{ divider: true }, { label: "Delete submission", icon: <Trash size={14} />, danger: true, onClick: () => setDeleting(true) }] as MenuItem[]) : []),
  ];

  return (
    <EntityPageShell
      projectSlug={slug}
      targetType="submission"
      targetId={s.id}
      breadcrumbs={[{ label: "Submissions", to: `/p/${slug}/submissions` }, { label: s.title }]}
      title={s.title}
      badges={
        <>
          <SubmissionStatusBadge status={s.status} />
          <DeadlineChip deadline={s.deadline} daysLeft={s.days_left} status={s.status} />
        </>
      }
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-1">
          {s.venue && (
            <span className="font-medium text-fg">
              {s.venue}
              {s.track && ` · ${s.track}`}
            </span>
          )}
          {s.venue && <span aria-hidden>·</span>}
          Added by <ActorBadge actor={s.created_by} size="sm" /> <TimeAgo date={s.created_at} />
        </span>
      }
      actions={
        canWrite && (
          <>
            <Select
              aria-label="Status"
              value={s.status}
              onChange={(e) => update.mutate({ status: e.target.value as SubmissionStatus })}
              options={statusOptions}
              wrapperClassName="w-40"
              disabled={update.isPending}
            />
            <Menu
              label="More actions"
              trigger={
                <span className="inline-flex h-9 w-9 items-center justify-center rounded-md border border-line bg-surface text-muted hover:bg-subtle hover:text-fg">
                  <Ellipsis size={16} />
                </span>
              }
              items={menu}
            />
          </>
        )
      }
      side={<SubmissionSide slug={slug} s={s} canWrite={canWrite} />}
    >
      <ErrorBox error={update.error} />
      <Tabs
        tabs={[
          { id: "rebuttal", label: "Reviews and rebuttal", count: s.progress.total },
          { id: "notes", label: "Notes" },
        ]}
        value={tab}
        onChange={setTab}
      />
      {tab === "notes" ? (
        <NotesTab slug={slug} s={s} canWrite={canWrite} />
      ) : (
        <RebuttalTab slug={slug} s={s} canWrite={canWrite} />
      )}

      {editing && (
        <SubmissionFormModal
          open
          onClose={() => setEditing(false)}
          initial={s}
          title="Edit submission"
          submitLabel="Save"
          pending={update.isPending}
          error={update.error}
          onSubmit={(body) => update.mutate(body, { onSuccess: () => setEditing(false) })}
        />
      )}
      <DeleteModal slug={slug} s={s} open={deleting} onClose={() => setDeleting(false)} />
    </EntityPageShell>
  );
}

// ---------------------------------------------------------------- side column

function SubmissionSide({ slug, s, canWrite }: { slug: string; s: SubmissionDetail; canWrite: boolean }) {
  const update = useUpdateSubmission(slug, s.id);
  const link = useSubmissionLink(slug, s.id);
  const [choosingDoc, setChoosingDoc] = useState(false);
  const [linking, setLinking] = useState(false);
  const docs = useDocs(slug, { limit: 200, sort: "title" });
  const dateText = (d: string | null) => (d ? formatDate(d + "T00:00:00") : <span className="text-muted">—</span>);
  return (
    <>
      <PropertiesPanel
        title="Submission properties"
        canEdit={canWrite}
        saving={update.isPending}
        rows={[
          { label: "Status", value: <SubmissionStatusBadge status={s.status} />, edit: { type: "select", value: s.status, options: statusOptions, onChange: (v) => update.mutate({ status: v as SubmissionStatus }) } },
          { label: "Venue", edit: { type: "text", value: s.venue, placeholder: "e.g. NeurIPS", onChange: (v) => update.mutate({ venue: v.trim() }) } },
          { label: "Track", hidden: !s.track && !canWrite, edit: { type: "text", value: s.track, placeholder: "e.g. Datasets", onChange: (v) => update.mutate({ track: v.trim() }) } },
          { label: "Deadline", value: s.deadline ? dateText(s.deadline) : undefined, edit: { type: "date", value: s.deadline ?? "", onChange: (v) => update.mutate({ deadline: v || null }) } },
          { label: "Decision", value: s.decision_date ? dateText(s.decision_date) : undefined, edit: { type: "date", value: s.decision_date ?? "", onChange: (v) => update.mutate({ decision_date: v || null }) } },
          {
            label: "arXiv",
            hidden: !s.arxiv_url,
            value: (
              <a href={s.arxiv_url} target="_blank" rel="noreferrer noopener" className="inline-flex items-center gap-1 text-accent hover:underline">
                open <ExternalLink size={12} aria-hidden />
              </a>
            ),
          },
          {
            label: "OpenReview",
            hidden: !s.openreview_url,
            value: (
              <a href={s.openreview_url} target="_blank" rel="noreferrer noopener" className="inline-flex items-center gap-1 text-accent hover:underline">
                open <ExternalLink size={12} aria-hidden />
              </a>
            ),
          },
        ]}
      />

      <section>
        <h3 className="mb-1.5 text-xs font-semibold tracking-wide text-muted uppercase">Paper</h3>
        {s.paper_doc ? (
          <div className="flex items-center justify-between gap-2 text-sm">
            <Link to={s.paper_doc.url} className="inline-flex min-w-0 items-center gap-1.5 text-accent hover:underline">
              <FileText size={14} className="shrink-0" aria-hidden />
              <span className="truncate">{s.paper_doc.title}</span>
            </Link>
            {canWrite && (
              <button type="button" className="text-xs text-muted hover:text-fg" onClick={() => setChoosingDoc(true)}>
                change
              </button>
            )}
          </div>
        ) : canWrite ? (
          <button type="button" className="text-sm text-accent hover:underline" onClick={() => setChoosingDoc(true)}>
            Choose the paper doc
          </button>
        ) : (
          <p className="text-sm text-muted">No paper doc linked.</p>
        )}
        {choosingDoc && (
          <div className="mt-2 space-y-2">
            <Select
              aria-label="Paper doc"
              value={s.paper_doc_id ?? ""}
              placeholder="No doc"
              options={(docs.data?.items ?? []).map((d) => ({ value: d.id, label: d.title }))}
              onChange={(e) => update.mutate({ paper_doc_id: e.target.value || null }, { onSuccess: () => setChoosingDoc(false) })}
            />
            <button type="button" className="text-xs text-muted hover:text-fg" onClick={() => setChoosingDoc(false)}>
              Cancel
            </button>
          </div>
        )}
        <ErrorBox error={update.error} className="mt-2" />
      </section>

      <section>
        <h3 className="mb-1.5 flex items-center justify-between text-xs font-semibold tracking-wide text-muted uppercase">
          Linked
          {canWrite && !linking && (
            <button type="button" className="text-xs font-normal tracking-normal text-accent normal-case hover:underline" onClick={() => setLinking(true)}>
              Add
            </button>
          )}
        </h3>
        <LinkedList items={s.linked} onRemove={canWrite ? (x) => link.mutate({ remove: { type: x.type, id: x.id } }) : undefined} empty="Repos, tasks and runs that belong to this paper." />
        {linking && (
          <div className="mt-2 space-y-2">
            <EntityPicker
              projectSlug={slug}
              types={SUBMISSION_LINK_TYPES}
              manualTypes={SUBMISSION_LINK_TYPES}
              exclude={s.linked.map((x) => `${x.type}:${x.id}`)}
              placeholder="Search tasks, runs, docs…"
              onPick={(e) => link.mutate({ ref: `${e.type}:${e.id}` }, { onSuccess: () => setLinking(false) })}
            />
            <p className="text-xs text-muted">For a repo, choose "enter by hand" with type Repo and owner/name.</p>
            <button type="button" className="text-xs text-muted hover:text-fg" onClick={() => setLinking(false)}>
              Done
            </button>
          </div>
        )}
        <ErrorBox error={link.error} className="mt-2" />
      </section>
    </>
  );
}

function LinkedList({ items, onRemove, empty }: { items: LinkedRef[]; onRemove?: (x: LinkedRef) => void; empty?: string }) {
  if (!items.length) return empty ? <p className="text-sm text-muted">{empty}</p> : null;
  return (
    <ul className="space-y-1">
      {items.map((x) => (
        <li key={`${x.type}:${x.id}`} className="group flex items-center gap-2 text-sm">
          <Badge className="shrink-0">{typeLabel(x.type)}</Badge>
          <Link to={x.url} className="min-w-0 flex-1 truncate text-fg hover:text-accent hover:underline" title={x.title}>
            {x.title}
          </Link>
          {x.status && <span className="shrink-0 text-xs text-muted">{x.status.replace(/_/g, " ")}</span>}
          {onRemove && (
            <button type="button" aria-label={`Remove link to ${x.title}`} className="shrink-0 text-muted opacity-60 hover:text-danger hover:opacity-100 sm:opacity-0 sm:group-hover:opacity-100" onClick={() => onRemove(x)}>
              <X size={14} />
            </button>
          )}
        </li>
      ))}
    </ul>
  );
}

// ---------------------------------------------------------------- notes

function NotesTab({ slug, s, canWrite }: { slug: string; s: SubmissionDetail; canWrite: boolean }) {
  const update = useUpdateSubmission(slug, s.id);
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(s.notes);
  useEffect(() => setText(s.notes), [s.notes]);
  if (editing) {
    return (
      <div className="space-y-3">
        <MentionTextarea projectSlug={slug} label="Notes" rows={10} value={text} onChange={(e) => setText(e.target.value)} hint={<>Markdown works. <FormattingHelp /></>} autoFocus />
        <ErrorBox error={update.error} />
        <div className="flex justify-end gap-2">
          <Button onClick={() => setEditing(false)}>Cancel</Button>
          <Button variant="primary" loading={update.isPending} onClick={() => update.mutate({ notes: text }, { onSuccess: () => setEditing(false) })}>
            Save notes
          </Button>
        </div>
      </div>
    );
  }
  if (!s.notes.trim()) {
    return (
      <EmptyState
        title="No notes yet"
        action={
          canWrite && (
            <Button icon={<Pencil size={14} />} onClick={() => setEditing(true)}>
              Write notes
            </Button>
          )
        }
      >
        Page limit, format rules, who submits, the plan for the rebuttal: anything the team should know.
      </EmptyState>
    );
  }
  return (
    <div className="space-y-2">
      {canWrite && (
        <div className="flex justify-end">
          <Button size="sm" icon={<Pencil size={13} />} onClick={() => setEditing(true)}>
            Edit notes
          </Button>
        </div>
      )}
      <DocumentView projectSlug={slug} markdown={s.notes} target={{ type: "submission", id: s.id }} editable={canWrite} onEdit={(md) => update.mutateAsync({ notes: md })} />
    </div>
  );
}

// ---------------------------------------------------------------- rebuttal

function RebuttalTab({ slug, s, canWrite }: { slug: string; s: SubmissionDetail; canWrite: boolean }) {
  const [adding, setAdding] = useState(false);
  const [pasting, setPasting] = useState(false);
  const [reviewer, setReviewer] = useState("");
  const [onlyOpen, setOnlyOpen] = useState(false);
  const location = useLocation();
  const [highlight, setHighlight] = useState<string | null>(null);

  // links like /submissions/<id>#point-<point id> scroll to the point
  useEffect(() => {
    const m = location.hash.match(/^#point-(.+)$/);
    if (!m) return;
    const id = m[1];
    setHighlight(id);
    const t = setTimeout(() => document.getElementById(`point-${id}`)?.scrollIntoView({ behavior: "smooth", block: "center" }), 50);
    const t2 = setTimeout(() => setHighlight(null), 2500);
    return () => {
      clearTimeout(t);
      clearTimeout(t2);
    };
  }, [location.hash]);

  const groups = useMemo(
    () =>
      s.reviewers
        .filter((g) => !reviewer || g.reviewer === reviewer)
        .map((g) => ({ ...g, points: onlyOpen ? g.points.filter((p) => p.status === "todo" || p.status === "drafted") : g.points }))
        .filter((g) => g.points.length > 0),
    [s.reviewers, reviewer, onlyOpen],
  );
  const nextReviewer = s.reviewers.length ? s.reviewers[s.reviewers.length - 1].reviewer : "R1";

  if (s.progress.total === 0) {
    return (
      <>
        <EmptyState
          icon={<MessageSquareQuote />}
          title="No review points yet"
          action={
            canWrite && (
              <div className="flex flex-wrap justify-center gap-2">
                <Button variant="primary" icon={<ClipboardPaste size={15} />} onClick={() => setPasting(true)}>
                  Paste a review
                </Button>
                <Button icon={<Plus size={15} />} onClick={() => setAdding(true)}>
                  Add one point
                </Button>
              </div>
            )
          }
        >
          When the reviews come in, paste each review here. Cairn splits it into points (R1.1, R1.2, …) so the team can answer them one by one.
        </EmptyState>
        <AddPointModal slug={slug} s={s} open={adding} onClose={() => setAdding(false)} defaultReviewer={nextReviewer} />
        <PasteReviewModal slug={slug} s={s} open={pasting} onClose={() => setPasting(false)} />
      </>
    );
  }

  return (
    <div className="space-y-5">
      <div className="rounded-lg border border-line bg-surface p-4 shadow-xs">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 flex-1">
            <h2 className="text-sm font-semibold text-fg">Progress</h2>
            <ProgressBar progress={s.progress} className="mt-2" />
          </div>
          <div className="flex flex-wrap gap-2">
            {canWrite && (
              <>
                <Button size="sm" icon={<Plus size={14} />} onClick={() => setAdding(true)}>
                  Add point
                </Button>
                <Button size="sm" icon={<ClipboardPaste size={14} />} onClick={() => setPasting(true)}>
                  Paste a review
                </Button>
              </>
            )}
            <ExportMenu slug={slug} s={s} canWrite={canWrite} />
          </div>
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-line pt-3">
          <FilterChip active={!reviewer} onClick={() => setReviewer("")}>
            All reviewers
          </FilterChip>
          {s.reviewers.map((g) => (
            <FilterChip key={g.reviewer} active={reviewer === g.reviewer} onClick={() => setReviewer(reviewer === g.reviewer ? "" : g.reviewer)}>
              {g.reviewer}
              <span className="text-meta opacity-70">
                {g.progress.addressed}/{g.progress.total}
              </span>
            </FilterChip>
          ))}
          <label className="ml-auto inline-flex items-center gap-1.5 text-xs text-muted">
            <input type="checkbox" checked={onlyOpen} onChange={(e) => setOnlyOpen(e.target.checked)} className="accent-[var(--color-accent)]" />
            Only open points
          </label>
        </div>
      </div>

      {groups.length === 0 ? (
        <p className="rounded-lg border border-dashed border-line px-4 py-8 text-center text-sm text-muted">All points here are answered. Nice work.</p>
      ) : (
        groups.map((g) => (
          <section key={g.reviewer} aria-labelledby={`reviewer-${g.reviewer}`}>
            <div className="mb-2 flex items-center justify-between gap-3">
              <h2 id={`reviewer-${g.reviewer}`} className="text-base font-semibold text-fg">
                Reviewer {g.reviewer}
              </h2>
              <span className="text-xs text-muted">
                {g.progress.addressed} of {g.progress.total} answered
              </span>
            </div>
            <ol className="space-y-3">
              {g.points.map((p) => (
                <li key={p.id}>
                  <PointCard slug={slug} s={s} p={p} canWrite={canWrite} highlighted={highlight === p.id} />
                </li>
              ))}
            </ol>
          </section>
        ))
      )}
      <AddPointModal slug={slug} s={s} open={adding} onClose={() => setAdding(false)} defaultReviewer={reviewer || nextReviewer} />
      <PasteReviewModal slug={slug} s={s} open={pasting} onClose={() => setPasting(false)} />
    </div>
  );
}

function FilterChip({ active, onClick, children }: { active: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={clsx(
        "inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-medium transition-colors",
        active ? "border-transparent bg-accent text-accent-fg" : "border-line bg-surface text-muted hover:text-fg",
      )}
    >
      {children}
    </button>
  );
}

function ExportMenu({ slug, s, canWrite }: { slug: string; s: SubmissionDetail; canWrite: boolean }) {
  const toDoc = useRebuttalDoc(slug, s.id);
  const navigate = useNavigate();
  const [note, setNote] = useState("");
  const copy = async () => {
    try {
      const md = await fetchRebuttalMarkdown(slug, s.id);
      await navigator.clipboard.writeText(md);
      setNote("Copied the rebuttal as Markdown.");
    } catch (e) {
      setNote(errorMessage(e));
    }
    setTimeout(() => setNote(""), 3000);
  };
  const items: MenuItem[] = [
    { label: "Download as Markdown", icon: <Download size={14} />, onClick: () => window.location.assign(rebuttalDownloadUrl(slug, s.id)) },
    { label: "Download only the done points", icon: <Check size={14} />, onClick: () => window.location.assign(rebuttalDownloadUrl(slug, s.id, true)) },
    { label: "Copy Markdown", icon: <ClipboardCopy size={14} />, onClick: copy },
    ...(canWrite
      ? ([
          { divider: true },
          { label: "Save as a doc", icon: <FilePlus2 size={14} />, onClick: () => toDoc.mutate({}, { onSuccess: (doc) => navigate(doc.url) }) },
        ] as MenuItem[])
      : []),
  ];
  return (
    <div className="relative">
      <Menu
        label="Export the rebuttal"
        trigger={
          <span className="inline-flex h-7 items-center gap-1.5 rounded-md border border-line bg-surface px-2.5 text-xs font-medium text-fg shadow-xs hover:bg-subtle">
            <Download size={14} /> Export
          </span>
        }
        items={items}
      />
      {(note || toDoc.error) && (
        <p role="status" className={clsx("absolute right-0 mt-1 w-56 rounded-md border border-line bg-surface p-2 text-xs shadow-sm", toDoc.error ? "text-danger" : "text-ok")}>
          {toDoc.error ? errorMessage(toDoc.error) : note}
        </p>
      )}
    </div>
  );
}

function PointCard({ slug, s, p, canWrite, highlighted }: { slug: string; s: SubmissionDetail; p: ReviewPoint; canWrite: boolean; highlighted: boolean }) {
  const update = useUpdatePoint(slug, s.id);
  const del = useDeletePoint(slug, s.id);
  const makeTask = usePointTask(slug, s.id);
  const link = usePointLink(slug, s.id);
  const [writing, setWriting] = useState(false);
  const [response, setResponse] = useState(p.response);
  const [editing, setEditing] = useState(false);
  const [linking, setLinking] = useState(false);
  useEffect(() => setResponse(p.response), [p.response]);
  const save = () => update.mutate({ point: p.id, patch: { response } }, { onSuccess: () => setWriting(false) });
  const setStatus = (status: PointStatus) => update.mutate({ point: p.id, patch: { status } });

  const menu: MenuItem[] = [
    { label: "Edit the point", icon: <Pencil size={14} />, onClick: () => setEditing(true) },
    { label: "Make a task for it", icon: <ListPlus size={14} />, onClick: () => makeTask.mutate(p.id) },
    { label: "Link a task, run or result", icon: <Link2 size={14} />, onClick: () => setLinking(true) },
    { divider: true },
    { label: "Delete the point", icon: <Trash size={14} />, danger: true, onClick: () => window.confirm(`Delete ${p.label}?`) && del.mutate(p.id) },
  ];
  const done = p.status === "done" || p.status === "wont_address";

  return (
    <article
      id={`point-${p.id}`}
      className={clsx(
        "scroll-mt-24 rounded-lg border bg-surface shadow-xs transition-shadow",
        highlighted ? "border-accent ring-2 ring-accent/30" : "border-line",
        done && !highlighted && "opacity-90",
      )}
    >
      <header className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-2">
        <span className="font-mono text-sm font-semibold text-fg">{p.label}</span>
        <Badge tone="neutral">{REVIEW_CATEGORY_LABELS[p.category]}</Badge>
        <div className="ml-auto flex items-center gap-2">
          {canWrite ? (
            <Select
              aria-label={`Status of ${p.label}`}
              value={p.status}
              onChange={(e) => setStatus(e.target.value as PointStatus)}
              options={POINT_STATUSES.map((x) => ({ value: x, label: POINT_STATUS_LABELS[x] }))}
              className="h-7 py-0 text-xs"
              wrapperClassName="w-36"
            />
          ) : (
            <PointStatusBadge status={p.status} />
          )}
          {canWrite && (
            <Menu
              label={`More actions for ${p.label}`}
              trigger={
                <span className="inline-flex h-7 w-7 items-center justify-center rounded-md text-muted hover:bg-subtle hover:text-fg">
                  <Ellipsis size={15} />
                </span>
              }
              items={menu}
            />
          )}
        </div>
      </header>
      <div className="space-y-3 px-4 py-3">
        <blockquote className="border-l-4 border-line-strong pl-3 text-sm whitespace-pre-wrap text-muted">{p.quote}</blockquote>
        {writing ? (
          <div
            className="space-y-2"
            onKeyDown={(e) => {
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) save();
              if (e.key === "Escape") setWriting(false);
            }}
          >
            <MentionTextarea projectSlug={slug} aria-label={`Response to ${p.label}`} rows={5} value={response} onChange={(e) => setResponse(e.target.value)} placeholder="Our answer. Say what we changed in the paper, with section or table numbers." autoFocus />
            <ErrorBox error={update.error} />
            <div className="flex flex-wrap items-center justify-end gap-2">
              <span className="mr-auto text-xs text-muted">Ctrl/⌘ + Enter to save</span>
              <Button size="sm" onClick={() => setWriting(false)}>
                Cancel
              </Button>
              <Button size="sm" variant="primary" loading={update.isPending} onClick={save}>
                Save response
              </Button>
            </div>
          </div>
        ) : p.response.trim() ? (
          <div className="group relative rounded-md bg-subtle/60 px-3 py-2">
            <p className="mb-1 text-xs font-semibold tracking-wide text-muted uppercase">Our response</p>
            <Markdown projectSlug={slug}>{p.response}</Markdown>
            {canWrite && (
              <button type="button" className="absolute top-2 right-2 inline-flex items-center gap-1 text-xs text-muted hover:text-fg" onClick={() => setWriting(true)}>
                <Pencil size={12} /> Edit
              </button>
            )}
          </div>
        ) : canWrite ? (
          <button type="button" onClick={() => setWriting(true)} className="w-full rounded-md border border-dashed border-line px-3 py-2 text-left text-sm text-muted hover:border-accent hover:text-accent">
            Write the response…
          </button>
        ) : (
          <p className="text-sm text-muted italic">No response yet.</p>
        )}
        {(p.linked.length > 0 || linking) && (
          <div className="border-t border-line pt-2">
            <LinkedList items={p.linked} onRemove={canWrite ? (x) => link.mutate({ point: p.id, remove: { type: x.type, id: x.id } }) : undefined} />
            {linking && (
              <div className="mt-2 space-y-2">
                <EntityPicker
                  projectSlug={slug}
                  types={POINT_LINK_TYPES}
                  manualTypes={POINT_LINK_TYPES}
                  exclude={p.linked.map((x) => `${x.type}:${x.id}`)}
                  placeholder="Search tasks, runs, results…"
                  onPick={(e) => link.mutate({ point: p.id, ref: `${e.type}:${e.id}` }, { onSuccess: () => setLinking(false) })}
                />
                <button type="button" className="text-xs text-muted hover:text-fg" onClick={() => setLinking(false)}>
                  Done
                </button>
              </div>
            )}
          </div>
        )}
        {canWrite && p.status === "drafted" && !writing && (
          <div className="flex justify-end">
            <Button size="sm" icon={<Check size={13} />} onClick={() => setStatus("done")} loading={update.isPending && update.variables?.patch.status === "done"}>
              Mark done
            </Button>
          </div>
        )}
        <ErrorBox error={makeTask.error || link.error || del.error || (!writing && update.error)} />
      </div>
      {editing && <EditPointModal slug={slug} s={s} p={p} onClose={() => setEditing(false)} />}
    </article>
  );
}

function AddPointModal({ slug, s, open, onClose, defaultReviewer }: { slug: string; s: SubmissionDetail; open: boolean; onClose: () => void; defaultReviewer: string }) {
  const add = useAddPoint(slug, s.id);
  const [f, setF] = useState({ reviewer: defaultReviewer, quote: "", category: "experiment" as ReviewCategory });
  useEffect(() => {
    if (open) setF((x) => ({ ...x, reviewer: defaultReviewer, quote: "" }));
  }, [open, defaultReviewer]);
  const submit = (more: boolean) =>
    add.mutate(
      { ...f, quote: f.quote.trim() },
      {
        onSuccess: () => {
          if (more) setF((x) => ({ ...x, quote: "" }));
          else onClose();
        },
      },
    );
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Add a review point"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button onClick={() => submit(true)} disabled={!f.quote.trim()} loading={add.isPending}>
            Add and next
          </Button>
          <Button variant="primary" onClick={() => submit(false)} disabled={!f.quote.trim()} loading={add.isPending}>
            Add point
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="grid gap-4 sm:grid-cols-2">
          <Input label="Reviewer" value={f.reviewer} onChange={(e) => setF({ ...f, reviewer: e.target.value })} hint="R1, R2, … or AC" />
          <Select label="Kind of point" value={f.category} onChange={(e) => setF({ ...f, category: e.target.value as ReviewCategory })} options={REVIEW_CATEGORIES.map((c) => ({ value: c, label: REVIEW_CATEGORY_LABELS[c] }))} />
        </div>
        <Textarea label="The point" rows={5} value={f.quote} onChange={(e) => setF({ ...f, quote: e.target.value })} placeholder="Paste what the reviewer wrote." autoFocus />
        <ErrorBox error={add.error} />
      </div>
    </Modal>
  );
}

function PasteReviewModal({ slug, s, open, onClose }: { slug: string; s: SubmissionDetail; open: boolean; onClose: () => void }) {
  const bulk = useAddPointsBulk(slug, s.id);
  const next = `R${s.reviewers.filter((g) => /^R\d+$/.test(g.reviewer)).length + 1}`;
  const [f, setF] = useState({ reviewer: next, text: "", category: "other" as ReviewCategory });
  useEffect(() => {
    if (open) setF({ reviewer: next, text: "", category: "other" });
  }, [open, next]);
  const parts = useMemo(() => countParts(f.text), [f.text]);
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Paste a review"
      size="lg"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={!f.text.trim()} loading={bulk.isPending} onClick={() => bulk.mutate({ ...f, reviewer: f.reviewer.trim() || next }, { onSuccess: onClose })}>
            Add {parts > 0 ? `${parts} point${parts === 1 ? "" : "s"}` : "points"}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <p className="text-sm text-muted">Numbered or bulleted items become one point each. Without a list, each paragraph becomes a point. You can edit, split or delete points later.</p>
        <div className="grid gap-4 sm:grid-cols-2">
          <Input label="Reviewer" value={f.reviewer} onChange={(e) => setF({ ...f, reviewer: e.target.value })} hint="R1, R2, … or AC" />
          <Select label="Kind of points" value={f.category} onChange={(e) => setF({ ...f, category: e.target.value as ReviewCategory })} options={REVIEW_CATEGORIES.map((c) => ({ value: c, label: REVIEW_CATEGORY_LABELS[c] }))} hint="You can change it per point later." />
        </div>
        <Textarea label="The review" rows={10} value={f.text} onChange={(e) => setF({ ...f, text: e.target.value })} placeholder={"1. The baseline is weak…\n2. Please explain the loss in Eq. 3…"} autoFocus />
        <ErrorBox error={bulk.error} />
      </div>
    </Modal>
  );
}

/** Same rule as the server (split_review_text), for the button label only. */
function countParts(text: string): number {
  const lines = text.split("\n");
  const items = lines.filter((l) => /^\s{0,3}(?:\(?\d{1,3}[.)]|[-*•])\s+/.test(l)).length;
  if (items >= 2) return items;
  return text.split(/\n\s*\n/).filter((p) => p.trim()).length;
}

function EditPointModal({ slug, s, p, onClose }: { slug: string; s: SubmissionDetail; p: ReviewPoint; onClose: () => void }) {
  const update = useUpdatePoint(slug, s.id);
  const [f, setF] = useState({ reviewer: p.reviewer, number: String(p.number), quote: p.quote, category: p.category });
  const submit = () =>
    update.mutate(
      { point: p.id, patch: { reviewer: f.reviewer.trim(), number: Number(f.number) || undefined, quote: f.quote, category: f.category } },
      { onSuccess: onClose },
    );
  return (
    <Modal
      open
      onClose={onClose}
      title={`Edit ${p.label}`}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={submit} loading={update.isPending} disabled={!f.quote.trim()}>
            Save
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
          <Input label="Reviewer" value={f.reviewer} onChange={(e) => setF({ ...f, reviewer: e.target.value })} />
          <Input label="Number" type="number" min={1} value={f.number} onChange={(e) => setF({ ...f, number: e.target.value })} />
          <Select
            label="Kind"
            wrapperClassName="col-span-2 sm:col-span-1"
            value={f.category}
            onChange={(e) => setF({ ...f, category: e.target.value as ReviewCategory })}
            options={REVIEW_CATEGORIES.map((c) => ({ value: c, label: REVIEW_CATEGORY_LABELS[c] }))}
          />
        </div>
        <Textarea label="The point" rows={6} value={f.quote} onChange={(e) => setF({ ...f, quote: e.target.value })} />
        <ErrorBox error={update.error} />
      </div>
    </Modal>
  );
}

function DeleteModal({ slug, s, open, onClose }: { slug: string; s: SubmissionDetail; open: boolean; onClose: () => void }) {
  const del = useDeleteSubmission(slug);
  const navigate = useNavigate();
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Delete this submission?"
      size="sm"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="danger" loading={del.isPending} onClick={() => del.mutate(s.id, { onSuccess: () => navigate(`/p/${slug}/submissions`) })}>
            Delete
          </Button>
        </>
      }
    >
      <p className="text-sm text-muted">
        "{s.title}" and its {s.progress.total} review points will be deleted. The project log keeps a record that it existed.
      </p>
      <ErrorBox error={del.error} className="mt-3" />
    </Modal>
  );
}
