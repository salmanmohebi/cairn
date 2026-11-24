/**
 * Connections of one item (docs/DESIGN.md "Connections"): a List | Graph switch over one answer
 * of GET /connections. It opens on the question that fits the item type (the server's default
 * mode); a small segmented control offers the other modes of that type. Clicking a node in the
 * graph re-centres on it; "Back" returns.
 *
 * Used by LinksPanel (inline, in "Details" of every item page) and ConnectionsModal (full screen:
 * the Expand button, the trust chip's "How do we know this?", the issue page's "What does this
 * break?", and the command palette's "Connections of …").
 */
import clsx from "clsx";
import { AlertTriangle, ArrowLeft, ChevronRight, Info, List, Waypoints } from "lucide-react";
import { lazy, Suspense, useEffect, useMemo, useState, type ReactNode } from "react";
import { MODE_LABEL, useConnections, type ConnEdge, type ConnMode, type ConnNode, type Connections as ConnData } from "@/api/connections";
import { useCanWrite, useLinks } from "@/api/core";
import { Spinner } from "../Spinner";
import { ConnectionsList, EmptyLine, type LinkIdOf } from "./ConnectionsList";
import { Legend } from "./Legend";
import { flatNodes } from "./prepare";

const ConnectionsGraph = lazy(() => import("./ConnectionsGraph"));

export type ConnView = "list" | "graph";
const VIEW_KEY = "cairn-connections-view";

const narrow = () => typeof window !== "undefined" && window.innerWidth < 640;

/** List | Graph, remembered per viewer in this browser. On narrow screens (under 640 px) it always
 * opens on List (a graph does not fit a phone); Graph there is a choice for this visit only.
 * `picked` is true once the person chose in this view. */
export function useConnView(): [ConnView, (v: ConnView) => void, boolean] {
  const [picked, setPicked] = useState(false);
  const [view, setView] = useState<ConnView>(() => {
    if (narrow()) return "list";
    try {
      const v = localStorage.getItem(VIEW_KEY);
      if (v === "list" || v === "graph") return v;
    } catch {
      /* storage may be blocked */
    }
    return "graph";
  });
  const set = (v: ConnView) => {
    setView(v);
    setPicked(true);
    if (narrow()) return;
    try {
      localStorage.setItem(VIEW_KEY, v);
    } catch {
      /* storage may be blocked */
    }
  };
  return [view, set, picked];
}

/** A health line warns (amber) when it names something weak; else it is a quiet fact. */
function healthWarns(mode: ConnMode, health: string): boolean {
  if (mode === "up") return true;
  return /needs? a new check|open issue|breaks|retracted|superseded|deprecated/i.test(health);
}

type Focus = { type: string; key: string; title?: string };

/** A small segmented control that wraps on narrow screens. */
function Choice<T extends string>({
  label,
  value,
  options,
  onChange,
  autoFocus,
}: {
  label: string;
  value: T;
  options: { value: T; label: ReactNode; text?: string }[];
  onChange: (v: T) => void;
  /** the dialog puts the focus on the active choice when it opens */
  autoFocus?: boolean;
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex max-w-full flex-wrap self-start rounded-control bg-subtle p-0.5">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={value === o.value}
          onClick={() => onChange(o.value)}
          title={o.text}
          data-autofocus={autoFocus && value === o.value ? true : undefined}
          className={clsx(
            "inline-flex h-7 items-center gap-1 rounded-[5px] px-2.5 text-sm transition-colors focus-visible:outline-2 focus-visible:outline-accent",
            value === o.value ? "bg-surface font-medium text-fg shadow-xs" : "text-muted hover:text-fg",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Connections({
  projectSlug,
  type,
  id,
  size = "inline",
  initialMode,
  heading,
  actions,
  onState,
}: {
  projectSlug: string;
  type: string;
  id: string;
  size?: "inline" | "full";
  initialMode?: ConnMode;
  /** the title on the left of the toolbar */
  heading?: ReactNode;
  /** buttons on the right of the toolbar (add link, expand, close) */
  actions?: ReactNode;
  /** the current focus and mode (for Expand) */
  onState?: (s: { type: string; key: string; mode: ConnMode | undefined }) => void;
}) {
  const canWrite = useCanWrite(projectSlug);
  const [chosen, setView, picked] = useConnView();
  const [stack, setStack] = useState<Focus[]>([{ type, key: id }]);
  const [mode, setMode] = useState<ConnMode | undefined>(initialMode);
  // a new page item: start again from it
  useEffect(() => {
    setStack([{ type, key: id }]);
    setMode(initialMode);
  }, [type, id, initialMode]);
  const cur = stack[stack.length - 1];
  const q = useConnections(projectSlug, cur.type, cur.key, mode);
  const { data: links } = useLinks(projectSlug, cur.type, cur.key);
  // keepPreviousData: the last picture stays while the next one loads (nothing jumps)
  const data = q.data;

  useEffect(() => onState?.({ type: cur.type, key: cur.key, mode }), [cur.type, cur.key, mode, onState]);

  // the link id of an edge: from the answer, or found among the focus's own links
  const linkIdOf: LinkIdOf = useMemo(() => {
    const urlOf = new Map<string, string>();
    if (data) for (const n of [data.focus, ...flatNodes(data), ...data.nodes]) urlOf.set(n.ref, n.url);
    const ids = new Map<string, string>();
    for (const l of [...(links?.outgoing ?? []), ...(links?.incoming ?? [])]) ids.set(`${l.src.url}|${l.rel}|${l.dst.url}`, l.id);
    // an edge into a cluster stands for several links (its id is "a>rel>b"): no stance menu there
    return (e: ConnEdge) => (e.id && !e.id.includes(">") ? e.id : null) ?? (e.id ? null : ids.get(`${urlOf.get(e.src)}|${e.rel}|${urlOf.get(e.dst)}`) ?? null);
  }, [data, links]);

  const recentre = (n: ConnNode) => {
    setStack((s) => [...s.filter((f) => f.key !== n.key || f.type !== n.type), { type: n.type, key: n.key, title: n.title }]);
    setMode(undefined);
  };
  const back = (i: number) => {
    setStack((s) => s.slice(0, i + 1));
    setMode(undefined);
  };
  const titles = stack.map((f, i) => (i === stack.length - 1 && data ? data.focus.title : f.title ?? "this item"));
  // full screen: the graph fills the dialog; inline: the graph sets its own height from the layout
  const graphH = size === "full" ? "h-full min-h-[20rem]" : "min-h-[11rem]";

  const modes = data?.modes ?? [];
  const activeMode = data?.mode ?? mode;
  const others = data ? data.nodes.filter((n) => n.ref !== data.focus.ref).reduce((sum, n) => sum + (n.cluster?.count ?? 1), 0) : 0;
  const empty = data && others === 0;
  // three boxes or fewer: a graph adds nothing over the list (Graph stays one click away)
  const view: ConnView = chosen === "graph" && !picked && size === "inline" && data && others <= 3 ? "list" : chosen;

  return (
    <div className={clsx("flex min-h-0 flex-col gap-2", size === "full" && "h-full")}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          {heading}
          {q.isFetching && data && <Spinner size={12} />}
        </div>
        <div className="flex shrink-0 items-center gap-1">
          <Choice<ConnView>
            label="Show as"
            value={view}
            onChange={setView}
            autoFocus={size === "full"}
            options={[
              { value: "list", label: (<><List size={13} aria-hidden /> List</>), text: "Show as a list" },
              { value: "graph", label: (<><Waypoints size={13} aria-hidden /> Graph</>), text: "Show as a graph" },
            ]}
          />
          {actions}
        </div>
      </div>

      {modes.length > 1 && activeMode && (
        <Choice<ConnMode> label="Question" value={activeMode} onChange={setMode} options={modes.map((m) => ({ value: m, label: MODE_LABEL[m] }))} />
      )}

      {stack.length > 1 && (
        <nav aria-label="Connections trail" className="flex flex-wrap items-center gap-1 text-meta text-muted">
          <button type="button" onClick={() => back(stack.length - 2)} className="inline-flex items-center gap-1 rounded-control px-1 text-fg hover:bg-subtle focus-visible:outline-2 focus-visible:outline-accent">
            <ArrowLeft size={12} aria-hidden /> Back
          </button>
          {stack.map((f, i) => (
            <span key={`${f.type}:${f.key}`} className="inline-flex min-w-0 items-center gap-1">
              {i > 0 && <ChevronRight size={11} aria-hidden />}
              {i < stack.length - 1 ? (
                <button type="button" onClick={() => back(i)} className="max-w-[12rem] truncate rounded-control px-0.5 hover:text-fg hover:underline">
                  {titles[i]}
                </button>
              ) : (
                <span className={clsx("font-medium text-fg", size === "full" ? "break-words" : "max-w-[14rem] truncate")} aria-current="location">
                  {titles[i]}
                </span>
              )}
            </span>
          ))}
        </nav>
      )}

      {size === "full" && data && stack.length === 1 && (
        // full screen: the whole title of the item (the box may cut it)
        <p className="text-sm font-medium text-fg">{data.focus.title}</p>
      )}

      {data?.health && (
        <p className="flex items-start gap-1.5 text-sm text-fg">
          {healthWarns(data.mode, data.health) ? (
            <AlertTriangle size={14} className="mt-0.5 shrink-0 text-warn" aria-hidden />
          ) : (
            <Info size={14} className="mt-0.5 shrink-0 text-muted" aria-hidden />
          )}
          <span>{data.health.charAt(0).toUpperCase() + data.health.slice(1)}</span>
        </p>
      )}

      <div className={clsx("min-h-0", size === "full" && "flex-1")} aria-busy={q.isFetching}>
        {q.error && !data ? (
          <Fallback slug={projectSlug} type={cur.type} id={cur.key} canWrite={canWrite} linkIdOf={linkIdOf} />
        ) : !data ? (
          <div className={clsx("flex items-center justify-center", view === "graph" ? graphH : "h-16")}>
            <Spinner size={16} />
          </div>
        ) : empty ? (
          <EmptyLine forAgainst={data.mode === "for_against"} />
        ) : view === "list" ? (
          <div className={clsx(size === "full" && "h-full overflow-y-auto")}>
            <ConnectionsList slug={projectSlug} data={data} canWrite={canWrite} linkIdOf={linkIdOf} isPageItem={stack.length === 1} />
          </div>
        ) : (
          <div className={clsx("overflow-hidden rounded-card border border-line bg-bg", graphH)}>
            <Suspense
              fallback={
                <div className="flex h-full items-center justify-center">
                  <Spinner size={16} />
                </div>
              }
            >
              <ConnectionsGraph slug={projectSlug} data={data} canWrite={canWrite} linkIdOf={linkIdOf} size={size} onRecentre={recentre} />
            </Suspense>
          </div>
        )}
      </div>

      {data && !empty && (
        <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1">
          {view === "graph" ? <Legend /> : <span />}
          {data.truncated > 0 && <p className="text-meta text-muted">{data.truncated} more not shown. Open one of the boxes to see further.</p>}
        </div>
      )}
    </div>
  );
}

/** The connections answer is not there (an older server, an error): show the plain links. */
function Fallback({ slug, type, id, canWrite, linkIdOf }: { slug: string; type: string; id: string; canWrite: boolean; linkIdOf: LinkIdOf }) {
  const ref = `${type}:${id}`;
  const focus: ConnNode = { ref, type, key: id, title: "", family: "other", status: null, ring: "none", suspect_reason: null, url: "", distance: 0, side: "center", cluster: null, owner: null, updated_at: null };
  const data: ConnData = { focus, mode: "nearby", default_mode: "nearby", modes: ["nearby"], nodes: [focus], edges: [], truncated: 0, health: null };
  return <ConnectionsList slug={slug} data={data} canWrite={canWrite} linkIdOf={linkIdOf} isPageItem />;
}
