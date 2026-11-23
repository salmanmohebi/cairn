import { Bug, Database, Plus, StickyNote } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { DATASET_ROLES, DATASET_STATUSES, ISSUE_KIND_LABELS, useDatasets, useIssues, type Dataset } from "@/api/data";
import { Badge, Button, EmptyState, ErrorBox, PageHeader, PageSpinner, StatusBadge, TimeAgo, uniqueIssues } from "@/components";
import { FilterBar } from "@/components/FilterBar";
import { useLite } from "@/layout/lite";
import { LiteEmpty, LiteLink, LiteList, LiteRow, LiteSearch, LiteSection, QuietStatus, notShared, plainText } from "@/layout/LiteParts";
import { openReportIssue } from "@/layout/reportIssue";
import { DataTabs } from "./DataTabs";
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
  const [lite] = useLite();
  return lite ? <LiteDataPage /> : <FullDatasetsPage />;
}

/**
 * Data in Cairn Lite (layout/lite.ts): the datasets as a calm list, then a short list of the open
 * data issues. The full Issues list (filters, all statuses) and Locations stay one link away.
 */
function LiteDataPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [q, setQ] = useState("");
  const [adding, setAdding] = useState(false);
  const { data, isLoading, error } = useDatasets(slug, { q, sort: "name" });
  const issues = useIssues(slug, { sort: "severity", limit: 5 });
  const items = data?.items ?? [];
  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="Data"
        description="The datasets we use and make, and the known problems in them. Cairn keeps the description and where the data lives, not the data."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={15} />} onClick={() => setAdding(true)}>
              Add dataset
            </Button>
          )
        }
      />
      <div>
        <LiteSection id="datasets" title="Datasets" count={data?.total} action={<LiteSearch value={q} onChange={setQ} placeholder="Search datasets" className="w-40 sm:w-56" />}>
          {error ? (
            <ErrorBox error={error} />
          ) : isLoading ? (
            <PageSpinner />
          ) : items.length === 0 ? (
            <LiteEmpty>{q ? "No datasets match." : "No datasets yet. Describe each dataset you use or make: what is in it, where it is, and how it was made."}</LiteEmpty>
          ) : (
            <LiteList>
              {items.map((ds) => (
                <LiteRow
                  key={ds.id}
                  to={`/p/${slug}/datasets/${ds.id}`}
                  dim={ds.status !== "active"}
                  title={ds.name}
                  sub={plainText(ds.card?.summary || ds.description) || undefined}
                  meta={
                    <>
                      <span>{ds.role}</span>
                      <span aria-hidden>·</span>
                      <span>
                        updated <TimeAgo date={ds.updated_at} />
                      </span>
                      {ds.open_issue_count > 0 && (
                        <>
                          <span aria-hidden>·</span>
                          <span className="text-danger">
                            {ds.open_issue_count} open issue{ds.open_issue_count === 1 ? "" : "s"}
                          </span>
                        </>
                      )}
                    </>
                  }
                  right={ds.status !== "active" ? <QuietStatus status={ds.status} /> : undefined}
                />
              ))}
            </LiteList>
          )}
        </LiteSection>
        {!notShared(issues.error) && (
          <LiteSection
            id="data-issues"
            title="Open data issues"
            count={issues.data?.total}
            action={
              canWrite && (
                <button type="button" onClick={() => openReportIssue()} className="text-sm text-muted hover:text-accent">
                  Report an issue
                </button>
              )
            }
            link={{ to: `/p/${slug}/issues`, label: "All issues" }}
          >
            {issues.error ? (
              <ErrorBox error={issues.error} />
            ) : issues.isLoading ? (
              <PageSpinner />
            ) : (issues.data?.items.length ?? 0) === 0 ? (
              <LiteEmpty>No open issues. When someone finds a problem in the data or code, report it once so everyone sees what it affects.</LiteEmpty>
            ) : (
              <LiteList>
                {issues.data!.items.map((i) => (
                  <LiteRow
                    key={i.id}
                    to={`/p/${slug}/issues/${i.number}`}
                    title={
                      <>
                        <span className="mr-1 font-normal text-muted">#{i.number}</span>
                        {i.title}
                      </>
                    }
                    meta={
                      <>
                        <span className={i.severity === "high" || i.severity === "critical" ? "text-danger" : undefined}>{i.severity}</span>
                        <span aria-hidden>·</span>
                        <span>{ISSUE_KIND_LABELS[i.kind]}</span>
                        {i.affects.length > 0 && (
                          <>
                            <span aria-hidden>·</span>
                            <span className="min-w-0 truncate">
                              affects {i.affects.length} item{i.affects.length === 1 ? "" : "s"}
                            </span>
                          </>
                        )}
                        {i.workaround && (
                          <>
                            <span aria-hidden>·</span>
                            <span>has a workaround</span>
                          </>
                        )}
                      </>
                    }
                    right={<QuietStatus status={i.status} />}
                  />
                ))}
              </LiteList>
            )}
          </LiteSection>
        )}
      </div>
      <p className="mt-8 text-sm text-muted">
        <LiteLink to={`/p/${slug}/locations`}>Where the data lives (locations)</LiteLink>
      </p>
      <DatasetFormModal open={adding} onClose={() => setAdding(false)} projectSlug={slug} />
    </div>
  );
}

function FullDatasetsPage() {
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
      <DataTabs slug={slug} active="datasets" />
      <PageHeader
        title="Data"
        description="Datasets: what they contain, where they live and how they were made. Cairn keeps only metadata and pointers; the data stays where it is."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={15} />} onClick={() => setAdding(true)}>
              Add dataset
            </Button>
          )
        }
      />
      <FilterBar
        search={{ value: q, onChange: setQ, placeholder: "Search datasets…", label: "Search datasets" }}
        filters={[
          { id: "role", label: "Role", value: role, onChange: setRole, options: DATASET_ROLES.map((r) => ({ value: r, label: r })) },
          { id: "status", label: "Status", value: status, onChange: setStatus, options: DATASET_STATUSES.map((st) => ({ value: st, label: st })) },
        ]}
        sort={{
          value: sort,
          onChange: setSort,
          options: [
            { value: "name", label: "By name" },
            { value: "updated", label: "Recently updated" },
            { value: "new", label: "Newest" },
          ],
        }}
        onClear={() => (setQ(""), setRole(""), setStatus(""))}
      />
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
