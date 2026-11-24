/**
 * All results (Experiments › All results): every result as one calm list, newest first, with a
 * status filter and a search box. `?evidence=type:id` (from a dataset or run page) shows only
 * the results that use that item as evidence. "Did not work" (`?status=negative`) lists the
 * negative results: what was tried and did not help is part of the record.
 */
import { Plus, X } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useResults } from "@/api/log";
import { Button, ErrorBox, PageHeader, PageSpinner } from "@/components";
import { typeLabel } from "@/components/EntityLink";
import { LiteEmpty, LiteList, LiteSearch, Segmented } from "@/layout/LiteParts";
import { ResultRow } from "../experiments/rows";
import { useForAgainst } from "../home/looseEndsApi";
import { ResultFormModal } from "./ResultForm";

const PAGE = 30;

type Show = "" | "published" | "checked" | "draft" | "retracted" | "negative";

export default function ResultsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [params, setParams] = useSearchParams();
  const show = (["published", "checked", "draft", "retracted", "negative"].includes(params.get("status") ?? "") ? params.get("status") : "") as Show;
  // "Did not work" filters by outcome, the others by status
  const status = show === "negative" ? "" : show;
  const outcome = show === "negative" ? "negative" : "";
  const evidence = params.get("evidence") ?? "";
  const q = params.get("q") ?? "";
  const [limit, setLimit] = useState(PAGE);
  const [sharing, setSharing] = useState(false);

  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
    setLimit(PAGE);
  };

  const { data, isLoading, error, isFetching } = useResults(slug, { status, outcome, evidence, sort: "new", q, limit });
  const items = data?.items ?? [];
  // "1 supports · 1 contradicts": other results that rest on each one (one request)
  const fa = useForAgainst(slug, items.map((r) => `finding:${r.id}`));
  const filtered = !!(show || evidence || q);
  const [evType, evId] = evidence.split(":");

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="All results"
        breadcrumbs={[{ label: "Experiments", to: `/p/${slug}/experiments` }, { label: "All results" }]}
        description="What the team found, with figures and the runs, data and ideas behind each claim."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={15} />} onClick={() => setSharing(true)}>
              New result
            </Button>
          )
        }
      />
      <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-center">
        <div className="-mx-1 max-w-full overflow-x-auto px-1 [&_button]:whitespace-nowrap">
        <Segmented<Show>
          label="Status"
          value={show}
          onChange={(v) => set("status", v)}
          options={[
            { value: "", label: "All" },
            { value: "published", label: "Published" },
            { value: "checked", label: "Checked" },
            { value: "draft", label: "Draft" },
            { value: "negative", label: "Did not work" },
          ]}
        />
        </div>
        <LiteSearch value={q} onChange={(v) => set("q", v)} placeholder="Search results" className="sm:ml-auto sm:w-64" />
      </div>
      {evidence && (
        <p className="mb-3 flex items-center gap-2 text-sm text-muted">
          Results that use {typeLabel(evType ?? "").toLowerCase()} {evId} as evidence
          <button type="button" onClick={() => set("evidence", "")} className="rounded p-0.5 hover:bg-subtle hover:text-fg" aria-label="Show all results">
            <X size={14} aria-hidden />
          </button>
        </p>
      )}
      {error ? (
        <ErrorBox error={error} />
      ) : isLoading ? (
        <PageSpinner />
      ) : items.length === 0 ? (
        <LiteEmpty>
          {show === "negative" && !evidence && !q
            ? "Nothing marked “Did not work” yet. When something does not help, share it with the outcome “Did not work”: it saves the next person the run."
            : filtered
              ? "No results match."
              : "No results yet. A result is a claim with the evidence behind it."}
        </LiteEmpty>
      ) : (
        <>
          <LiteList>
            {items.map((r) => (
              <ResultRow key={r.id} slug={slug} r={r} fa={fa[`finding:${r.id}`]} />
            ))}
          </LiteList>
          <div className="mt-3 flex items-center justify-between gap-3 text-xs text-muted">
            <span>
              {data!.total} result{data!.total === 1 ? "" : "s"}
              {data!.total > items.length && `, showing ${items.length}`}
            </span>
            {data!.total > items.length && (
              <Button size="sm" variant="ghost" loading={isFetching} onClick={() => setLimit((l) => l + PAGE)}>
                Show more
              </Button>
            )}
          </div>
        </>
      )}
      <ResultFormModal projectSlug={slug} open={sharing} onClose={() => setSharing(false)} />
    </div>
  );
}
