import type { Graph, GraphEdge, GraphNode, Rel } from "@/api/core";

/** Size of one node box on the canvas (EntityBox is w-52 = 208px; height is about 64px). */
export const NODE_W = 208;
export const NODE_H = 64;
/** Distance between two columns (box + room for an edge label) and between two rows. */
export const COL_W = 288;
export const ROW_H = 84;
/** A column taller than this wraps into a second column, so the graph does not get very tall. */
const MAX_ROWS = 7;
/** Space between separate parts of the graph. */
const PART_GAP = 96;
/** Width-to-height ratio we aim for when packing the parts (about a wide screen). */
const ASPECT = 1.8;
/** Grid cell for boxes that have no links. */
const LONE_W = NODE_W + 24;
const LONE_H = NODE_H + 20;

/**
 * Direction of "flow" for each rel, so the picture reads left to right:
 * - derived_from / produced_by / evidence: dst comes first (dataset -> run, step -> dataset, run -> result)
 * - affects / fixes / mentions / relates: src comes first (issue -> dataset, step -> issue, doc -> run)
 */
const REVERSED: Rel[] = ["derived_from", "produced_by", "evidence"];
/**
 * Loose links do not decide columns. Only "real" lineage does: otherwise a doc that mentions
 * the last run and the first dataset would stretch (or loop) the whole picture.
 */
const LOOSE: Rel[] = ["mentions", "relates"];

export type FlowEdge = { id: string; from: string; to: string; rel: Rel };
export type Point = { x: number; y: number };
export type GraphLayout = {
  positions: Map<string, Point>;
  edges: FlowEdge[];
  /** Node ids of the biggest connected part: the view opens on it when the whole graph is too big to read. */
  primary: string[];
};

export function flowEdges(edges: GraphEdge[], ids: Set<string>): FlowEdge[] {
  return edges
    .filter((e) => ids.has(e.source) && ids.has(e.target) && e.source !== e.target)
    .map((e) => (REVERSED.includes(e.rel) ? { id: e.id, from: e.target, to: e.source, rel: e.rel } : { id: e.id, from: e.source, to: e.target, rel: e.rel }));
}

const byTypeTitle = (a: GraphNode, b: GraphNode) => a.type.localeCompare(b.type) || a.title.localeCompare(b.title) || a.id.localeCompare(b.id);

type Block = { ids: string[]; pos: Map<string, Point>; w: number; h: number };

/**
 * Layered layout without extra libraries.
 * 1. Split the graph into connected parts.
 * 2. In each part, give each node a column: the longest lineage path to it (cycles are broken first,
 *    loose links only place nodes that have no lineage link). Empty columns are removed.
 * 3. Order each column to reduce crossings (barycenter sweeps); wrap tall columns.
 * 4. Pack the parts in rows of about screen shape; boxes without links go in a grid at the end.
 */
export function layoutGraph(graph: Graph): GraphLayout {
  const ids = new Set(graph.nodes.map((n) => n.id));
  const edges = flowEdges(graph.edges, ids);
  const byId = new Map(graph.nodes.map((n) => [n.id, n]));

  // connected parts (undirected, all links)
  const adj = new Map<string, string[]>();
  for (const e of edges) {
    adj.set(e.from, [...(adj.get(e.from) ?? []), e.to]);
    adj.set(e.to, [...(adj.get(e.to) ?? []), e.from]);
  }
  const seen = new Set<string>();
  const parts: string[][] = [];
  for (const n of [...graph.nodes].sort(byTypeTitle)) {
    if (seen.has(n.id)) continue;
    const stack = [n.id];
    const members: string[] = [];
    seen.add(n.id);
    while (stack.length) {
      const cur = stack.pop()!;
      members.push(cur);
      for (const nb of adj.get(cur) ?? []) {
        if (!seen.has(nb)) {
          seen.add(nb);
          stack.push(nb);
        }
      }
    }
    parts.push(members);
  }
  parts.sort((a, b) => b.length - a.length);

  const blocks: Block[] = [];
  const loners: string[] = [];
  for (const members of parts) {
    if (members.length === 1) loners.push(members[0]);
    else {
      const set = new Set(members);
      blocks.push(layoutPart(members.map((id) => byId.get(id)!), edges.filter((e) => set.has(e.from) && set.has(e.to))));
    }
  }

  // pack the parts in shelves (rows), aiming for a screen-like shape
  const area = blocks.reduce((s, b) => s + (b.w + PART_GAP) * (b.h + PART_GAP), 0) + loners.length * LONE_W * LONE_H;
  const widest = Math.max(0, ...blocks.map((b) => b.w));
  const targetW = Math.max(widest, Math.sqrt(area * ASPECT), Math.min(loners.length, 3) * LONE_W);
  if (loners.length) {
    const perRow = Math.max(1, Math.min(loners.length, Math.floor((targetW + LONE_W - NODE_W) / LONE_W)));
    const sorted = loners.map((id) => byId.get(id)!).sort(byTypeTitle);
    const pos = new Map<string, Point>();
    sorted.forEach((n, i) => pos.set(n.id, { x: (i % perRow) * LONE_W, y: Math.floor(i / perRow) * LONE_H }));
    const rows = Math.ceil(sorted.length / perRow);
    blocks.push({ ids: sorted.map((n) => n.id), pos, w: (perRow - 1) * LONE_W + NODE_W, h: (rows - 1) * LONE_H + NODE_H });
  }

  const positions = new Map<string, Point>();
  let x = 0;
  let y = 0;
  let shelfH = 0;
  for (const b of blocks) {
    if (x > 0 && x + b.w > targetW) {
      x = 0;
      y += shelfH + PART_GAP;
      shelfH = 0;
    }
    for (const [id, p] of b.pos) positions.set(id, { x: x + p.x, y: y + p.y });
    x += b.w + PART_GAP;
    shelfH = Math.max(shelfH, b.h);
  }
  return { positions, edges, primary: blocks[0]?.ids ?? [] };
}

/** Lay out one connected part (at least two nodes). Positions start at (0, 0). */
function layoutPart(nodes: GraphNode[], edges: FlowEdge[]): Block {
  nodes.sort(byTypeTitle);
  const order = new Map(nodes.map((n, i) => [n.id, i]));
  let strong = edges.filter((e) => !LOOSE.includes(e.rel));
  if (strong.length === 0) strong = edges;

  // 1. break cycles: depth-first search, drop links that point back up the stack
  const out = new Map<string, FlowEdge[]>();
  for (const e of strong) out.set(e.from, [...(out.get(e.from) ?? []), e]);
  for (const list of out.values()) list.sort((a, b) => order.get(a.to)! - order.get(b.to)!);
  const indeg = new Map<string, number>();
  for (const e of strong) indeg.set(e.to, (indeg.get(e.to) ?? 0) + 1);
  const state = new Map<string, 1 | 2>(); // 1 = on the stack, 2 = done
  const dag: FlowEdge[] = [];
  const visit = (start: string) => {
    const stack: { id: string; i: number }[] = [{ id: start, i: 0 }];
    state.set(start, 1);
    while (stack.length) {
      const top = stack[stack.length - 1];
      const list = out.get(top.id) ?? [];
      if (top.i >= list.length) {
        state.set(top.id, 2);
        stack.pop();
        continue;
      }
      const e = list[top.i++];
      const s = state.get(e.to);
      if (s === 1) continue; // back link: it would make a cycle
      dag.push(e);
      if (!s) {
        state.set(e.to, 1);
        stack.push({ id: e.to, i: 0 });
      }
    }
  };
  const inStrong = new Set(strong.flatMap((e) => [e.from, e.to]));
  for (const n of nodes) if (inStrong.has(n.id) && !indeg.get(n.id) && !state.has(n.id)) visit(n.id);
  for (const n of nodes) if (inStrong.has(n.id) && !state.has(n.id)) visit(n.id);

  // 2. longest path from the start nodes (topological order on the cycle-free links)
  const rank = new Map<string, number>();
  const dagIn = new Map<string, number>();
  const dagOut = new Map<string, string[]>();
  for (const e of dag) {
    dagIn.set(e.to, (dagIn.get(e.to) ?? 0) + 1);
    dagOut.set(e.from, [...(dagOut.get(e.from) ?? []), e.to]);
  }
  const queue = nodes.filter((n) => inStrong.has(n.id) && !dagIn.get(n.id)).map((n) => n.id);
  for (const id of queue) rank.set(id, 0);
  while (queue.length) {
    const cur = queue.shift()!;
    for (const nx of dagOut.get(cur) ?? []) {
      rank.set(nx, Math.max(rank.get(nx) ?? 0, rank.get(cur)! + 1));
      const left = dagIn.get(nx)! - 1;
      dagIn.set(nx, left);
      if (left === 0) queue.push(nx);
    }
  }

  // nodes with only loose links: one column before what they point to, or after what points to them
  for (let pass = 0; pass < nodes.length && rank.size < nodes.length; pass++) {
    const found = new Map<string, number>();
    for (const n of nodes) {
      if (rank.has(n.id)) continue;
      const before: number[] = [];
      const after: number[] = [];
      for (const e of edges) {
        if (e.from === n.id && rank.has(e.to)) before.push(rank.get(e.to)! - 1);
        if (e.to === n.id && rank.has(e.from)) after.push(rank.get(e.from)! + 1);
      }
      const cands = before.length ? before : after;
      if (cands.length) found.set(n.id, median(cands));
    }
    if (found.size === 0) break;
    for (const [id, r] of found) rank.set(id, r);
  }
  for (const n of nodes) if (!rank.has(n.id)) rank.set(n.id, 0);

  // drop empty columns
  const used = [...new Set(rank.values())].sort((a, b) => a - b);
  const colOf = new Map(used.map((r, i) => [r, i]));
  const cols: string[][] = used.map(() => []);
  for (const n of nodes) cols[colOf.get(rank.get(n.id)!)!].push(n.id);

  // 3. order inside columns: barycenter sweeps to reduce crossings
  const nbrs = new Map<string, string[]>();
  for (const e of edges) {
    nbrs.set(e.from, [...(nbrs.get(e.from) ?? []), e.to]);
    nbrs.set(e.to, [...(nbrs.get(e.to) ?? []), e.from]);
  }
  const colIdx = new Map<string, number>();
  cols.forEach((c, ci) => c.forEach((id) => colIdx.set(id, ci)));
  const yOf = new Map<string, number>();
  const place = () => cols.forEach((c) => c.forEach((id, i) => yOf.set(id, i - (c.length - 1) / 2)));
  place();
  const sweep = (ci: number, side: -1 | 1) => {
    const c = cols[ci];
    const bary = new Map<string, number>();
    for (const id of c) {
      const ys = (nbrs.get(id) ?? []).filter((nb) => Math.sign(colIdx.get(nb)! - ci) === side).map((nb) => yOf.get(nb)!);
      bary.set(id, ys.length ? ys.reduce((s, v) => s + v, 0) / ys.length : yOf.get(id)!);
    }
    c.sort((a, b) => bary.get(a)! - bary.get(b)! || yOf.get(a)! - yOf.get(b)!);
    c.forEach((id, i) => yOf.set(id, i - (c.length - 1) / 2));
  };
  for (let it = 0; it < 4; it++) {
    for (let ci = 1; ci < cols.length; ci++) sweep(ci, -1);
    for (let ci = cols.length - 2; ci >= 0; ci--) sweep(ci, 1);
  }

  // 4. coordinates; a column with more than MAX_ROWS boxes wraps into extra sub-columns
  const rows = Math.min(MAX_ROWS, Math.max(...cols.map((c) => c.length)));
  const pos = new Map<string, Point>();
  let x = 0;
  for (const c of cols) {
    const subs = Math.ceil(c.length / MAX_ROWS);
    const per = Math.ceil(c.length / subs);
    for (let s = 0; s < subs; s++) {
      const chunk = c.slice(s * per, (s + 1) * per);
      const offset = ((rows - chunk.length) * ROW_H) / 2;
      chunk.forEach((id, i) => pos.set(id, { x, y: offset + i * ROW_H }));
      x += COL_W;
    }
  }
  return { ids: nodes.map((n) => n.id), pos, w: x - COL_W + NODE_W, h: (rows - 1) * ROW_H + NODE_H };
}

function median(v: number[]): number {
  const s = [...v].sort((a, b) => a - b);
  return s[Math.floor((s.length - 1) / 2)];
}

/** Node colors by entity type (a type label is always shown too, so color is not the only cue). */
export const TYPE_STYLE: Record<string, string> = {
  dataset: "border-info/50 bg-info-soft",
  pointer: "border-info/30 bg-subtle",
  location: "border-info/30 bg-subtle",
  issue: "border-danger/50 bg-danger-soft",
  step: "border-warn/50 bg-warn-soft",
  run: "border-violet/50 bg-violet-soft",
  finding: "border-ok/50 bg-ok-soft",
  idea: "border-accent/50 bg-accent-soft",
  board: "border-accent/30 bg-accent-soft",
  note: "border-accent/30 bg-accent-soft",
  paper: "border-line-strong bg-subtle",
  suggestion: "border-line-strong bg-subtle",
};

// ---------------------------------------------------------------- compass layout (Connections)

/**
 * The fixed "compass" of the Connections graph (docs/DESIGN.md "Connections"). It never moves
 * between loads: the same data always gives the same picture.
 *
 *                    [part of]                      <- top
 *   [dataset]-->[step]-->[run]-->( FOCUS )-->[decision]-->[doc]
 *        upstream (left, by distance)      downstream (right, by distance)
 *                 [mentioned in 7]  [related 2]     <- bottom
 *
 * In "For and against" the left column holds what supports the focus, the right column what
 * contradicts it, and "informs" goes to the bottom row.
 */
export type CompassNode = { ref: string; type: string; title: string; side: "up" | "down" | "top" | "bottom" | "center"; distance: number; updated_at?: string | null };
export type CompassEdge = { src: string; dst: string; style?: string; stance?: string | null };
export type CompassZone = "left" | "right" | "top" | "bottom" | "center";
export type Compass = {
  positions: Map<string, Point>;
  zone: Map<string, CompassZone>;
  /** small column headings ("For", "Against") at their place */
  headings: { id: string; label: string; x: number; y: number }[];
};

/** Boxes per column before it wraps outwards into one more column. */
const COMPASS_ROWS = 6;
/** The Connections boxes: inline (2 title lines) and full screen (wider, 3 title lines). */
export const CONN_W = 184;
export const CONN_H = 76;
export const CONN_W_FULL = 232;
export const CONN_H_FULL = 100;
export const CONN_COL_W = CONN_W + 80;
export type CompassSize = { w: number; h: number };

export function layoutCompass(nodes: CompassNode[], edges: CompassEdge[], focusRef: string, mode: string, size: CompassSize = { w: CONN_W, h: CONN_H }): Compass {
  const COL_W = size.w + 80;
  const ROW_H = size.h + 22;
  const ROW_GAP_X = size.w + 28;
  const positions = new Map<string, Point>();
  const zone = new Map<string, CompassZone>();
  const headings: Compass["headings"] = [];
  positions.set(focusRef, { x: 0, y: 0 });
  zone.set(focusRef, "center");

  const nbrs = new Map<string, string[]>();
  for (const e of edges) {
    nbrs.set(e.src, [...(nbrs.get(e.src) ?? []), e.dst]);
    nbrs.set(e.dst, [...(nbrs.get(e.dst) ?? []), e.src]);
  }
  const stanceTo = new Map<string, string>();
  for (const e of edges) {
    if (e.style !== "evidence" || !e.stance) continue;
    if (e.src === focusRef) stanceTo.set(e.dst, e.stance);
    if (e.dst === focusRef) stanceTo.set(e.src, e.stance);
  }

  const left = new Map<number, CompassNode[]>();
  const right = new Map<number, CompassNode[]>();
  const top: CompassNode[] = [];
  const bottom: CompassNode[] = [];
  for (const n of nodes) {
    if (n.ref === focusRef) continue;
    const d = Math.max(1, n.distance || 1);
    let z: CompassZone;
    if (mode === "for_against" && stanceTo.has(n.ref)) {
      const s = stanceTo.get(n.ref);
      z = s === "supports" ? "left" : s === "opposes" ? "right" : "bottom";
    } else if (n.side === "up") z = "left";
    else if (n.side === "down") z = "right";
    else if (n.side === "top") z = "top";
    else z = "bottom";
    zone.set(n.ref, z);
    if (z === "left") left.set(d, [...(left.get(d) ?? []), n]);
    else if (z === "right") right.set(d, [...(right.get(d) ?? []), n]);
    else if (z === "top") top.push(n);
    else bottom.push(n);
  }

  const stable = (a: CompassNode, b: CompassNode) =>
    a.type.localeCompare(b.type) || (b.updated_at ?? "").localeCompare(a.updated_at ?? "") || a.title.localeCompare(b.title) || a.ref.localeCompare(b.ref);

  // one side: columns by distance, ordered by the rows of their neighbours one step closer
  let tallest = 0;
  const placeSide = (cols: Map<number, CompassNode[]>, dir: -1 | 1) => {
    let x = 0;
    for (const d of [...cols.keys()].sort((a, b) => a - b)) {
      const col = cols.get(d)!;
      const bary = new Map<string, number>();
      for (const n of col) {
        const ys = (nbrs.get(n.ref) ?? []).map((r) => positions.get(r)?.y).filter((y): y is number => y !== undefined);
        bary.set(n.ref, ys.length ? ys.reduce((s, y) => s + y, 0) / ys.length : 0);
      }
      col.sort((a, b) => bary.get(a.ref)! - bary.get(b.ref)! || stable(a, b));
      const subs = Math.ceil(col.length / COMPASS_ROWS);
      const per = Math.ceil(col.length / subs);
      for (let s = 0; s < subs; s++) {
        x += dir * COL_W;
        const chunk = col.slice(s * per, (s + 1) * per);
        chunk.forEach((n, i) => positions.set(n.ref, { x, y: (i - (chunk.length - 1) / 2) * ROW_H }));
        tallest = Math.max(tallest, ((chunk.length - 1) / 2) * ROW_H);
      }
    }
    return x;
  };
  const leftX = placeSide(left, -1);
  const rightX = placeSide(right, 1);

  // the rows above and below: centred under the focus, wrapping outwards
  const perRow = Math.max(3, Math.min(6, Math.round((rightX - leftX) / ROW_GAP_X) + 1));
  const placeRow = (list: CompassNode[], dir: -1 | 1) => {
    list.sort(stable);
    // in "For and against" the column headings need room above the columns
    const extra = dir === -1 && mode === "for_against" ? 32 : 0;
    const start = dir * (tallest + ROW_H * 1.4 + extra);
    for (let r = 0; r * perRow < list.length; r++) {
      const chunk = list.slice(r * perRow, (r + 1) * perRow);
      const y = start + dir * r * ROW_H;
      chunk.forEach((n, i) => positions.set(n.ref, { x: (i - (chunk.length - 1) / 2) * ROW_GAP_X, y }));
    }
  };
  placeRow(top, -1);
  placeRow(bottom, 1);

  if (mode === "for_against") {
    const head = -(tallest + ROW_H * 0.75);
    if (left.size) headings.push({ id: "h:for", label: "For", x: -COL_W, y: head });
    if (right.size) headings.push({ id: "h:against", label: "Against", x: COL_W, y: head });
  }
  return { positions, zone, headings };
}
