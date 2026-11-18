import { Bug, Database, MapPin, Plus, Search, StickyNote } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { DATASET_ROLES, DATASET_STATUSES, useDatasets, type Dataset } from "@/api/data";
import { Badge, Button, ButtonLink, EmptyState, ErrorBox, Input, PageHeader, PageSpinner, Select, StatusBadge, TimeAgo, uniqueIssues } from "@/components";
import { DatasetFormModal } from "./DatasetForm";
import { PointerStatusSummary } from "./PointersPanel";

function DatasetCardItem({ ds, slug }: { ds: Dataset; slug: string }) {
  const vars = ds.card?.variables ?? [];
  return (
    <Link to={`/p/${slug}/datasets/${ds.id}`} className="group flex flex-col rounded-lg border border-line bg-surface p-4 shadow-xs transition-colors hover:border-accent/50">
      <div className="flex items-start justify-between gap-2">
        <h3 className="min-w-0 font-medium text-fg group-hover:text-accent">{ds.name}</h3>
        <span className="flex shrink-0 gap-1">
          {ds.status !== "active" && <StatusBadge status={ds.status} />}
          <Badge tone="info">{ds.role}</Badge>
        </span>
      </div>
      <p className="mt-0.5 font-mono text-xs text-muted">{ds.slug}</p>
      {(ds.card?.summary || ds.description) && <p className="mt-2 line-clamp-2 text-sm text-muted">{ds.card?.summary || ds.description}</p>}
      {vars.length > 0 && (
        <p className="mt-2 truncate text-xs text-muted">
          {vars
            .slice(0, 6)
            .map((v) => v.name)
            .join(" · ")}
          {vars.length > 6 && ` +${vars.length - 6}`}
        </p>
      )}
      <div className="mt-auto flex flex-wrap items-center gap-x-3 gap-y-1.5 pt-3 text-xs text-muted">
        <PointerStatusSummary counts={ds.pointer_status} />
        {ds.open_issue_count > 0 && (
          <span
            className="inline-flex items-center gap-1 text-danger"
            title={uniqueIssues(ds.open_issues)
              .map((h) => `${h.issue.number ? `#${h.issue.number} ` : ""}${h.issue.title}${h.depth > 0 ? ` (via ${h.via.title})` : ""}`)
              .join("\n")}
          >
            <Bug size={12} aria-hidden /> {ds.open_issue_count} open issue{ds.open_issue_count === 1 ? "" : "s"}
          </span>
        )}
        {ds.annotation_count > 0 && (
          <span className="inline-flex items-center gap-1">
            <StickyNote size={12} aria-hidden /> {ds.annotation_count}
          </span>
        )}
        <span className="ml-auto">
          updated <TimeAgo date={ds.updated_at} />
        </span>
      </div>
    </Link>
  );
}

export default function DatasetsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [q, setQ] = useState("");
  const [role, setRole] = useState("");
  const [status, setStatus] = useState("");
  const [sort, setSort] = useState("name");
  const [adding, setAdding] = useState(false);
  const { data, isLoading, error } = useDatasets(slug, { q, role, status, sort });
  const items = data?.items ?? [];
  const filtered = !!(q || role || status);

  return (
    <div>
      <PageHeader
        title="Data"
        description="Datasets: what they contain, where they live and how they were made. Cairn keeps only metadata and pointers; the data stays where it is."
        actions={
          <>
            <ButtonLink to={`/p/${slug}/locations`} icon={<MapPin size={15} />}>
              Locations
            </ButtonLink>
            <ButtonLink to={`/p/${slug}/issues`} icon={<Bug size={15} />}>
              Issues
            </ButtonLink>
            {canWrite && (
              <Button variant="primary" icon={<Plus size={15} />} onClick={() => setAdding(true)}>
                Add dataset
              </Button>
            )}
          </>
        }
      />
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <div className="relative min-w-48 flex-1 sm:max-w-sm">
          <Search size={14} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted" aria-hidden />
          <Input aria-label="Search datasets" placeholder="Search datasets…" value={q} onChange={(e) => setQ(e.target.value)} className="pl-8" />
        </div>
        <div className="w-[calc(50%-0.25rem)] sm:w-40">
          <Select aria-label="Role" value={role} onChange={(e) => setRole(e.target.value)} placeholder="Any role" options={[...DATASET_ROLES]} />
        </div>
        <div className="w-[calc(50%-0.25rem)] sm:w-40">
          <Select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)} placeholder="Any status" options={[...DATASET_STATUSES]} />
        </div>
        <div className="w-[calc(50%-0.25rem)] sm:w-44">
          <Select
            aria-label="Sort"
            value={sort}
            onChange={(e) => setSort(e.target.value)}
            options={[
              { value: "name", label: "By name" },
              { value: "updated", label: "Recently updated" },
              { value: "new", label: "Newest" },
            ]}
          />
        </div>
      </div>
      {error ? (
        <ErrorBox error={error} />
      ) : isLoading ? (
        <PageSpinner />
      ) : items.length === 0 ? (
        <EmptyState
          icon={<Database />}
          title={filtered ? "No datasets match" : "No datasets yet"}
          action={
            !filtered && canWrite ? (
              <Button variant="primary" icon={<Plus size={15} />} onClick={() => setAdding(true)}>
                Add the first dataset
              </Button>
            ) : undefined
          }
        >
          {filtered ? "Try other words or filters." : "Describe each dataset you use or make: what is in it, where it is, and how it was made. Agents and the CLI can add them too."}
        </EmptyState>
      ) : (
        <>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {items.map((ds) => (
              <DatasetCardItem key={ds.id} ds={ds} slug={slug} />
            ))}
          </div>
          {data && data.total > items.length && <p className="mt-3 text-xs text-muted">Showing {items.length} of {data.total}. Search to narrow down.</p>}
        </>
      )}
      <DatasetFormModal open={adding} onClose={() => setAdding(false)} projectSlug={slug} />
    </div>
  );
}
