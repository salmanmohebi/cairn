import { Plus } from "lucide-react";
import { useState } from "react";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useDatasets, useIssues, type Dataset } from "@/api/data";
import { Button, ErrorBox, PageHeader, PageSpinner, TimeAgo, uniqueIssues } from "@/components";
import { LiteEmpty, LiteLink, LiteList, LiteRow, LiteSearch, LiteSection, QuietStatus, notShared, plainText } from "@/layout/LiteParts";
import { openReportIssue } from "@/layout/reportIssue";
import { DatasetFormModal } from "./DatasetForm";
import { IssueRow } from "./IssuesPage";

/**
 * Data: the datasets as a calm list, then the open issues (data bugs, code bugs, errata; each row
 * shows its kind). "All issues" (every status) and "Data locations" are one link away.
 */
export default function DatasetsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [q, setQ] = useState("");
  const [adding, setAdding] = useState(false);
  const { data, isLoading, error } = useDatasets(slug, { q, sort: "name" });
  const issues = useIssues(slug, { status: "active", sort: "severity", limit: 5 });
  const items = data?.items ?? [];
  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="Data"
        description="The datasets we use and make, and the known problems in them. Cairn keeps the description and where the data lives, not the data."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={15} />} onClick={() => setAdding(true)}>
              New dataset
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
                      <IssueCount hits={ds.open_issues} />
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
            title="Open issues"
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
                  <IssueRow key={i.id} slug={slug} issue={i} />
                ))}
              </LiteList>
            )}
          </LiteSection>
        )}
      </div>
      <p className="mt-8 text-sm text-muted">
        <LiteLink to={`/p/${slug}/locations`}>Data locations</LiteLink>
      </p>
      <DatasetFormModal open={adding} onClose={() => setAdding(false)} projectSlug={slug} />
    </div>
  );
}


/** "1 open issue" for issues on the dataset itself; "issue upstream" (quiet) for issues it gets
 * from the data it is made from. */
function IssueCount({ hits }: { hits: Dataset["open_issues"] }) {
  const all = uniqueIssues(hits ?? []);
  const own = all.filter((h) => h.depth === 0).length;
  const upstream = all.length - own;
  if (!own && !upstream) return null;
  return (
    <>
      <span aria-hidden>·</span>
      {own > 0 ? (
        <span className="text-danger">
          {own} open issue{own === 1 ? "" : "s"}
        </span>
      ) : (
        <span className="text-warn" title="An issue in the data this dataset is made from">
          {upstream === 1 ? "issue upstream" : `${upstream} issues upstream`}
        </span>
      )}
    </>
  );
}
