/** Submissions (module O1): papers sent to venues, their reviews and rebuttals. */
import { FileText, Plus, Search, Send } from "lucide-react";
import { useDeferredValue, useState } from "react";
import { Link, useNavigate } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useCreateSubmission, useSubmissions, type Submission } from "@/api/extras";
import { Button, EmptyState, ErrorBox, Input, PageHeader, Spinner, Tabs, useTabParam } from "@/components";
import { DeadlineChip, ProgressBar, SubmissionFormModal, SubmissionStatusBadge } from "./shared";

const VIEWS = [
  { id: "active", label: "In progress" },
  { id: "closed", label: "Done" },
  { id: "all", label: "All" },
];

export default function SubmissionsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [view, setView] = useTabParam("active", "view");
  const [q, setQ] = useState("");
  const query = useDeferredValue(q.trim());
  const active = view === "active" ? true : view === "closed" ? false : undefined;
  const { data, isLoading, error } = useSubmissions(slug, { q: query || undefined, active });
  const [creating, setCreating] = useState(false);
  const create = useCreateSubmission(slug);
  const navigate = useNavigate();

  const newButton = canWrite && (
    <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
      New submission
    </Button>
  );

  return (
    <div>
      <PageHeader title="Submissions" description="Papers sent to venues: deadlines, status, the reviewers' points and our answers." actions={newButton} />
      <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <Tabs tabs={VIEWS} value={view} onChange={setView} className="sm:border-b-0" />
        <div className="relative sm:w-72">
          <Search size={15} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted" aria-hidden />
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search title or venue" aria-label="Search submissions" className="h-9 pl-9" />
        </div>
      </div>

      {error ? (
        <ErrorBox error={error} />
      ) : isLoading ? (
        <div className="flex justify-center py-12">
          <Spinner label="Loading submissions" />
        </div>
      ) : !data || data.items.length === 0 ? (
        query || view !== "active" ? (
          <EmptyState icon={<Search />} title="No submissions here">
            {query ? "Try other words." : "Nothing in this list yet."}
          </EmptyState>
        ) : (
          <EmptyState icon={<Send />} title="No papers in progress" action={newButton}>
            Add a paper when you plan to send it to a venue. Track the deadline, collect the reviewers' points, answer each one and export the rebuttal.
          </EmptyState>
        )
      ) : (
        <ul className="grid gap-3 md:grid-cols-2">
          {data.items.map((s) => (
            <li key={s.id}>
              <SubmissionCard slug={slug} s={s} />
            </li>
          ))}
        </ul>
      )}

      {creating && (
        <SubmissionFormModal
          open
          onClose={() => setCreating(false)}
          title="New submission"
          submitLabel="Add submission"
          pending={create.isPending}
          error={create.error}
          onSubmit={(body) => create.mutate(body, { onSuccess: (s) => navigate(`/p/${slug}/submissions/${s.id}`) })}
        />
      )}
    </div>
  );
}

function SubmissionCard({ slug, s }: { slug: string; s: Submission }) {
  return (
    <Link
      to={`/p/${slug}/submissions/${s.id}`}
      className="group flex h-full flex-col gap-2 rounded-lg border border-line bg-surface p-4 shadow-xs transition hover:border-line-strong hover:shadow-sm"
    >
      <div className="flex items-start justify-between gap-3">
        <h3 className="min-w-0 font-medium text-fg group-hover:text-accent">{s.title}</h3>
        <SubmissionStatusBadge status={s.status} className="shrink-0" />
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted">
        {s.venue ? (
          <span className="truncate">
            {s.venue}
            {s.track && ` · ${s.track}`}
          </span>
        ) : (
          <span className="italic">No venue yet</span>
        )}
        <DeadlineChip deadline={s.deadline} daysLeft={s.days_left} status={s.status} />
      </div>
      {s.paper_doc && (
        <span className="inline-flex items-center gap-1 text-xs text-muted">
          <FileText size={12} aria-hidden /> {s.paper_doc.title}
        </span>
      )}
      {s.progress.total > 0 && <ProgressBar progress={s.progress} className="mt-auto pt-1" />}
    </Link>
  );
}
