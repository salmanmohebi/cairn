/** Submissions (a Full Cairn row): papers sent to venues, their reviews and our answers. */
import { Plus } from "lucide-react";
import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useCreateSubmission, useSubmissions, type Submission } from "@/api/extras";
import { Button, ErrorBox, PageHeader, PageSpinner } from "@/components";
import { LiteEmpty, LiteList, LiteRow, LiteSearch, QuietStatus, Segmented } from "@/layout/LiteParts";
import { FullNote } from "@/pages/guide/FullNote";
import { DeadlineChip, SubmissionFormModal } from "./shared";

type View = "active" | "closed" | "all";

export default function SubmissionsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [params, setParams] = useSearchParams();
  const view: View = params.get("view") === "closed" ? "closed" : params.get("view") === "all" ? "all" : "active";
  const q = params.get("q") ?? "";
  const setParam = (k: string, v: string) => {
    const next = new URLSearchParams(params);
    if (v) next.set(k, v);
    else next.delete(k);
    setParams(next, { replace: true });
  };
  const active = view === "active" ? true : view === "closed" ? false : undefined;
  const { data, isLoading, error } = useSubmissions(slug, { q: q || undefined, active });
  const [creating, setCreating] = useState(false);
  const create = useCreateSubmission(slug);
  const navigate = useNavigate();
  const items = data?.items ?? [];

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="Submissions"
        description="Papers sent to venues: deadlines, status, the reviewers' points and our answers."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
              New submission
            </Button>
          )
        }
      />
      <FullNote />
      <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-center">
        <Segmented
          label="Show"
          value={view}
          onChange={(v) => setParam("view", v === "active" ? "" : v)}
          options={[
            { value: "active", label: "In progress" },
            { value: "closed", label: "Done" },
            { value: "all", label: "All" },
          ]}
        />
        <LiteSearch value={q} onChange={(v) => setParam("q", v)} placeholder="Search title or venue" className="sm:ml-auto sm:w-64" />
      </div>
      {isLoading && <PageSpinner label="Loading submissions…" />}
      <ErrorBox error={error} />
      {data && items.length === 0 && (
        <LiteEmpty>
          {q || view !== "active"
            ? "No submissions here."
            : "No papers in progress. Add a paper when you plan to send it to a venue: track the deadline, collect the reviewers' points and answer each one."}
        </LiteEmpty>
      )}
      {items.length > 0 && (
        <LiteList>
          {items.map((s) => (
            <SubmissionRow key={s.id} slug={slug} s={s} />
          ))}
        </LiteList>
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

function SubmissionRow({ slug, s }: { slug: string; s: Submission }) {
  const { total, addressed } = s.progress;
  return (
    <LiteRow
      to={`/p/${slug}/submissions/${s.id}`}
      title={s.title}
      dim={s.status === "rejected" || s.status === "withdrawn"}
      meta={
        <>
          <span>{s.venue ? `${s.venue}${s.track ? ` · ${s.track}` : ""}` : "No venue yet"}</span>
          <DeadlineChip deadline={s.deadline} daysLeft={s.days_left} status={s.status} />
          {total > 0 && (
            <>
              <span aria-hidden>·</span>
              <span>
                {addressed} of {total} review points answered
              </span>
            </>
          )}
          {s.paper_doc && (
            <>
              <span aria-hidden>·</span>
              <span>{s.paper_doc.title}</span>
            </>
          )}
        </>
      }
      right={<QuietStatus status={s.status} />}
    />
  );
}
