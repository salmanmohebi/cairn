import { BookOpen, Download, Inbox, Plus, Radar, Search, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { apiUrl } from "@/api/client";
import { useCanWrite, useProjectSlug } from "@/api/core";
import {
  PAPER_STATUS_LABELS,
  PAPER_STATUSES,
  plainText,
  shortAuthors,
  usePaperFacets,
  usePapers,
  type Paper,
  type PaperListParams,
} from "@/api/lit";
import { ActorBadge, Button, ButtonLink, EmptyState, buttonClass, ErrorBox, Input, PageHeader, Select, Spinner, StatusBadge, TimeAgo } from "@/components";
import { AddPaperModal, LitNav, litPath, OutsideLink, StatusPicker, TagChip, useDebounced } from "./shared";

const PAGE = 50;

const SORTS = [
  { value: "new", label: "Newest first" },
  { value: "updated", label: "Recently changed" },
  { value: "year", label: "Publication year" },
  { value: "title", label: "Title A–Z" },
];

/** Literature: the project's paper library with search, status and tag filters. */
export default function PapersPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [params, setParams] = useSearchParams();
  const [modal, setModal] = useState<"paper" | "suggest" | null>(null);
  const [limit, setLimit] = useState(PAGE);

  const q = params.get("q") ?? "";
  const status = params.get("status") ?? "";
  const tags = (params.get("tag") ?? "").split(",").filter(Boolean);
  const sort = (params.get("sort") ?? "new") as NonNullable<PaperListParams["sort"]>;
  const [text, setText] = useState(q);
  const debounced = useDebounced(text);

  const update = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
    setLimit(PAGE);
  };
  useEffect(() => {
    if (debounced !== q) update("q", debounced);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debounced]);

  const toggleTag = (t: string) => update("tag", (tags.includes(t) ? tags.filter((x) => x !== t) : [...tags, t]).join(","));
  const clearAll = () => {
    setText("");
    setParams(new URLSearchParams(), { replace: true });
  };

  const list = usePapers(slug, { q: q || undefined, status: status || undefined, tag: tags.join(",") || undefined, sort, limit });
  const facets = usePaperFacets(slug);
  const filtered = !!(q || status || tags.length);
  const items = list.data?.items ?? [];
  const total = list.data?.total ?? 0;

  return (
    <div>
      <PageHeader
        title="Literature"
        description="Papers the team reads and uses: why they matter, notes, and where we use them."
        actions={
          <>
            {total > 0 && (
              <a
                href={apiUrl(`/projects/${slug}/papers/export.bib`, { status: status || undefined, tag: tags.join(",") || undefined })}
                download
                className={buttonClass("ghost", "md")}
                title={filtered ? "BibTeX of the papers that match the status and tag filters" : "BibTeX of all papers"}
              >
                <Download size={15} aria-hidden /> Export .bib
              </a>
            )}
            {canWrite && (
              <>
                <Button icon={<Inbox size={15} />} onClick={() => setModal("suggest")}>
                  Suggest
                </Button>
                <Button variant="primary" icon={<Plus size={15} />} onClick={() => setModal("paper")}>
                  Add paper
                </Button>
              </>
            )}
          </>
        }
      />
      <LitNav slug={slug} />

      <div className="mb-3 flex flex-col gap-2 sm:flex-row sm:items-center">
        <div className="relative min-w-0 flex-1">
          <Search size={15} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted" aria-hidden />
          <Input aria-label="Search papers" className="pl-9" placeholder="Search title, authors, abstract, notes…" value={text} onChange={(e) => setText(e.target.value)} />
        </div>
        <div className="flex gap-2">
          <Select
            aria-label="Status"
            className="sm:w-40"
            value={status}
            onChange={(e) => update("status", e.target.value)}
            placeholder="Any status"
            options={PAPER_STATUSES.map((s) => ({ value: s, label: `${PAPER_STATUS_LABELS[s]}${facets.data ? ` (${facets.data.statuses[s] ?? 0})` : ""}` }))}
          />
          <Select aria-label="Sort" className="sm:w-44" value={sort} onChange={(e) => update("sort", e.target.value === "new" ? "" : e.target.value)} options={SORTS} />
        </div>
      </div>

      {facets.data && facets.data.tags.length > 0 && (
        <div className="mb-4 flex flex-wrap items-center gap-1.5">
          {facets.data.tags.slice(0, 30).map((t) => (
            <TagChip key={t.tag} tag={t.tag} count={t.count} active={tags.includes(t.tag)} onClick={() => toggleTag(t.tag)} />
          ))}
        </div>
      )}

      {filtered && (
        <div className="mb-3 flex items-center gap-2 text-sm text-muted">
          <span>
            {total} {total === 1 ? "paper" : "papers"} match
          </span>
          <button type="button" onClick={clearAll} className="inline-flex items-center gap-1 text-accent hover:underline">
            <X size={13} /> Clear filters
          </button>
          {list.isFetching && <Spinner size={13} />}
        </div>
      )}

      {list.isLoading ? (
        <div className="flex justify-center py-16">
          <Spinner label="Loading papers…" />
        </div>
      ) : list.error ? (
        <ErrorBox error={list.error} />
      ) : items.length === 0 ? (
        filtered ? (
          <EmptyState icon={<Search />} title="No papers match" action={<Button onClick={clearAll}>Clear filters</Button>}>
            Try other words, or remove a tag or status filter.
          </EmptyState>
        ) : (
          <EmptyState
            icon={<BookOpen />}
            title="No papers yet"
            action={
              canWrite && (
                <div className="flex flex-wrap justify-center gap-2">
                  <Button variant="primary" icon={<Plus size={15} />} onClick={() => setModal("paper")}>
                    Add the first paper
                  </Button>
                  <ButtonLink to={litPath(slug, "/radar")} icon={<Radar size={15} />}>
                    Set up the radar
                  </ButtonLink>
                </div>
              )
            }
          >
            Add papers by arXiv link, DOI or OpenReview link. The radar can also find new papers for you.
          </EmptyState>
        )
      ) : (
        <>
          <ul className="divide-y divide-line rounded-lg border border-line bg-surface">
            {items.map((p) => (
              <PaperRow key={p.id} slug={slug} paper={p} canWrite={canWrite} activeTags={tags} onTag={toggleTag} />
            ))}
          </ul>
          {items.length < total && (
            <div className="mt-4 flex justify-center">
              <Button loading={list.isFetching} onClick={() => setLimit((l) => l + PAGE)}>
                Show more ({total - items.length} left)
              </Button>
            </div>
          )}
        </>
      )}

      <AddPaperModal slug={slug} open={modal !== null} mode={modal ?? "paper"} onClose={() => setModal(null)} />
    </div>
  );
}

function PaperRow({ slug, paper: p, canWrite, activeTags, onTag }: { slug: string; paper: Paper; canWrite: boolean; activeTags: string[]; onTag: (t: string) => void }) {
  const meta = [shortAuthors(p.authors), p.venue && p.venue !== "arXiv" ? p.venue : p.arxiv_id ? "arXiv" : "", p.year].filter(Boolean);
  return (
    <li className="flex flex-col gap-2 px-4 py-3 sm:flex-row sm:items-start sm:gap-4">
      <div className="min-w-0 flex-1">
        <Link to={litPath(slug, `/${p.id}`)} className="font-medium text-fg hover:text-accent">
          {p.title}
        </Link>
        {(meta.length > 0 || p.citekey) && (
          <p className="mt-0.5 truncate text-sm text-muted">
            {meta.join(" · ")}
            {p.citekey && (
              <code className="ml-2 rounded bg-subtle px-1 text-xs" title="BibTeX key (used in Export .bib)">
                {p.citekey}
              </code>
            )}
          </p>
        )}
        {p.why && <p className="mt-1 line-clamp-2 text-sm text-fg/80">{plainText(p.why)}</p>}
        <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs text-muted">
          {p.tags.map((t) => (
            <TagChip key={t} tag={t} active={activeTags.includes(t)} onClick={() => onTag(t)} />
          ))}
          <span className="inline-flex items-center gap-1">
            added <TimeAgo date={p.created_at} /> by <ActorBadge actor={p.created_by} size="sm" showAvatar={false} />
          </span>
          <OutsideLink fields={p} className="ml-1" />
        </div>
      </div>
      <div className="shrink-0">{canWrite ? <StatusPicker slug={slug} paper={p} /> : <StatusBadge status={p.status} />}</div>
    </li>
  );
}
