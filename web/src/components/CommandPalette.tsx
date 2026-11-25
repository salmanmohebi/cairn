/**
 * Cmd-K command palette (module G owns this file). Mounted once in App.tsx.
 * Opens on Cmd/Ctrl-K, on "/" (outside text fields) and on the "cairn:open-palette" window event
 * (see layout/palette.ts). Inside a project it searches that project and lists its pages (the
 * sidebar rows of the mode, from layout/nav.ts, and a few "All …" lists); elsewhere it searches
 * all your projects. In a project you can write to, "Create" offers the "+ New" items and a
 * question (layout/newItem.ts). Pages show their keyboard key ("G H") as a hint; "Keyboard
 * shortcuts" opens the cheat sheet (components/Shortcuts.tsx).
 * On an item page, "Connections of …" opens the item's connections full screen; typing
 * "connections <words>" offers the connections of any search hit.
 */
import clsx from "clsx";
import { Command } from "cmdk";
import { Bot, Clock, CornerDownLeft, FolderOpen, Home, Inbox, Keyboard, LogIn, Network, Plus, Search, Settings, type LucideIcon } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useLocation, useNavigate } from "react-router";
import { ApiError } from "@/api/client";
import { useCanWrite, useEntity, useMe, useProjects, useSearch, type SearchHit } from "@/api/core";
import { navPages } from "@/layout/nav";
import { NEW_ITEMS, openNewItem } from "@/layout/newItem";
import { OPEN_PALETTE_EVENT } from "@/layout/palette";
import { LazyConnectionsModal } from "./connections";
import { typeLabel } from "./EntityLink";
import { useFocusTrap } from "./focusTrap";
import { openShortcuts } from "./Shortcuts";
import { Spinner } from "./Spinner";

/** A palette entry: go to `to`, or call `run` (then `to` is unused). */
type Action = { id: string; label: string; icon: LucideIcon; to: string; run?: () => void; keywords?: string[]; hint?: string };

const itemClass =
  "flex cursor-pointer items-center gap-3 rounded-md px-3 py-2 text-sm text-fg select-none data-[selected=true]:bg-subtle data-[disabled=true]:opacity-50";
const groupClass =
  "px-2 pb-1 [&_[cmdk-group-heading]]:px-3 [&_[cmdk-group-heading]]:pt-3 [&_[cmdk-group-heading]]:pb-1 [&_[cmdk-group-heading]]:text-meta [&_[cmdk-group-heading]]:font-semibold [&_[cmdk-group-heading]]:uppercase [&_[cmdk-group-heading]]:tracking-wide [&_[cmdk-group-heading]]:text-muted";

/**
 * Search results are ordered by type first (B4), then by the search score: the things people
 * look for most come first.
 */
const TYPE_TIER: Record<string, number> = {
  finding: 0, idea: 0, decision: 0, doc: 0, dataset: 0, thread: 0,
  task: 1, run: 1, step: 1, issue: 1, meeting: 1, paper: 1, submission: 1, file: 1,
  comment: 2, pointer: 2, attachment: 2, chapter: 3, note: 3, post: 3, annotation: 3, board: 3, deck: 3,
};
export function rankHits(hits: SearchHit[]): SearchHit[] {
  return hits
    .map((h, i) => ({ h, i, tier: TYPE_TIER[h.type] ?? 1 }))
    .sort((a, b) => a.tier - b.tier || a.i - b.i)
    .map((x) => x.h);
}

// ---------------------------------------------------------------- recent pages (empty query)
type Recent = { to: string; label: string; type?: string; slug?: string };
const RECENT_KEY = "cairn-palette-recent";
function readRecent(): Recent[] {
  try {
    const v = JSON.parse(localStorage.getItem(RECENT_KEY) ?? "[]");
    return Array.isArray(v) ? v.filter((r) => r && typeof r.to === "string" && typeof r.label === "string").slice(0, 12) : [];
  } catch {
    return [];
  }
}
function remember(r: Recent) {
  try {
    const next = [r, ...readRecent().filter((x) => x.to !== r.to)].slice(0, 12);
    localStorage.setItem(RECENT_KEY, JSON.stringify(next));
  } catch {
    /* storage may be blocked */
  }
}

/** The item page the person is on ("/p/x/results/<id>" -> finding <id>), for "Connections of …". */
const ITEM_PAGES: Record<string, string> = {
  ideas: "idea", discussions: "thread", tasks: "task", meetings: "meeting", decisions: "decision", docs: "doc",
  datasets: "dataset", issues: "issue", results: "finding", runs: "run", steps: "step", literature: "paper", submissions: "submission",
};
export function itemOfPath(pathname: string): { slug: string; type: string; key: string } | null {
  const m = /^\/p\/([^/]+)\/([a-z]+)\/([^/?#]+)\/?$/.exec(pathname);
  if (!m || !ITEM_PAGES[m[2]]) return null;
  if (m[2] === "experiments" || m[3] === "compare" || m[3] === "suggestions" || m[3] === "radar") return null;
  return { slug: m[1], type: ITEM_PAGES[m[2]], key: decodeURIComponent(m[3]) };
}
/** "connections tabpfn" / "connections of tabpfn" -> "tabpfn" */
const CONN_QUERY = /^conn(?:ections)?(?:\s+of)?\s+(.+)$/i;

type ConnTarget = { slug: string; type: string; key: string; title: string };

function isTyping(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el) return false;
  return el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName) || !!el.closest?.(".cm-editor");
}

export function CommandPalette() {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((o) => !o);
      } else if (e.key === "/" && !e.metaKey && !e.ctrlKey && !isTyping(e.target)) {
        e.preventDefault();
        setOpen(true);
      }
    };
    const onOpen = () => setOpen(true);
    window.addEventListener("keydown", onKey);
    window.addEventListener(OPEN_PALETTE_EVENT, onOpen);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener(OPEN_PALETTE_EVENT, onOpen);
    };
  }, []);
  const [conn, setConn] = useState<ConnTarget | null>(null);
  return (
    <>
      {open && createPortal(<Palette onClose={() => setOpen(false)} onConnections={setConn} />, document.body)}
      {conn && (
        <LazyConnectionsModal open onClose={() => setConn(null)} projectSlug={conn.slug} type={conn.type} id={conn.key} title={`Connections of ${conn.title}`} />
      )}
    </>
  );
}

function Palette({ onClose, onConnections }: { onClose: () => void; onConnections: (t: ConnTarget) => void }) {
  const navigate = useNavigate();
  const location = useLocation();
  const slug = /^\/p\/([^/]+)/.exec(location.pathname)?.[1];
  const { data: me } = useMe();
  const loggedIn = !!me?.user;
  const canWrite = useCanWrite(slug);
  const { data: projects } = useProjects(loggedIn ? "all" : "public");
  const [query, setQuery] = useState("");
  const [debounced, setDebounced] = useState("");
  useEffect(() => {
    const t = setTimeout(() => setDebounced(query), 150);
    return () => clearTimeout(t);
  }, [query]);
  // "connections <words>": search, and open the connections of the hit
  const connWords = slug ? CONN_QUERY.exec(debounced.trim())?.[1] : undefined;
  const searchText = connWords ?? debounced;
  const searching = searchText.trim().length >= 2;
  const search = useSearch(slug, { q: searching ? searchText : "", limit: 8, includePublic: !loggedIn });
  // the item page we are on: "Connections of <its title>"
  const here = useMemo(() => itemOfPath(location.pathname), [location.pathname]);
  const { data: hereInfo } = useEntity(here?.slug ?? "", here?.type ?? "", here?.key ?? "");
  const openConn = (t: ConnTarget) => {
    onClose();
    onConnections(t);
  };
  // a filter the server cannot read (400, e.g. "type:foo"): say why in one muted line, no old hits
  const badFilter = searching && search.error instanceof ApiError && search.error.status === 400 ? search.error.detail : null;
  const hits = useMemo(() => (searching && !badFilter ? rankHits(search.data?.items ?? []) : []), [searching, badFilter, search.data]);
  const dialog = useRef<HTMLDivElement>(null);
  // Tab stays in the palette, Escape closes it from anywhere, focus goes back on close (A13)
  useFocusTrap(dialog, true, { onEscape: onClose });

  useEffect(() => {
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prev;
    };
  }, []);

  const go = (to: string, label?: string, type?: string) => {
    if (label) remember({ to, label, type, slug });
    onClose();
    navigate(to);
  };
  const act = (a: Action) => {
    if (a.run) {
      onClose();
      a.run();
    } else go(a.to, a.label);
  };
  // the last 3 places opened from the palette (in this project, or anywhere outside projects)
  const recent = useMemo(() => (query.trim() ? [] : readRecent().filter((r) => (slug ? r.slug === slug : !r.slug)).slice(0, 3)), [query, slug]);

  const createActions: Action[] =
    slug && canWrite
      ? NEW_ITEMS.map((it) => ({
          id: `c:new:${it.kind}`,
          label: `New ${it.label.toLowerCase()}`,
          icon: it.icon,
          to: "",
          run: () => openNewItem(it.kind),
          keywords: ["new", "create", "add", ...it.keywords],
        }))
      : [];

  const connActions: Action[] =
    here && slug === here.slug
      ? [
          {
            id: "c:connections",
            label: `Connections of ${hereInfo?.title ?? "this item"}`,
            icon: Network,
            to: "",
            run: () => onConnections({ ...here, title: hereInfo?.title ?? "this item" }),
            keywords: ["connections", "graph", "links", "trace", "depends", "lineage", "map"],
          },
        ]
      : [];

  const pageActions: Action[] = useMemo(() => {
    if (!slug) return [];
    return navPages().map((i) => ({
      id: i.id,
      label: i.label,
      icon: i.icon,
      to: `/p/${slug}${i.path ? `/${i.path}` : ""}`,
      keywords: i.keywords,
      hint: i.key ? `G ${i.key.toUpperCase()}` : undefined,
    }));
  }, [slug]);

  const globalActions: Action[] = [
    ...(loggedIn
      ? [
          { id: "g:home", label: "Your projects", icon: Home, to: "/" },
          { id: "g:new", label: "New project", icon: Plus, to: "/new", keywords: ["create"] },
          { id: "g:inbox", label: "Inbox", icon: Inbox, to: "/inbox", keywords: ["notifications"] },
        ]
      : [{ id: "g:login", label: "Log in", icon: LogIn, to: "/login" }]),
    { id: "g:search", label: "Search all projects", icon: Search, to: "/search" },
    { id: "g:keys", label: "Keyboard shortcuts", icon: Keyboard, to: "", run: openShortcuts, keywords: ["keys", "hotkeys", "help"], hint: "?" },
    ...(loggedIn
      ? [
          { id: "g:agents", label: "Agents and tokens (all projects)", icon: Bot, to: "/agents", keywords: ["my agents", "api tokens", "personal token", "revoke"] },
          { id: "g:settings", label: "Account settings", icon: Settings, to: "/settings", keywords: ["password", "name"] },
        ]
      : []),
  ];

  const searchPage = slug ? `/p/${slug}/search` : "/search";
  const projectActions: Action[] = (projects?.items ?? [])
    .filter((p) => p.slug !== slug)
    .slice(0, 50)
    .map((p) => ({ id: `p:${p.slug}`, label: p.name, icon: FolderOpen, to: `/p/${p.slug}`, keywords: [p.slug, "project", "switch"], hint: p.my_role ?? p.visibility }));
  const conns = connWords ? connActions : matching(connActions, query);
  const creates = matching(createActions, query);
  const pages = matching(pageActions, query);
  const projectsShown = matching(projectActions, query);
  const globals = matching(globalActions, query);
  const seeAll = searching ? `__search` : "";
  // same order as the groups below: matching pages, create actions, then search results
  const order = [...recent.map((r) => `recent:${r.to}`), ...conns.map((a) => a.id), ...pages.map((a) => a.id), ...creates.map((a) => a.id), ...hits.map(hitValue), ...(seeAll ? [seeAll] : []), ...[...projectsShown, ...globals].map((a) => a.id)];
  const [selected, setSelected] = useState("");
  const first = order[0] ?? "";
  // keep a valid item selected while results change (search results arrive later than typing)
  useEffect(() => {
    setSelected(first);
  }, [first, query]);
  const nothing = order.length === 0;

  return (
    <div ref={dialog} className="fixed inset-0 z-[60] flex items-start justify-center p-0 sm:p-4 sm:pt-[12vh]" role="dialog" aria-modal="true" aria-label="Search and jump">
      <div className="absolute inset-0 bg-black/40 backdrop-blur-[1px]" onClick={onClose} aria-hidden />
      <Command
        label="Command palette"
        loop
        shouldFilter={false}
        value={selected}
        onValueChange={setSelected}
        className="relative flex max-h-[100dvh] w-full flex-col overflow-hidden border border-line bg-surface shadow-xl sm:max-h-[70vh] sm:max-w-xl sm:rounded-xl"
        onKeyDown={(e) => {
          if (e.key === "Escape") {
            e.preventDefault();
            onClose();
          }
        }}
      >
        <div className="flex items-center gap-2 border-b border-line px-4">
          <Search size={16} className="shrink-0 text-muted" aria-hidden />
          <Command.Input
            autoFocus
            value={query}
            onValueChange={setQuery}
            placeholder={slug ? "Search this project or jump to a page…" : "Search your projects or jump to a page…"}
            style={{ outline: "none" }}
            className="h-12 w-full bg-transparent text-base text-fg placeholder:text-muted sm:text-sm"
          />
          {search.isFetching && searching && <Spinner size={14} />}
          <button type="button" onClick={onClose} className="rounded border border-line px-1.5 text-xs text-muted hover:text-fg" aria-label="Close (Esc)">
            Esc
          </button>
        </div>
        <Command.List className="min-h-0 flex-1 overflow-y-auto overscroll-contain pb-2">
          {badFilter && <div className="px-4 pt-3 text-sm text-muted">{badFilter}</div>}
          {nothing && !badFilter && <div className="px-4 py-8 text-center text-sm text-muted">{search.isFetching ? "Searching…" : "No matches."}</div>}

          {recent.length > 0 && (
            <Command.Group heading="Recent" className={groupClass}>
              {recent.map((r) => (
                <Command.Item key={r.to} value={`recent:${r.to}`} onSelect={() => go(r.to, r.label, r.type)} className={itemClass}>
                  <Clock size={15} className="shrink-0 text-muted" aria-hidden />
                  <span className="min-w-0 flex-1 truncate">{r.label}</span>
                  {r.type && <span className="shrink-0 text-xs text-muted">{typeLabel(r.type)}</span>}
                </Command.Item>
              ))}
            </Command.Group>
          )}
          <ActionGroup heading="This item" actions={conns} act={act} />
          <ActionGroup heading="Go to" actions={pages} act={act} />
          <ActionGroup heading="Create" actions={creates} act={act} />
          {hits.length > 0 && (
            <Command.Group heading={connWords ? "Connections of…" : slug ? "In this project" : "In your projects"} className={groupClass}>
              {hits.map((h) => (
                <HitItem
                  key={`${h.project_slug}:${h.type}:${h.id}`}
                  hit={h}
                  showProject={!slug}
                  onSelect={() => (connWords && slug ? openConn({ slug, type: h.type, key: h.id, title: h.title }) : go(h.url, h.title, h.type))}
                />
              ))}
            </Command.Group>
          )}
          {searching && (
            <Command.Group className={groupClass}>
              <Command.Item value={seeAll} onSelect={() => go(`${searchPage}?q=${encodeURIComponent(query.trim())}`)} className={itemClass}>
                <Search size={15} className="shrink-0 text-muted" />
                <span className="min-w-0 flex-1 truncate">
                  See all results for “<span className="font-medium">{query.trim()}</span>”
                </span>
                {search.data && <span className="text-xs text-muted">{search.data.total}</span>}
              </Command.Item>
            </Command.Group>
          )}

          <ActionGroup heading="Projects" actions={projectsShown} act={act} />
          <ActionGroup heading="Cairn" actions={globals} act={act} />
        </Command.List>
        <div className="hidden items-center gap-3 border-t border-line px-4 py-2 text-meta text-muted sm:flex">
          <span>↑↓ to move</span>
          <span className="inline-flex items-center gap-1">
            <CornerDownLeft size={11} /> to open
          </span>
          <span>Esc to close</span>
        </div>
      </Command>
    </div>
  );
}

/** Actions whose label or keywords contain every typed word. */
function matching(actions: Action[], query: string): Action[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return actions;
  return actions.filter((a) => {
    const text = [a.label, ...(a.keywords ?? [])].join(" ").toLowerCase();
    return words.every((w) => text.includes(w));
  });
}

const hitValue = (h: SearchHit) => `hit:${h.project_slug}:${h.type}:${h.id}`.toLowerCase();

function ActionGroup({ heading, actions, act }: { heading: string; actions: Action[]; act: (a: Action) => void }) {
  if (!actions.length) return null;
  return (
    <Command.Group heading={heading} className={groupClass}>
      {actions.map((a) => (
        <ActionItem key={a.id} action={a} onSelect={() => act(a)} />
      ))}
    </Command.Group>
  );
}

function ActionItem({ action, onSelect }: { action: Action; onSelect: () => void }) {
  const Icon = action.icon;
  return (
    <Command.Item value={action.id} onSelect={onSelect} className={itemClass}>
      <Icon size={15} className="shrink-0 text-muted" aria-hidden />
      <span className="min-w-0 flex-1 truncate">{action.label}</span>
      {action.hint && <span className="shrink-0 text-xs text-muted">{action.hint}</span>}
    </Command.Item>
  );
}

function HitItem({ hit, showProject, onSelect }: { hit: SearchHit; showProject: boolean; onSelect: () => void }) {
  return (
    <Command.Item value={hitValue(hit)} onSelect={onSelect} className={clsx(itemClass, "items-start")}>
      <span className="mt-0.5 w-16 shrink-0 truncate rounded bg-subtle px-1.5 py-0.5 text-center text-meta font-medium text-muted">{typeLabel(hit.type)}</span>
      <span className="min-w-0 flex-1">
        <span className="block truncate">{hit.title}</span>
        {hit.snippet && <span className="block truncate text-xs text-muted">{hit.snippet}</span>}
      </span>
      {showProject && hit.project_slug && <span className="shrink-0 text-xs text-muted">{hit.project_slug}</span>}
    </Command.Item>
  );
}
