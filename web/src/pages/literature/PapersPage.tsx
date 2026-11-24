/**
 * Literature (a Full Cairn row): the papers the team reads. "Suggested" papers (from people and
 * agents, MCP add_paper(suggest=true)) wait at the top until someone adds or dismisses them.
 */
import { Check, Download, Plus, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router";
import { apiUrl } from "@/api/client";
import { useCanWrite, useProjectSlug } from "@/api/core";
import {
  PAPER_STATUS_LABELS,
  PAPER_STATUSES,
  plainText,
  shortAuthors,
  useAcceptSuggestion,
  usePapers,
  useRejectSuggestion,
  useReopenSuggestion,
  useSuggestions,
  type Paper,
  type PaperStatus,
  type Suggestion,
} from "@/api/lit";
import { ActorBadge, Button, ErrorBox, PageHeader, PageSpinner, Select, buttonClass } from "@/components";
import { Dot } from "@/components/Badge";
import { statusTone } from "@/components/StatusBadge";
import { LiteEmpty, LiteList, LiteRow, LiteSearch, LiteSection } from "@/layout/LiteParts";
import { FullNote } from "@/pages/guide/FullNote";
import { AddPaperModal, litPath, NotFoundNote, OutsideLink, useLookupStates } from "./shared";

const PAGE = 50;

export default function PapersPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [params, setParams] = useSearchParams();
  const [adding, setAdding] = useState(false);
  const [limit, setLimit] = useState(PAGE);
  const q = params.get("q") ?? "";
  const status = params.get("status") ?? "";
  const tag = params.get("tag") ?? "";
  const setParam = (k: string, v: string) => {
    const next = new URLSearchParams(params);
    if (v) next.set(k, v);
    else next.delete(k);
    setParams(next, { replace: true });
    setLimit(PAGE);
  };

  const list = usePapers(slug, { q: q || undefined, status: status || undefined, tag: tag || undefined, sort: "new", limit });
  const items = list.data?.items ?? [];
  const total = list.data?.total ?? 0;
  const filtered = !!(q || status || tag);

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="Literature"
        description="Papers the team reads and uses: why they matter, notes, and where we use them."
        actions={
          <>
            {total > 0 && (
              <a
                href={apiUrl(`/projects/${slug}/papers/export.bib`, { status: status || undefined, tag: tag || undefined })}
                download
                className={buttonClass("ghost", "md")}
                title={filtered ? "BibTeX of the papers that match the filters" : "BibTeX of all papers"}
              >
                <Download size={15} aria-hidden /> Export .bib
              </a>
            )}
            {canWrite && (
              <Button variant="primary" icon={<Plus size={15} />} onClick={() => setAdding(true)}>
                Add paper
              </Button>
            )}
          </>
        }
      />
      <FullNote />

      <Suggested slug={slug} canWrite={canWrite} focus={params.get("show") === "suggested"} />

      <LiteSection title="Papers" count={list.data ? total : undefined} id="papers">
        <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:items-center">
          <Select
            aria-label="Reading status"
            className="h-8! text-sm sm:w-40"
            value={status}
            onChange={(e) => setParam("status", e.target.value)}
            placeholder="Any status"
            options={PAPER_STATUSES.map((s) => ({ value: s, label: PAPER_STATUS_LABELS[s] }))}
          />
          {tag && (
            <button
              type="button"
              onClick={() => setParam("tag", "")}
              className="inline-flex h-8 items-center gap-1 self-start rounded-control bg-subtle px-2.5 text-sm text-fg hover:text-accent sm:self-auto"
              aria-label={`Remove the tag filter ${tag}`}
            >
              #{tag} <X size={13} aria-hidden />
            </button>
          )}
          <LiteSearch value={q} onChange={(v) => setParam("q", v)} placeholder="Search papers" className="sm:ml-auto sm:w-64" />
        </div>
        {list.isLoading && <PageSpinner label="Loading papers…" />}
        <ErrorBox error={list.error} />
        {list.data && items.length === 0 && (
          <LiteEmpty>{filtered ? "No papers match." : "No papers yet. Add papers by arXiv link, DOI or OpenReview link, with a line on why they matter."}</LiteEmpty>
        )}
        {items.length > 0 && <PaperRows slug={slug} items={items} />}
        {items.length < total && (
          <div className="mt-4 flex justify-center">
            <Button variant="ghost" loading={list.isFetching} onClick={() => setLimit((l) => l + PAGE)}>
              Show more ({total - items.length} left)
            </Button>
          </div>
        )}
      </LiteSection>

      <AddPaperModal slug={slug} open={adding} onClose={() => setAdding(false)} />
    </div>
  );
}

/** The rows, with the lookup state of the papers an agent added (one request). */
function PaperRows({ slug, items }: { slug: string; items: Paper[] }) {
  const states = useLookupStates(
    slug,
    items.filter((p) => !!p.created_by?.agent).map((p) => p.id),
  );
  return (
    <LiteList>
      {items.map((p) => (
        <PaperRow key={p.id} slug={slug} paper={p} notFound={states[p.id] === "not_found"} />
      ))}
    </LiteList>
  );
}

function PaperRow({ slug, paper: p, notFound = false }: { slug: string; paper: Paper; notFound?: boolean }) {
  const venue = p.venue && p.venue !== "arXiv" ? p.venue : p.arxiv_id ? "arXiv" : "";
  const meta = [shortAuthors(p.authors), venue, p.year].filter(Boolean).join(" · ");
  return (
    <LiteRow
      to={litPath(slug, `/${p.id}`)}
      title={p.title}
      sub={plainText(p.why) || undefined}
      meta={
        <>
          {meta && <span>{meta}</span>}
          {p.tags.slice(0, 4).map((t) => (
            <span key={t}>#{t}</span>
          ))}
          {notFound && <NotFoundNote />}
        </>
      }
      right={<PaperStatusText status={p.status} />}
      dim={p.status === "not_relevant"}
    />
  );
}

function PaperStatusText({ status }: { status: PaperStatus }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-meta whitespace-nowrap text-muted">
      <Dot tone={statusTone(status)} />
      {PAPER_STATUS_LABELS[status] ?? status}
    </span>
  );
}

/** Papers suggested by people and agents. "Add" puts one in the library (To read); "Dismiss"
 * says no. Hidden when nothing waits (unless the page was opened with ?show=suggested). */
function Suggested({ slug, canWrite, focus }: { slug: string; canWrite: boolean; focus: boolean }) {
  const list = useSuggestions(slug, { status: "pending", sort: "new", limit: 20 });
  const accept = useAcceptSuggestion(slug);
  const reject = useRejectSuggestion(slug);
  const reopen = useReopenSuggestion(slug);
  const [dismissed, setDismissed] = useState<Suggestion | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const items = list.data?.items ?? [];
  const total = list.data?.total ?? 0;
  const lookups = useLookupStates(
    slug,
    items.filter((s) => s.source === "agent").map((s) => s.id),
    "suggestion",
  );

  useEffect(() => {
    if (focus && list.data) ref.current?.scrollIntoView({ block: "start" });
  }, [focus, list.data]);

  if (!list.data || (total === 0 && !focus && !dismissed)) return null;
  const busy = (s: Suggestion) => (accept.isPending && accept.variables?.id === s.id) || (reject.isPending && reject.variables?.id === s.id);

  return (
    <div ref={ref} className="mb-10 scroll-mt-20">
      <LiteSection title="Suggested" count={total} id="suggested">
        {dismissed && (
          <p role="status" className="mb-2 text-sm text-muted">
            Dismissed “{dismissed.title}”.{" "}
            <button
              type="button"
              className="text-accent hover:underline"
              disabled={reopen.isPending}
              onClick={() => reopen.mutate(dismissed.id, { onSuccess: () => setDismissed(null) })}
            >
              Undo
            </button>
          </p>
        )}
        {items.length === 0 ? (
          <LiteEmpty>No suggested papers wait. People and agents can suggest papers; they show here.</LiteEmpty>
        ) : (
          <LiteList>
            {items.map((s) => {
              const meta = [shortAuthors(s.authors), s.venue, s.year].filter(Boolean).join(" · ");
              return (
                <li key={s.id} className="flex flex-col gap-2 py-3 sm:flex-row sm:items-start sm:gap-4 sm:px-2">
                  <div className="min-w-0 flex-1">
                    <p className="font-medium break-words text-fg">{s.title}</p>
                    {s.reason && <p className="mt-0.5 line-clamp-2 text-sm text-muted">{s.reason}</p>}
                    <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-meta text-muted">
                      {meta && <span>{meta}</span>}
                      <span className="inline-flex items-center gap-1">
                        suggested by <ActorBadge actor={s.created_by} size="sm" showAvatar={false} />
                      </span>
                      <OutsideLink fields={s} label="Open paper" />
                      {lookups[s.id] === "not_found" && <NotFoundNote />}
                    </div>
                  </div>
                  {canWrite && (
                    <div className="flex shrink-0 gap-2">
                      <Button
                        size="sm"
                        icon={<Check size={14} />}
                        disabled={busy(s)}
                        loading={accept.isPending && accept.variables?.id === s.id}
                        onClick={() => accept.mutate({ id: s.id, status: "to_read", why: s.source === "radar" ? "" : s.reason })}
                      >
                        Add
                      </Button>
                      <Button
                        size="sm"
                        variant="ghost"
                        icon={<X size={14} />}
                        disabled={busy(s)}
                        loading={reject.isPending && reject.variables?.id === s.id}
                        onClick={() => reject.mutate({ id: s.id, reason: "" }, { onSuccess: () => setDismissed(s) })}
                      >
                        Dismiss
                      </Button>
                    </div>
                  )}
                </li>
              );
            })}
          </LiteList>
        )}
        <ErrorBox error={accept.error || reject.error || reopen.error} className="mt-2" />
      </LiteSection>
    </div>
  );
}
