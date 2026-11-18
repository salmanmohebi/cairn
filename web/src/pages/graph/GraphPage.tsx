import "@xyflow/react/dist/style.css";
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  type Edge,
  type Node,
  type NodeProps,
  useNodesState,
} from "@xyflow/react";
import clsx from "clsx";
import { Crosshair, ExternalLink, Network, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { ENTITY_LABELS, RELS, useProjectSlug, type Graph, type GraphNode, type Rel } from "@/api/core";
import { useGraph, useImpact } from "@/api/overview";
import { Badge, ButtonLink, Card, EmptyState, ErrorBox, PageHeader, PageSpinner, Select, Spinner, StageBadge, StatusBadge } from "@/components";
import { AutoFit } from "./AutoFit";
import { EDGE_LABEL, layoutGraph, MINIMAP_COLOR, REL_LABEL, TYPE_STYLE } from "./layout";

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

type Mark = "selected" | "impact" | "near" | "dim" | "none";
type NodeData = { info: GraphNode; mark: Mark; depth?: number };
type EntityNode = Node<NodeData, "entity">;

function EntityBox({ data }: NodeProps<EntityNode>) {
  const { info, mark, depth } = data;
  return (
    <div
      className={clsx(
        "w-52 cursor-pointer rounded-lg border px-3 py-2 text-left shadow-xs transition",
        TYPE_STYLE[info.type] ?? "border-line bg-surface",
        mark === "selected" && "ring-2 ring-accent ring-offset-2 ring-offset-bg",
        mark === "impact" && "ring-2 ring-danger ring-offset-1 ring-offset-bg",
        mark === "dim" && "opacity-30",
      )}
      title={`${ENTITY_LABELS[info.type] ?? info.type}: ${info.title}`}
    >
      <Handle type="target" position={Position.Left} className="h-2! w-2! border-0! bg-muted!" />
      <div className="flex items-center justify-between gap-2">
        <span className="text-[11px] font-semibold uppercase tracking-wide text-muted">{ENTITY_LABELS[info.type] ?? info.type}</span>
        {mark === "impact" ? (
          <span className="text-[11px] font-semibold text-danger">impacted{depth ? ` · ${depth}` : ""}</span>
        ) : (
          info.status && <StatusBadge status={info.status} className="px-1.5! py-0! text-[10px]!" />
        )}
      </div>
      <p className="mt-0.5 line-clamp-2 text-sm font-medium text-fg">{info.title}</p>
      <Handle type="source" position={Position.Right} className="h-2! w-2! border-0! bg-muted!" />
    </div>
  );
}

const nodeTypes = { entity: EntityBox };

/**
 * Lineage graph of the project: entities and the links between them (core /graph endpoint).
 * Filter by type and link kind, focus on one entity, click a box to see what it impacts.
 */
export default function GraphPage() {
  const slug = useProjectSlug();
  const navigate = useNavigate();
  const dark = useIsDark();
  const [params, setParams] = useSearchParams();
  const focus = params.get("focus") ?? "";
  const depth = Number(params.get("depth") ?? 2) || 2;
  const selectedId = params.get("node") ?? "";
  const [hiddenTypes, setHiddenTypes] = useState<Set<string>>(new Set());
  const [hiddenRels, setHiddenRels] = useState<Set<string>>(new Set());

  const setParam = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(patch)) {
      if (v === null || v === "") next.delete(k);
      else next.set(k, v);
    }
    setParams(next, { replace: true });
  };

  const { data, isLoading, isFetching, error } = useGraph(slug, { focus: focus || undefined, depth: focus ? depth : undefined });

  // client-side filters keep the chip list stable while you toggle
  const filtered: Graph | undefined = useMemo(() => {
    if (!data) return undefined;
    const edges = data.edges.filter((e) => !hiddenRels.has(e.rel));
    const nodes = data.nodes.filter((n) => !hiddenTypes.has(n.type));
    const ids = new Set(nodes.map((n) => n.id));
    return { nodes, edges: edges.filter((e) => ids.has(e.source) && ids.has(e.target)) };
  }, [data, hiddenTypes, hiddenRels]);

  const typeCounts = useMemo(() => countBy(data?.nodes ?? [], (n) => n.type), [data]);
  const relCounts = useMemo(() => countBy(data?.edges ?? [], (e) => e.rel), [data]);

  const layout = useMemo(() => (filtered ? layoutGraph(filtered) : null), [filtered]);
  const [base, setBase, onNodesChange] = useNodesState<EntityNode>([]);
  useEffect(() => {
    if (!filtered || !layout) return;
    setBase(
      filtered.nodes.map((n) => ({
        id: n.id,
        type: "entity",
        position: layout.positions.get(n.id) ?? { x: 0, y: 0 },
        data: { info: n, mark: "none" },
        connectable: false,
      })),
    );
  }, [filtered, layout]);

  const selected = data?.nodes.find((n) => n.id === selectedId);
  const impact = useImpact(slug, selected?.type, selected?.entity_id);
  const impactDepth = useMemo(() => new Map((impact.data?.items ?? []).map((i) => [`${i.type}:${i.id}`, i.depth])), [impact.data]);
  const neighbours = useMemo(() => {
    const set = new Set<string>();
    if (!selectedId || !filtered) return set;
    for (const e of filtered.edges) {
      if (e.source === selectedId) set.add(e.target);
      if (e.target === selectedId) set.add(e.source);
    }
    return set;
  }, [filtered, selectedId]);

  const nodes: EntityNode[] = useMemo(
    () =>
      base.map((n) => {
        let mark: Mark = "none";
        if (selectedId) {
          if (n.id === selectedId) mark = "selected";
          else if (impactDepth.has(n.id)) mark = "impact";
          else if (neighbours.has(n.id)) mark = "near";
          else mark = "dim";
        }
        return { ...n, data: { ...n.data, mark, depth: impactDepth.get(n.id) } };
      }),
    [base, selectedId, impactDepth, neighbours],
  );

  const edges: Edge[] = useMemo(() => {
    if (!layout) return [];
    const inImpact = (id: string) => id === selectedId || impactDepth.has(id);
    return layout.edges.map((e) => {
      // lit: edges touching the selected box, and edges along its impact
      const on = !!selectedId && (e.from === selectedId || e.to === selectedId || (inImpact(e.from) && inImpact(e.to)));
      const dim = !!selectedId && !on;
      return {
        id: e.id,
        source: e.from,
        target: e.to,
        label: EDGE_LABEL[e.rel],
        animated: on,
        markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16 },
        style: { strokeWidth: on ? 2 : 1.5, opacity: dim ? 0.25 : 1, stroke: on ? "var(--c-accent)" : undefined, strokeDasharray: e.rel === "mentions" || e.rel === "relates" ? "4 3" : undefined },
        labelStyle: { fontSize: 10, opacity: dim ? 0.3 : 1 },
        labelBgPadding: [4, 2] as [number, number],
      };
    });
  }, [layout, selectedId, impactDepth, neighbours]);

  const toggle = (set: Set<string>, setter: (s: Set<string>) => void, key: string) => {
    const next = new Set(set);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    setter(next);
  };

  const empty = data && data.nodes.length === 0;

  return (
    <div>
      <PageHeader
        title="Graph"
        description="How data, steps, runs, results, ideas and docs connect. Click a box to see what it impacts; double-click to open it."
        actions={isFetching && !isLoading && <Spinner size={14} label="Updating" />}
      />
      <ErrorBox error={error} className="mb-4" />
      {isLoading ? (
        <PageSpinner />
      ) : empty ? (
        <EmptyState
          icon={<Network />}
          title={focus ? "Nothing is linked to this entity" : "No links yet"}
          action={focus ? <ButtonLink to={`/p/${slug}/graph`}>Show the whole graph</ButtonLink> : undefined}
        >
          The graph is built from links: a run made from a dataset, a step that produced data, an issue that affects a run, a result and its evidence.
          Links are added by steps, by agents, by [[wikilinks]] in text, or by hand in the Links panel of any page.
        </EmptyState>
      ) : (
        data &&
        filtered && (
          <>
            <div className="mb-3 space-y-2">
              <ChipRow label="Types">
                {Object.entries(typeCounts)
                  .sort((a, b) => b[1] - a[1])
                  .map(([t, n]) => (
                    <Chip key={t} on={!hiddenTypes.has(t)} onClick={() => toggle(hiddenTypes, setHiddenTypes, t)} swatch={TYPE_STYLE[t] ?? "border-line bg-surface"}>
                      {ENTITY_LABELS[t as keyof typeof ENTITY_LABELS] ?? t} <span className="text-muted">{n}</span>
                    </Chip>
                  ))}
              </ChipRow>
              <ChipRow label="Links">
                {RELS.filter((r) => relCounts[r]).map((r) => (
                  <Chip key={r} on={!hiddenRels.has(r)} onClick={() => toggle(hiddenRels, setHiddenRels, r)}>
                    {REL_LABEL[r as Rel]} <span className="text-muted">{relCounts[r]}</span>
                  </Chip>
                ))}
              </ChipRow>
              {focus && (
                <div className="flex flex-wrap items-center gap-2 text-sm">
                  <Badge tone="accent" icon={<Crosshair size={11} />}>
                    Focus: {data.nodes.find((n) => n.id === focus || `${n.type}:${n.entity_id}` === focus)?.title ?? focus}
                  </Badge>
                  <Select
                    aria-label="Depth"
                    value={String(depth)}
                    onChange={(e) => setParam({ depth: e.target.value })}
                    options={[1, 2, 3, 4, 5, 6].map((d) => ({ value: String(d), label: `${d} ${d === 1 ? "step" : "steps"} away` }))}
                    className="h-7 w-auto text-xs"
                  />
                  <button type="button" onClick={() => setParam({ focus: null, depth: null })} className="inline-flex items-center gap-1 text-xs text-accent hover:underline">
                    <X size={12} /> Show all
                  </button>
                </div>
              )}
            </div>
            <div className="grid gap-4 lg:grid-cols-[1fr_18rem]">
              <div className="h-[60vh] min-h-80 overflow-hidden rounded-lg border border-line bg-bg lg:h-[calc(100vh-17rem)]">
                {filtered.nodes.length === 0 ? (
                  <div className="flex h-full items-center justify-center p-6 text-center text-sm text-muted">All types are hidden. Turn some back on above.</div>
                ) : (
                  <ReactFlow
                    nodes={nodes}
                    edges={edges}
                    nodeTypes={nodeTypes}
                    onNodesChange={onNodesChange}
                    minZoom={0.1}
                    maxZoom={1.5}
                    nodesConnectable={false}
                    forceColorMode={dark ? "dark" : "light"}
                    proOptions={{ hideAttribution: true }}
                    onNodeClick={(_e, n) => setParam({ node: n.id === selectedId ? null : n.id })}
                    onNodeDoubleClick={(_e, n) => navigate((n.data as NodeData).info.url)}
                    onPaneClick={() => selectedId && setParam({ node: null })}
                  >
                    <Background gap={20} size={1} />
                    <Controls showInteractive={false} fitViewOptions={{ padding: 0.05 }} />
                    {filtered.nodes.length > 8 && (
                      <MiniMap
                        pannable
                        zoomable
                        ariaLabel="Mini map of the whole graph"
                        nodeColor={(n) => MINIMAP_COLOR[(n.data as NodeData).info.type] ?? "var(--c-line-strong)"}
                        nodeBorderRadius={6}
                        bgColor="var(--c-surface)"
                        maskColor="color-mix(in srgb, var(--c-bg) 60%, transparent)"
                        className="hidden! rounded-md border border-line sm:block!"
                      />
                    )}
                    {layout && <AutoFit positions={layout.positions} primary={layout.primary} anchor={selectedId || undefined} />}
                  </ReactFlow>
                )}
              </div>
              <SidePanel
                slug={slug}
                node={selected}
                impact={impact}
                nodeCount={filtered.nodes.length}
                edgeCount={filtered.edges.length}
                onClose={() => setParam({ node: null })}
                onFocus={(id) => setParam({ focus: id, node: id })}
              />
            </div>
          </>
        )
      )}
    </div>
  );
}

function countBy<T>(items: T[], key: (t: T) => string): Record<string, number> {
  const out: Record<string, number> = {};
  for (const i of items) out[key(i)] = (out[key(i)] ?? 0) + 1;
  return out;
}

function ChipRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <span className="w-12 shrink-0 text-xs font-medium text-muted">{label}</span>
      {children}
    </div>
  );
}

function Chip({ on, onClick, swatch, children }: { on: boolean; onClick: () => void; swatch?: string; children: React.ReactNode }) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className={clsx(
        "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs transition",
        on ? "border-line-strong bg-surface text-fg" : "border-dashed border-line bg-transparent text-muted line-through opacity-70",
      )}
    >
      {swatch && <span className={clsx("h-2.5 w-2.5 rounded-sm border", swatch)} aria-hidden />}
      {children}
    </button>
  );
}

function SidePanel({
  slug,
  node,
  impact,
  nodeCount,
  edgeCount,
  onClose,
  onFocus,
}: {
  slug: string;
  node: GraphNode | undefined;
  impact: ReturnType<typeof useImpact>;
  nodeCount: number;
  edgeCount: number;
  onClose: () => void;
  onFocus: (id: string) => void;
}) {
  if (!node) {
    return (
      <Card title="How to read it" className="self-start">
        <ul className="space-y-2 text-sm text-muted">
          <li>Arrows follow the flow: data → step → run → result.</li>
          <li>
            <span className="font-medium text-fg">Click</span> a box to select it and see its <span className="font-medium text-danger">impact</span>: everything
            made from it, and results and docs that rely on it.
          </li>
          <li>
            <span className="font-medium text-fg">Double-click</span> a box to open its page.
          </li>
          <li>Dashed lines are mentions and loose relations.</li>
          <li>Drag to move around, scroll or pinch to zoom. The map in the corner shows the whole graph; the frame button fits it all on screen.</li>
        </ul>
        <p className="mt-3 text-xs text-muted">
          {nodeCount} items · {edgeCount} links
        </p>
      </Card>
    );
  }
  const items = impact.data?.items ?? [];
  return (
    <Card
      title={ENTITY_LABELS[node.type] ?? node.type}
      className="self-start"
      actions={
        <button type="button" onClick={onClose} className="rounded p-1 text-muted hover:bg-subtle hover:text-fg" aria-label="Clear selection">
          <X size={14} />
        </button>
      }
    >
      <p className="font-medium text-fg">{node.title}</p>
      <div className="mt-1.5 flex flex-wrap gap-1.5">
        <StatusBadge status={node.status} />
        <StageBadge stage={node.stage} />
      </div>
      <div className="mt-3 flex flex-wrap gap-2">
        <ButtonLink to={node.url} size="sm" variant="primary" icon={<ExternalLink size={13} />}>
          Open
        </ButtonLink>
        <button type="button" onClick={() => onFocus(node.id)} className="inline-flex h-7 items-center gap-1 rounded-md border border-line px-2.5 text-xs hover:bg-subtle">
          <Crosshair size={13} /> Focus here
        </button>
      </div>
      <div className="mt-4 border-t border-line pt-3">
        <h4 className="text-xs font-semibold uppercase tracking-wide text-muted">Impact</h4>
        {impact.isLoading ? (
          <Spinner size={14} className="mt-2" />
        ) : impact.error ? (
          <ErrorBox error={impact.error} className="mt-2" />
        ) : items.length === 0 ? (
          <p className="mt-1 text-sm text-muted">Nothing depends on this.</p>
        ) : (
          <>
            <p className="mt-1 text-sm text-muted">
              {items.length} {items.length === 1 ? "item depends" : "items depend"} on this.
            </p>
            <ul className="mt-2 max-h-72 space-y-1.5 overflow-y-auto">
              {items.map((i) => (
                <li key={`${i.type}:${i.id}`} className="text-sm">
                  <Link to={i.url || `/p/${slug}`} className="group flex items-start gap-2">
                    <Badge tone="danger" className="mt-0.5 shrink-0">
                      {ENTITY_LABELS[i.type] ?? i.type}
                    </Badge>
                    <span className="min-w-0 flex-1 text-fg group-hover:text-accent">
                      {i.title}
                      <span className="ml-1 text-xs text-muted">
                        {i.via ? `${i.via.replace(/_/g, " ")} · ` : ""}
                        {i.depth} {i.depth === 1 ? "step" : "steps"}
                      </span>
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </Card>
  );
}
