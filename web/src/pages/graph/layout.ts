import type { Graph, GraphEdge, GraphNode, Rel } from "@/api/core";

export const COL_W = 260;
export const ROW_H = 92;
const COMPONENT_GAP = 60;

/**
 * Direction of "flow" for each rel, so the picture reads left to right:
 * - derived_from / produced_by / evidence: dst comes first (dataset -> run, step -> dataset, run -> result)
 * - affects / fixes / mentions / relates: src comes first (issue -> dataset, step -> issue, doc -> run)
 */
const REVERSED: Rel[] = ["derived_from", "produced_by", "evidence"];

export type FlowEdge = { id: string; from: string; to: string; rel: Rel };

export function flowEdges(edges: GraphEdge[], ids: Set<string>): FlowEdge[] {
  return edges
    .filter((e) => ids.has(e.source) && ids.has(e.target) && e.source !== e.target)
    .map((e) => (REVERSED.includes(e.rel) ? { id: e.id, from: e.target, to: e.source, rel: e.rel } : { id: e.id, from: e.source, to: e.target, rel: e.rel }));
}

/**
 * Layered layout without extra libraries: each connected part of the graph gets its own band;
 * inside it, a node's column is the longest path from a start node (bounded, so cycles are safe).
 */
export function layoutGraph(graph: Graph): { positions: Map<string, { x: number; y: number }>; edges: FlowEdge[] } {
  const ids = new Set(graph.nodes.map((n) => n.id));
  const edges = flowEdges(graph.edges, ids);
  const byId = new Map(graph.nodes.map((n) => [n.id, n]));

  // connected parts (undirected)
  const adj = new Map<string, string[]>();
  for (const e of edges) {
    adj.set(e.from, [...(adj.get(e.from) ?? []), e.to]);
    adj.set(e.to, [...(adj.get(e.to) ?? []), e.from]);
  }
  const partOf = new Map<string, number>();
  const parts: string[][] = [];
  for (const n of graph.nodes) {
    if (partOf.has(n.id)) continue;
    const idx = parts.length;
    const stack = [n.id];
    const members: string[] = [];
    partOf.set(n.id, idx);
    while (stack.length) {
      const cur = stack.pop()!;
      members.push(cur);
      for (const nb of adj.get(cur) ?? []) {
        if (!partOf.has(nb)) {
          partOf.set(nb, idx);
          stack.push(nb);
        }
      }
    }
    parts.push(members);
  }
  // biggest parts first; single nodes last
  parts.sort((a, b) => b.length - a.length);

  const rank = new Map<string, number>(graph.nodes.map((n) => [n.id, 0]));
  const limit = graph.nodes.length;
  for (let i = 0; i < limit; i++) {
    let changed = false;
    for (const e of edges) {
      const r = (rank.get(e.from) ?? 0) + 1;
      if (r > (rank.get(e.to) ?? 0) && r <= limit) {
        rank.set(e.to, r);
        changed = true;
      }
    }
    if (!changed) break;
  }

  const positions = new Map<string, { x: number; y: number }>();
  let top = 0;
  const loners: string[] = [];
  for (const members of parts) {
    if (members.length === 1) {
      loners.push(members[0]);
      continue;
    }
    const cols = new Map<number, GraphNode[]>();
    for (const id of members) {
      const r = rank.get(id) ?? 0;
      cols.set(r, [...(cols.get(r) ?? []), byId.get(id)!]);
    }
    const rows = Math.max(...[...cols.values()].map((c) => c.length));
    for (const [r, col] of cols) {
      col.sort((a, b) => a.type.localeCompare(b.type) || a.title.localeCompare(b.title));
      const offset = ((rows - col.length) * ROW_H) / 2;
      col.forEach((n, i) => positions.set(n.id, { x: r * COL_W, y: top + offset + i * ROW_H }));
    }
    top += rows * ROW_H + COMPONENT_GAP;
  }
  // nodes without links in the current filter: a grid at the bottom
  const perRow = 5;
  loners.forEach((id, i) => positions.set(id, { x: (i % perRow) * COL_W, y: top + Math.floor(i / perRow) * ROW_H }));
  return { positions, edges };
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

/** Edge labels, read along the arrow (the arrow follows the flow, see REVERSED). */
export const EDGE_LABEL: Record<Rel, string> = {
  derived_from: "input to",
  produced_by: "produced",
  affects: "affects",
  fixes: "fixes",
  mentions: "mentions",
  evidence: "supports",
  relates: "relates",
};

/** Names for the rel filter. */
export const REL_LABEL: Record<Rel, string> = {
  derived_from: "made from",
  produced_by: "produced",
  affects: "affects",
  fixes: "fixes",
  mentions: "mentions",
  evidence: "evidence",
  relates: "relates",
};
