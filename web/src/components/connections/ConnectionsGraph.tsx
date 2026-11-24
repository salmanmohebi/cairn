/**
 * The Graph view of Connections (loaded with React.lazy: item pages that stay on List do not pay
 * for React Flow). A fixed "compass" layout (layoutCompass in pages/data/graph/layout.ts), never
 * force-directed: upstream on the left, downstream on the right, "part of" on top, loose links
 * and "Mentioned in N" at the bottom.
 *
 * - Click a node: it becomes the focus (the panel re-centres; "Back" returns).
 *   Cmd/Ctrl-click (or a click on the focus) opens the item.
 * - Hover or focus a node: unrelated nodes fade (not hidden).
 * - Keyboard: Tab reaches the nodes, Enter re-centres, arrow keys move to the nearest node.
 * - A cluster ("12 runs") opens a scrollable list of its members.
 */
import "@xyflow/react/dist/style.css";
import {
  Controls,
  EdgeLabelRenderer,
  MarkerType,
  getBezierPath,
  Handle,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
  useViewportStore,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import clsx from "clsx";
import { X } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type KeyboardEvent, type MouseEvent } from "react";
import { useNavigate } from "react-router";
import type { ConnEdge, ConnNode, Connections } from "@/api/connections";
import { CONN_COL_W as COL_W, CONN_W as NODE_W, layoutCompass, NODE_H, type Point } from "@/pages/data/graph/layout";
import { prefersReducedMotion } from "../motion";
import { StatusBadge, statusWord } from "../StatusBadge";
import { typeLabel } from "../EntityLink";
import { agentName, edgeTitle, FAMILY_VAR, isUnconfirmedAgent, ringWord, STANCE_VAR, stanceText, typeIcon, wantsOpen } from "./family";
import type { LinkIdOf } from "./ConnectionsList";
import { foldMentions, MENTIONS_REF } from "./prepare";
import { StanceMenu } from "./StanceMenu";

export type GraphProps = {
  slug: string;
  data: Connections;
  canWrite: boolean;
  linkIdOf: LinkIdOf;
  size: "inline" | "full";
  onRecentre: (n: ConnNode) => void;
};

type Ctx = {
  slug: string;
  canWrite: boolean;
  linkIdOf: LinkIdOf;
  hovered: string | null;
  setHovered: (r: string | null) => void;
  activate: (n: ConnNode, e: { metaKey: boolean; ctrlKey: boolean }) => void;
  onKey: (n: ConnNode, e: KeyboardEvent) => void;
  related: Set<string> | null;
};
const GraphCtx = createContext<Ctx | null>(null);
const useCtx = () => useContext(GraphCtx)!;

type NodeData = { node: ConnNode; focus: boolean };
type ConnNodeT = Node<NodeData, "conn">;
type HeadingT = Node<{ label: string }, "heading">;
type EdgeData = { edge: ConnEdge; faded: boolean; secondary: boolean };
type ConnEdgeT = Edge<EdgeData, "conn">;

const HANDLES: { id: string; pos: Position }[] = [
  { id: "l", pos: Position.Left },
  { id: "r", pos: Position.Right },
  { id: "t", pos: Position.Top },
  { id: "b", pos: Position.Bottom },
];
const hiddenHandle = "h-1! w-1! min-h-0! min-w-0! border-0! bg-transparent! opacity-0";

/** One box: type icon + type word + one status chip, the title, and the status ring. */
function ConnNodeView({ data }: NodeProps<ConnNodeT>) {
  const { node, focus } = data;
  const { hovered, setHovered, activate, onKey, related } = useCtx();
  const Icon = typeIcon(node.type);
  const fam = FAMILY_VAR[node.family] ?? FAMILY_VAR.other;
  const faded = related !== null && !related.has(node.ref);
  const ring = ringWord(node);
  const cl = node.cluster;
  const summary = cl
    ? Object.entries(cl.by_status)
        .sort((a, b) => b[1] - a[1])
        .slice(0, 3)
        .map(([s, n]) => `${n} ${statusWord(s).toLowerCase()}`)
        .join(" · ")
    : "";
  const label = cl
    ? `${node.title}. ${summary}${cl.best ? `. Best ${cl.best}` : ""}. Press Enter to list them.`
    : `${typeLabel(node.type)}: ${node.title}${node.status ? `, ${statusWord(node.status)}` : ""}${ring ? `, ${ring}` : ""}${focus ? " (the focus)" : ""}`;
  return (
    <>
      {HANDLES.map((h) => (
        <Handle key={`t${h.id}`} id={`t${h.id}`} type="target" position={h.pos} isConnectable={false} className={hiddenHandle} />
      ))}
      <button
        type="button"
        data-conn-ref={node.ref}
        aria-label={label}
        title={cl ? `${node.title}: ${summary}` : `${node.title}${ring ? ` — ${ring}` : ""}`}
        onMouseEnter={() => setHovered(node.ref)}
        onMouseLeave={() => hovered === node.ref && setHovered(null)}
        onFocus={() => setHovered(node.ref)}
        onBlur={() => hovered === node.ref && setHovered(null)}
        onClick={(e: MouseEvent) => activate(node, e)}
        onKeyDown={(e) => onKey(node, e)}
        className={clsx(
          "nodrag nopan relative flex h-16 w-46 cursor-pointer flex-col justify-center gap-0.5 overflow-visible rounded-lg bg-surface py-1.5 pr-2.5 pl-3 text-left shadow-xs outline-none transition-opacity duration-150 motion-reduce:transition-none",
          "focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2 focus-visible:ring-offset-bg",
          node.ring === "dead" && "bg-subtle",
          focus && "ring-2 ring-accent/70 ring-offset-2 ring-offset-bg",
          faded && "opacity-30",
          cl && "bg-subtle",
        )}
        style={{
          // the ring: solid = checked, thin = not checked, amber = suspect; a family stripe on the left
          border:
            node.ring === "checked"
              ? `2px solid ${fam}`
              : node.ring === "suspect"
                ? "2px solid var(--g-suspect)"
                : node.ring === "draft"
                  ? `1px solid ${fam}`
                  : "1px solid var(--c-line-strong)",
        }}
      >
        {/* the family colour: a stripe on the left (the type word says it too) */}
        <span className="absolute inset-y-1 left-0.5 w-[3px] rounded-full" style={{ background: fam }} aria-hidden />
        <span className="flex min-w-0 items-center gap-1.5">
          <Icon size={13} className="shrink-0" style={{ color: fam }} aria-hidden />
          <span className="truncate text-meta font-semibold tracking-wide text-muted uppercase">{cl ? node.title : typeLabel(node.type)}</span>
          <span className="flex-1" />
          {!cl && node.status && <StatusBadge status={node.status} className="min-w-0 truncate" />}
        </span>
        <span className={clsx("line-clamp-1 text-sm font-medium", node.ring === "dead" ? "text-muted line-through" : "text-fg")}>
          {cl ? summary || "Show all" : node.title}
          {cl?.best && <span className="font-normal text-muted"> · best {cl.best}</span>}
        </span>
        {node.ring === "suspect" && (
          <span
            className="absolute -top-2 -right-2 flex h-5 w-5 items-center justify-center rounded-full text-meta font-bold text-bg"
            style={{ background: "var(--g-suspect)" }}
            aria-hidden
          >
            !
          </span>
        )}
      </button>
      {HANDLES.map((h) => (
        <Handle key={`s${h.id}`} id={`s${h.id}`} type="source" position={h.pos} isConnectable={false} className={hiddenHandle} />
      ))}
    </>
  );
}

function HeadingView({ data }: NodeProps<HeadingT>) {
  return <div className="w-46 text-meta font-semibold tracking-wide text-muted uppercase">{data.label}</div>;
}

/** One edge: lineage = solid arrow, evidence = stance colour + "+ supports", problem = red dotted,
 * loose = thin grey; an agent's link that no person confirmed is dashed. */
function ConnEdgeView({ id, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, data, markerEnd }: EdgeProps<ConnEdgeT>) {
  const { slug, canWrite, linkIdOf } = useCtx();
  const [path, lx, ly] = getBezierPath({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition });
  if (!data) return null;
  const { edge, faded, secondary } = data;
  const st = edge.style;
  const color = st === "evidence" && edge.stance ? STANCE_VAR[edge.stance] : st === "problem" ? "var(--g-problem)" : st === "loose" ? "var(--g-loose)" : "var(--g-lineage)";
  const dash = isUnconfirmedAgent(edge) ? "6 4" : st === "problem" ? "2 4" : undefined;
  const width = st === "loose" ? 1 : 1.6;
  const title = edgeTitle(edge);
  const { related } = useCtx();
  const lit = related !== null && !faded; // a hovered path shows all its labels
  const showLabel = (!secondary || lit) && (st !== "loose" || edge.rel === "part_of" || lit);
  const text = st === "evidence" && edge.stance ? stanceText(edge.stance) : edge.label;
  const linkId = st === "evidence" ? linkIdOf(edge) : null;
  return (
    <>
      <path
        id={id}
        d={path}
        fill="none"
        className="react-flow__edge-path"
        data-conn-stance={st === "evidence" ? (edge.stance ?? "none") : undefined}
        data-conn-dashed={dash === "6 4" ? "agent" : undefined}
        style={{ stroke: color, strokeWidth: width, strokeDasharray: dash, opacity: faded ? 0.12 : secondary && !lit ? 0.4 : 1, transition: "opacity 150ms" }}
        markerEnd={markerEnd}
      />
      {/* a wide invisible line, so hovering the edge shows who made it */}
      <path d={path} fill="none" stroke="transparent" strokeWidth={14}>
        <title>{title}</title>
      </path>
      {showLabel && (
        <EdgeLabelRenderer>
          <div
            className={clsx("nodrag nopan absolute rounded border border-line bg-surface px-1 text-meta whitespace-nowrap transition-opacity", faded ? "opacity-20" : "opacity-100", st === "evidence" ? "" : "text-muted")}
            style={{ transform: `translate(-50%, -50%) translate(${lx}px, ${ly}px)`, pointerEvents: "all", borderStyle: dash ? "dashed" : "solid" }}
            title={title}
          >
            {st === "evidence" && edge.stance ? (
              <StanceMenu slug={slug} linkId={linkId} canWrite={canWrite} title={title} info={{ stance: edge.stance, stance_explicit: edge.stance_explicit, unconfirmed: isUnconfirmedAgent(edge) }} />
            ) : (
              <span>{text}</span>
            )}
            {isUnconfirmedAgent(edge) && <span className="sr-only">, made by {agentName(edge)}, not confirmed</span>}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

/** True while <html> has the "dark" class (the app theme). */
function useIsDark(): boolean {
  const get = () => typeof document !== "undefined" && document.documentElement.classList.contains("dark");
  const [dark, setDark] = useState(get);
  useEffect(() => {
    const obs = new MutationObserver(() => setDark(get()));
    obs.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
    return () => obs.disconnect();
  }, []);
  return dark;
}

/** Zoom levels where the box text stays readable (inline panel, full screen); padding around. */
const READABLE = 0.72;
const READABLE_FULL = 0.68;
const PAD = 24;

/** Boxes take clicks and hover themselves (React Flow turns pointer events off for nodes that
 * are neither selectable nor draggable). */
const LIVE = { pointerEvents: "all" as const };

const nodeTypes = { conn: ConnNodeView, heading: HeadingView };
const edgeTypes = { conn: ConnEdgeView };

/** Which side of a box an edge leaves from, by where the other box is. */
function sides(a: Point, b: Point): [string, string] {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  if (Math.abs(dx) >= Math.abs(dy) * 1.2) return dx > 0 ? ["sr", "tl"] : ["sl", "tr"];
  return dy > 0 ? ["sb", "tt"] : ["st", "tb"];
}

/** The direction an arrow points: from where it came to what came of it (upstream -> downstream). */
function flow(e: ConnEdge, typeOf: (ref: string) => string): [string, string] {
  if (e.style === "lineage") return [e.dst, e.src]; // derived_from / produced_by: dst came first
  if (e.style === "evidence") {
    const t = typeOf(e.dst);
    return t === "idea" || t === "thread" ? [e.src, e.dst] : [e.dst, e.src]; // a result tests an idea; a run backs a result
  }
  return [e.src, e.dst];
}

function GraphInner({ slug, data, canWrite, linkIdOf, size, onRecentre }: GraphProps) {
  const navigate = useNavigate();
  const rf = useReactFlow();
  const width = useViewportStore((s) => s.width);
  const height = useViewportStore((s) => s.height);
  const [hovered, setHovered] = useState<string | null>(null);
  const [openCluster, setOpenCluster] = useState<ConnNode | null>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const dark = useIsDark();
  const focusRef = data.focus.ref;

  const folded = useMemo(() => foldMentions(data), [data]);
  const byRef = useMemo(() => new Map(folded.nodes.map((n) => [n.ref, n])), [folded]);
  const compass = useMemo(
    () => layoutCompass(folded.nodes.filter((n) => n.ref !== focusRef), folded.edges, focusRef, data.mode),
    [folded, focusRef, data.mode],
  );

  // hover: the hovered node, its neighbours, and its path back to the focus stay; the rest fades
  const related = useMemo(() => {
    if (!hovered || hovered === focusRef) return null;
    const keep = new Set([hovered, focusRef]);
    for (const e of folded.edges) {
      if (e.src === hovered) keep.add(e.dst);
      if (e.dst === hovered) keep.add(e.src);
    }
    let cur = hovered;
    for (let i = 0; i < 8; i++) {
      const d = byRef.get(cur)?.distance ?? 0;
      if (d <= 1) break;
      const prev = folded.edges.map((e) => (e.src === cur ? e.dst : e.dst === cur ? e.src : null)).find((r) => r && (byRef.get(r)?.distance ?? 0) === d - 1);
      if (!prev) break;
      keep.add(prev);
      cur = prev;
    }
    return keep;
  }, [hovered, folded.edges, byRef, focusRef]);

  const nodes = useMemo<(ConnNodeT | HeadingT)[]>(() => {
    const list: (ConnNodeT | HeadingT)[] = [
      { id: focusRef, type: "conn", position: { x: 0, y: 0 }, data: { node: data.focus, focus: true }, draggable: false, selectable: false, width: NODE_W, height: NODE_H, style: LIVE },
    ];
    for (const n of folded.nodes) {
      if (n.ref === focusRef) continue;
      const p = compass.positions.get(n.ref);
      if (!p) continue;
      list.push({ id: n.ref, type: "conn", position: p, data: { node: n, focus: false }, draggable: false, selectable: false, width: NODE_W, height: NODE_H, style: LIVE });
    }
    for (const h of compass.headings) list.push({ id: h.id, type: "heading", position: { x: h.x, y: h.y }, data: { label: h.label }, draggable: false, selectable: false });
    return list;
  }, [folded, compass, data.focus, focusRef]);

  const edges = useMemo<ConnEdgeT[]>(() => {
    const typeOf = (r: string) => byRef.get(r)?.type ?? (r === focusRef ? data.focus.type : "");
    return folded.edges
      .filter((e) => (compass.positions.has(e.src) || e.src === focusRef) && (compass.positions.has(e.dst) || e.dst === focusRef))
      .map((e, i) => {
        const [from, to] = flow(e, typeOf);
        const [sh, th] = sides(compass.positions.get(from)!, compass.positions.get(to)!);
        const color = e.style === "evidence" && e.stance ? STANCE_VAR[e.stance] : e.style === "problem" ? "var(--g-problem)" : "var(--g-lineage)";
        const faded = related !== null && !(related.has(e.src) && related.has(e.dst));
        // a link between two boxes that are not one step apart (or both in one column) is drawn
        // quietly and without a label: the picture stays readable with 40 boxes
        const da = e.src === focusRef ? 0 : (byRef.get(e.src)?.distance ?? 0);
        const db = e.dst === focusRef ? 0 : (byRef.get(e.dst)?.distance ?? 0);
        const secondary = Math.abs(da - db) !== 1 && e.src !== focusRef && e.dst !== focusRef;
        return {
          id: `${e.src}>${e.rel}>${e.dst}#${i}`,
          type: "conn" as const,
          source: from,
          target: to,
          sourceHandle: sh,
          targetHandle: th,
          data: { edge: e, faded, secondary },
          selectable: false,
          focusable: false,
          markerEnd: e.style === "loose" ? undefined : { type: MarkerType.ArrowClosed, width: 14, height: 14, color },
        };
      });
  }, [folded.edges, compass, byRef, focusRef, data.focus.type, related]);

  // the content box of the layout (the column headings need a little room on top)
  const bounds = useMemo(() => {
    const pts = [...compass.positions.values()];
    return {
      minX: Math.min(...pts.map((p) => p.x)),
      maxX: Math.max(...pts.map((p) => p.x)) + NODE_W,
      minY: Math.min(...pts.map((p) => p.y)) - (compass.headings.length ? 32 : 0),
      maxY: Math.max(...pts.map((p) => p.y)) + NODE_H,
    };
  }, [compass]);
  // inline: the box is as tall as the picture needs at a readable zoom (between 11 and 26 rem)
  const inlineH = Math.round(Math.min(416, Math.max(176, (bounds.maxY - bounds.minY) * READABLE + 2 * PAD + 24)));

  // the opening view: everything when it fits at a readable zoom; else a readable zoom with the
  // focus near the edge it looks away from (up: right edge, down: left edge)
  const layoutKey = useMemo(() => [...compass.positions].map(([r, p]) => `${r}@${p.x},${p.y}`).join(";"), [compass]);
  const lastKey = useRef<string>("");
  useEffect(() => {
    if (!rf.viewportInitialized || !width || !height || lastKey.current === `${layoutKey}|${width}|${height}`) return;
    const first = lastKey.current === "";
    lastKey.current = `${layoutKey}|${width}|${height}`;
    const { minX, maxX, minY, maxY } = bounds;
    const fit = Math.min((width - 2 * PAD) / (maxX - minX), (height - 2 * PAD) / (maxY - minY), 1) + 0.001;
    const zoom = Math.max(fit, size === "full" ? READABLE_FULL : READABLE);
    let x: number;
    if ((maxX - minX) * zoom <= width - 2 * PAD) x = width / 2 - ((minX + maxX) / 2) * zoom;
    else if (data.mode === "up") x = width - PAD - NODE_W * zoom - 24; // the focus at the right, upstream to the left
    else if (data.mode === "down") x = PAD + 24; // the focus at the left
    else x = width / 2 - (NODE_W / 2) * zoom;
    const y = (maxY - minY) * zoom <= height - 2 * PAD + 2 ? height / 2 - ((minY + maxY) / 2) * zoom : height / 2 - (NODE_H / 2) * zoom;
    void rf.setViewport({ x, y, zoom }, { duration: first || prefersReducedMotion() ? 0 : 250 });
  }, [rf, rf.viewportInitialized, width, height, layoutKey, bounds, size, data.mode]);

  // close an open cluster list when the focus changes
  useEffect(() => setOpenCluster(null), [focusRef]);

  const activate = useCallback(
    (n: ConnNode, e: { metaKey: boolean; ctrlKey: boolean }) => {
      if (n.cluster) {
        setOpenCluster((c) => (c?.ref === n.ref ? null : n));
        return;
      }
      if ((wantsOpen(e) || n.ref === focusRef) && n.url) navigate(n.url);
      else if (n.ref !== focusRef) onRecentre(n);
    },
    [focusRef, navigate, onRecentre],
  );

  // arrow keys: the nearest box in that direction (connected boxes first)
  const onKey = useCallback(
    (n: ConnNode, e: KeyboardEvent) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        activate(n, e);
        return;
      }
      const dir = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
      if (!dir) return;
      e.preventDefault();
      const here = n.ref === focusRef ? { x: 0, y: 0 } : compass.positions.get(n.ref);
      if (!here) return;
      const linked = new Set(folded.edges.flatMap((x) => (x.src === n.ref ? [x.dst] : x.dst === n.ref ? [x.src] : [])));
      let best: { ref: string; score: number } | null = null;
      for (const [ref, p] of [[focusRef, { x: 0, y: 0 }] as [string, Point], ...compass.positions]) {
        if (ref === n.ref) continue;
        const dx = p.x - here.x;
        const dy = p.y - here.y;
        const along = dx * dir[0] + dy * dir[1];
        if (along <= 1) continue;
        const across = Math.abs(dx * dir[1]) + Math.abs(dy * dir[0]);
        const score = along + across * 2 - (linked.has(ref) ? COL_W / 2 : 0);
        if (!best || score < best.score) best = { ref, score };
      }
      if (!best) return;
      const el = wrap.current?.querySelector<HTMLElement>(`[data-conn-ref="${CSS.escape(best.ref)}"]`);
      el?.focus();
      const p = best.ref === focusRef ? { x: 0, y: 0 } : compass.positions.get(best.ref)!;
      const vp = rf.getViewport();
      const sx = p.x * vp.zoom + vp.x;
      const sy = p.y * vp.zoom + vp.y;
      if (sx < 0 || sy < 0 || sx + NODE_W * vp.zoom > width || sy + NODE_H * vp.zoom > height)
        void rf.setCenter(p.x + NODE_W / 2, p.y + NODE_H / 2, { zoom: vp.zoom, duration: prefersReducedMotion() ? 0 : 200 });
    },
    [activate, compass, folded.edges, focusRef, rf, width, height],
  );

  const ctx: Ctx = { slug, canWrite, linkIdOf, hovered, setHovered, activate, onKey, related };
  return (
    <GraphCtx.Provider value={ctx}>
      <div ref={wrap} className="relative h-full w-full" style={size === "inline" ? { height: inlineH } : undefined}>
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          minZoom={0.3}
          maxZoom={1.5}
          nodesDraggable={false}
          nodesConnectable={false}
          elementsSelectable={false}
          nodesFocusable={false}
          edgesFocusable={false}
          disableKeyboardA11y
          zoomOnScroll={size === "full"}
          preventScrolling={size === "full"}
          zoomOnDoubleClick={false}
          proOptions={{ hideAttribution: true }}
          onPaneClick={() => setOpenCluster(null)}
          forceColorMode={dark ? "dark" : "light"}
        >
          {size === "full" && <Controls showInteractive={false} position="bottom-right" />}
        </ReactFlow>
        {openCluster?.cluster && (
          <ClusterList node={openCluster} onClose={() => setOpenCluster(null)} onPick={(m, e) => (wantsOpen(e) && m.url ? navigate(m.url) : onRecentre(m))} />
        )}
      </div>
    </GraphCtx.Provider>
  );
}

/** The members of a cluster, as a scrollable list over the graph. */
function ClusterList({ node, onClose, onPick }: { node: ConnNode; onClose: () => void; onPick: (m: ConnNode, e: { metaKey: boolean; ctrlKey: boolean }) => void }) {
  const cl = node.cluster!;
  const first = useRef<HTMLButtonElement>(null);
  useEffect(() => first.current?.focus(), []);
  const isMentions = node.ref === MENTIONS_REF;
  return (
    <div
      role="dialog"
      aria-label={node.title}
      className="absolute top-2 right-2 z-10 flex max-h-[calc(100%-1rem)] w-72 max-w-[calc(100%-1rem)] flex-col rounded-card border border-line bg-surface shadow-lg"
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.stopPropagation();
          onClose();
        }
      }}
    >
      <div className="flex items-center justify-between gap-2 border-b border-line px-3 py-2">
        <p className="text-sm font-medium text-fg">{node.title}</p>
        <button type="button" onClick={onClose} className="rounded p-0.5 text-muted hover:bg-subtle hover:text-fg" aria-label="Close the list">
          <X size={14} />
        </button>
      </div>
      <ul className="min-h-0 overflow-y-auto p-1">
        {cl.members.map((m, i) => {
          const Icon = typeIcon(m.type);
          return (
            <li key={m.ref}>
              <button
                ref={i === 0 ? first : undefined}
                type="button"
                onClick={(e) => onPick(m, e)}
                className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm hover:bg-subtle focus-visible:outline-2 focus-visible:outline-accent"
                title={isMentions ? "Show its connections (Cmd/Ctrl-click opens it)" : `${typeLabel(m.type)}: show its connections (Cmd/Ctrl-click opens it)`}
              >
                <Icon size={13} className="shrink-0" style={{ color: FAMILY_VAR[m.family] ?? FAMILY_VAR.other }} aria-hidden />
                <span className={clsx("min-w-0 flex-1 truncate", m.ring === "dead" ? "text-muted line-through" : "text-fg")}>{m.title}</span>
                {m.ring === "suspect" && <span className="shrink-0 text-meta text-warn">! suspect</span>}
                {m.status && <StatusBadge status={m.status} />}
              </button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export default function ConnectionsGraph(props: GraphProps) {
  return (
    <ReactFlowProvider>
      <GraphInner {...props} />
    </ReactFlowProvider>
  );
}
