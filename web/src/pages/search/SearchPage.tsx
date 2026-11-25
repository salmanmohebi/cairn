import clsx from "clsx";
import { ChevronLeft, ChevronRight, Search as SearchIcon, SearchX } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { ApiError } from "@/api/client";
import { useMe, useProjects, useSearch, type EntityType, type SearchHit } from "@/api/core";
import { Badge, Button, EmptyState, ErrorBox, Input, PageHeader, Spinner, typeLabel } from "@/components";
import { useLite } from "@/layout/lite";
import { addFilter, FILTER_HINTS, freeWords } from "./filters";
import { Highlight } from "./Highlight";

const PAGE = 20;

/** Type chips: the types of the sidebar rows, in their order (Full Cairn adds papers and
 * submissions). Hits of other types (old boards, chapters, decks) still show without a chip. */
const SEARCH_TYPES: EntityType[] = ["idea", "thread", "task", "meeting", "decision", "dataset", "issue", "finding", "run", "step", "doc", "file", "comment"];
const FULL_TYPES: EntityType[] = ["paper", "submission"];

/**
 * Search page. In a project (/p/:slug/search) it searches that project; at /search it searches all
 * your projects (and public ones, if you choose). The query, types and page live in the URL.
 * 0.2.0: the box also takes filters (type: by: agent: is: since: until: on:, see ./filters.ts);
 * the server reads them, and a filter it cannot read shows as one muted line with the reason.
 */
export default function SearchPage() {
  const { slug } = useParams();
  const { data: me } = useMe();
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const types = (params.get("types") ?? "").split(",").filter(Boolean);
  const offset = Math.max(0, Number(params.get("offset") ?? 0) || 0);
  const includePublic = params.get("public") === "1" || (!!me && !me.user);
  const [draft, setDraft] = useState(q);
  const [lite] = useLite();
  const chipTypes = lite ? SEARCH_TYPES : [...SEARCH_TYPES, ...FULL_TYPES];
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => setDraft(q), [q]);
  // search as you type (debounced)
  useEffect(() => {
    if (draft === q) return;
    const t = setTimeout(() => update({ q: draft || null, offset: null }), 250);
    return () => clearTimeout(t);
  }, [draft]);
  useEffect(() => input.current?.focus(), []);

  const update = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(patch)) {
      if (v === null || v === "") next.delete(k);
      else next.set(k, v);
    }
    setParams(next, { replace: true });
  };
  const toggleType = (t: string) => {
    const set = new Set(types);
    if (set.has(t)) set.delete(t);
    else set.add(t);
    update({ types: [...set].join(",") || null, offset: null });
  };

  const { data: found, isFetching, error } = useSearch(slug, { q, types, limit: PAGE, offset, includePublic });
  // a filter the server cannot read (400): one muted line, not an error box, and no old hits
  const badFilter = error instanceof ApiError && error.status === 400 ? error.detail : null;
  const data = badFilter ? undefined : found;
  const hits = data?.items ?? [];
  const total = data?.total ?? 0;
  const words = freeWords(q);
  const addHint = (insert: string) => {
    const next = addFilter(draft, insert);
    setDraft(next);
    if (!insert.endsWith(":")) update({ q: next.trim() || null, offset: null });
    requestAnimationFrame(() => {
      const el = input.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(next.length, next.length);
    });
  };
  const projects = useProjects("default");
  const projectNames = new Map((projects.data?.items ?? []).map((p) => [p.slug, p.name]));

  return (
    <div className="max-w-3xl">
      <PageHeader
        title="Search"
        description={slug ? "Search everything in this project: ideas, questions, results, data, runs, docs and more." : "Search across all your projects."}
      />
      <form
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          update({ q: draft || null, offset: null });
        }}
        className="relative"
      >
        <SearchIcon size={16} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted" />
        <Input
          ref={input}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          placeholder="Search words or filters…"
          aria-label="Search words or filters"
          aria-describedby="search-filters"
          className="h-10 pl-9 pr-9 text-base"
          type="search"
        />
        {isFetching && <Spinner size={14} className="absolute top-1/2 right-3 -translate-y-1/2" />}
      </form>
      <p id="search-filters" className="mt-1.5 flex flex-wrap items-baseline gap-x-1.5 gap-y-0.5 text-meta text-muted">
        <span>Filters:</span>
        {FILTER_HINTS.map((h) => (
          <button
            key={h.label}
            type="button"
            onClick={() => addHint(h.insert)}
            className="rounded-control font-mono hover:text-fg hover:underline"
            title={h.insert.endsWith(":") ? `Add ${h.insert} and type a value` : `Add ${h.insert}`}
          >
            {h.label}
          </button>
        ))}
      </p>
      {badFilter && (
        <p role="status" className="mt-1.5 text-sm text-muted">
          {badFilter}
        </p>
      )}

      <div className="mt-3 flex flex-wrap gap-1.5" aria-label="Filter by type">
        {chipTypes.map((t) => {
          const on = types.includes(t);
          return (
            <button
              key={t}
              type="button"
              aria-pressed={on}
              onClick={() => toggleType(t)}
              className={clsx(
                "rounded-full border px-2.5 py-0.5 text-xs transition-colors",
                on ? "border-accent bg-accent-soft font-medium text-accent" : "border-line bg-surface text-muted hover:text-fg",
              )}
            >
              {typeLabel(t)}
            </button>
          );
        })}
        {types.length > 0 && (
          <button type="button" onClick={() => update({ types: null, offset: null })} className="px-2 text-xs text-accent hover:underline">
            Clear
          </button>
        )}
      </div>
      {!slug && me?.user && (
        <label className="mt-3 inline-flex items-center gap-2 text-sm text-muted">
          <input type="checkbox" checked={includePublic} onChange={(e) => update({ public: e.target.checked ? "1" : null, offset: null })} className="accent-[var(--c-accent)]" />
          Also search public projects
        </label>
      )}

      <div className="mt-6">
        {!badFilter && <ErrorBox error={error} />}
        {badFilter ? null : !q.trim() ? (
          <EmptyState icon={<SearchIcon />} title="Type to search">
            Search finds words in titles and text. Add filters to narrow it, for example{" "}
            <code className="text-xs">type:run is:lost</code> or <code className="text-xs">by:me since:7d</code>. Tip: press <kbd className="rounded border border-line px-1 text-xs">⌘K</kbd> or{" "}
            <kbd className="rounded border border-line px-1 text-xs">Ctrl K</kbd> anywhere to search fast.
          </EmptyState>
        ) : data && hits.length === 0 ? (
          <EmptyState icon={<SearchX />} title="Nothing found">
            No match for “{q}”{types.length > 0 && " with these types"}. Try other or fewer words or filters.
          </EmptyState>
        ) : (
          data && (
            <>
              <p className="mb-2 text-xs text-muted">
                {total} {total === 1 ? "result" : "results"}
              </p>
              <ul className={clsx("divide-y divide-line rounded-lg border border-line bg-surface", isFetching && "opacity-70")}>
                {hits.map((h) => (
                  <HitRow key={`${h.project_slug}:${h.type}:${h.id}`} hit={h} q={words} project={!slug && h.project_slug ? (projectNames.get(h.project_slug) ?? h.project_slug) : ""} />
                ))}
              </ul>
              {total > PAGE && (
                <div className="mt-4 flex items-center justify-between gap-2 text-sm text-muted">
                  <Button size="sm" icon={<ChevronLeft size={14} />} disabled={offset === 0} onClick={() => update({ offset: String(Math.max(0, offset - PAGE)) || null })}>
                    Previous
                  </Button>
                  <span>
                    {offset + 1}–{Math.min(offset + PAGE, total)} of {total}
                  </span>
                  <Button size="sm" disabled={offset + PAGE >= total} onClick={() => update({ offset: String(offset + PAGE) })}>
                    Next <ChevronRight size={14} />
                  </Button>
                </div>
              )}
            </>
          )
        )}
      </div>
    </div>
  );
}

function HitRow({ hit, q, project }: { hit: SearchHit; q: string; project: string }) {
  return (
    <li>
      <Link to={hit.url} className="block px-4 py-3 hover:bg-subtle">
        <div className="flex flex-wrap items-center gap-2">
          <Badge>{typeLabel(hit.type)}</Badge>
          {project && <span className="text-xs text-muted">{project}</span>}
        </div>
        <p className="mt-1 font-medium text-fg">
          <Highlight text={hit.title} q={q} />
        </p>
        {hit.snippet && !sameText(hit.snippet, hit.title) && (
          <p className="mt-0.5 line-clamp-2 text-sm text-muted">
            <Highlight text={hit.snippet} q={q} />
          </p>
        )}
      </Link>
    </li>
  );
}

/** A comment hit has its text as the title too: do not show it twice. */
function sameText(a: string, b: string): boolean {
  const norm = (x: string) => x.replace(/[…\s]+/g, " ").trim().toLowerCase();
  const na = norm(a);
  const nb = norm(b);
  return na === nb || na.startsWith(nb) || nb.startsWith(na);
}
