/**
 * Pure helpers over a Connections answer: fold "mentions" into one node for the graph, the
 * relation path from the focus to each node (for the list table), and the evidence groups of
 * "For and against".
 */
import type { ConnEdge, ConnNode, Connections, Stance } from "@/api/connections";
import { pathWord } from "./family";

export const MENTIONS_REF = "cluster:mentions";

/**
 * For the graph: the bottom "mentions" (docs, meetings that only mention the focus) become one
 * "Mentioned in N" node when there are 2 or more. Nodes the server already clustered stay as
 * they are.
 */
export function foldMentions(data: Connections): { nodes: ConnNode[]; edges: ConnEdge[] } {
  const focus = data.focus.ref;
  const touching = new Map<string, ConnEdge[]>();
  for (const e of data.edges) {
    for (const r of [e.src, e.dst]) touching.set(r, [...(touching.get(r) ?? []), e]);
  }
  const onlyMentions = data.nodes.filter((n) => {
    if (n.ref === focus || n.cluster) return false;
    const es = touching.get(n.ref) ?? [];
    return es.length > 0 && es.every((e) => e.rel === "mentions" && (e.src === focus || e.dst === focus));
  });
  if (onlyMentions.length < 2) return { nodes: data.nodes, edges: data.edges };
  const drop = new Set(onlyMentions.map((n) => n.ref));
  const byStatus: Record<string, number> = {};
  for (const n of onlyMentions) if (n.status) byStatus[n.status] = (byStatus[n.status] ?? 0) + 1;
  const newest = onlyMentions.map((n) => n.updated_at ?? "").sort().pop() ?? null;
  const cluster: ConnNode = {
    ref: MENTIONS_REF,
    type: "mentions",
    key: "mentions",
    title: `Mentioned in ${onlyMentions.length}`,
    family: "other",
    status: null,
    ring: "none",
    suspect_reason: null,
    url: "",
    distance: 1,
    side: "bottom",
    cluster: { count: onlyMentions.length, rel: "mentions", by_status: byStatus, best: null, members: onlyMentions },
    owner: null,
    updated_at: newest,
  };
  const nodes = [...data.nodes.filter((n) => !drop.has(n.ref)), cluster];
  const edges = data.edges.filter((e) => !drop.has(e.src) && !drop.has(e.dst));
  edges.push({ src: MENTIONS_REF, dst: focus, rel: "mentions", style: "loose", stance: null, stance_explicit: false, label: "mentions", agent: null, confirmed: true });
  return { nodes, edges };
}

export type PathInfo = { labels: string[]; via: string[] };

/**
 * The relation path from the focus to every node, read from the focus ("rests on › made from" up,
 * "used by › evidence for" down), and the refs along it. Members of a cluster get the path of their
 * cluster.
 */
export function pathsFromFocus(data: Connections): Map<string, PathInfo> {
  // in a trace, a path only goes the way of the walk (up: to what an item rests on; down: to
  // what rests on it), so a doc that mentions a run is never "on the way" to that run
  const up = data.mode === "up";
  const down = data.mode === "down";
  const adj = new Map<string, { to: string; label: string }[]>();
  for (const e of data.edges) {
    const affects = e.rel === "affects";
    if (!down || affects) adj.set(e.src, [...(adj.get(e.src) ?? []), { to: e.dst, label: pathWord(e, true) }]);
    if ((!up && !affects) || (!up && !down)) adj.set(e.dst, [...(adj.get(e.dst) ?? []), { to: e.src, label: pathWord(e, false) }]);
  }
  const out = new Map<string, PathInfo>([[data.focus.ref, { labels: [], via: [] }]]);
  const queue = [data.focus.ref];
  while (queue.length) {
    const cur = queue.shift()!;
    const here = out.get(cur)!;
    for (const { to, label } of adj.get(cur) ?? []) {
      if (out.has(to)) continue;
      out.set(to, { labels: [...here.labels, label], via: [...here.via, to] });
      queue.push(to);
    }
  }
  for (const n of data.nodes) {
    if (!n.cluster) continue;
    const p = out.get(n.ref);
    if (p) for (const m of n.cluster.members) if (!out.has(m.ref)) out.set(m.ref, p);
  }
  return out;
}

/** Every real item of the answer (cluster members unfolded), the focus left out. */
export function flatNodes(data: Connections): ConnNode[] {
  const out: ConnNode[] = [];
  for (const n of data.nodes) {
    if (n.ref === data.focus.ref) continue;
    if (n.cluster) for (const m of n.cluster.members) out.push({ ...m, distance: m.distance || n.distance, side: m.side || n.side });
    else out.push(n);
  }
  return out;
}

/** The edge between the focus and a node (or its cluster). */
export function edgeToFocus(data: Connections, ref: string, clusterOf?: Map<string, string>): ConnEdge | undefined {
  const f = data.focus.ref;
  const r = clusterOf?.get(ref) ?? ref;
  return data.edges.find((e) => (e.src === f && e.dst === r) || (e.dst === f && e.src === r)) ?? data.edges.find((e) => e.src === r || e.dst === r);
}

/** member ref -> cluster ref */
export function clusterIndex(data: Connections): Map<string, string> {
  const m = new Map<string, string>();
  for (const n of data.nodes) if (n.cluster) for (const x of n.cluster.members) m.set(x.ref, n.ref);
  return m;
}

/** "For and against": evidence around the focus by stance, then the other links by label. */
export function stanceGroups(data: Connections): { stance: Stance | null; label: string; rows: { node: ConnNode; edge: ConnEdge }[] }[] {
  const clusterOf = clusterIndex(data);
  const groups = new Map<string, { stance: Stance | null; label: string; rows: { node: ConnNode; edge: ConnEdge }[] }>();
  const order = ["supports", "opposes", "informs"];
  for (const n of flatNodes(data)) {
    const e = edgeToFocus(data, n.ref, clusterOf);
    if (!e) continue;
    const st = e.style === "evidence" ? (e.stance ?? "informs") : null;
    const key = st ?? `other:${e.label}`;
    const label = st === "supports" ? "For" : st === "opposes" ? "Against" : st === "informs" ? "Informs" : e.label.charAt(0).toUpperCase() + e.label.slice(1);
    const g = groups.get(key) ?? { stance: st, label, rows: [] };
    g.rows.push({ node: n, edge: e });
    groups.set(key, g);
  }
  return [...groups.entries()].sort(([a], [b]) => (order.indexOf(a) + 1 || 9) - (order.indexOf(b) + 1 || 9) || a.localeCompare(b)).map(([, g]) => g);
}
