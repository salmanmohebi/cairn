import "@xyflow/react/dist/style.css";
import { Background, Controls, Handle, MarkerType, Position, ReactFlow, type Edge, type Node, type NodeProps } from "@xyflow/react";
import clsx from "clsx";
import { Workflow } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router";
import { ENTITY_LABELS, type Graph, type GraphNode } from "@/api/core";
import { usePipeline } from "@/api/data";
import { EmptyState, ErrorBox, PageSpinner, StatusBadge } from "@/components";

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

type NodeData = { info: GraphNode; focus: boolean };
type EntityNodeType = Node<NodeData, "entity">;

const TYPE_STYLE: Record<string, string> = {
  dataset: "border-info/50 bg-info-soft",
  step: "border-warn/50 bg-warn-soft",
  run: "border-violet/50 bg-violet-soft",
  pointer: "border-line bg-subtle",
};

function EntityNode({ data }: NodeProps<EntityNodeType>) {
  const { info, focus } = data;
  return (
    <div
      className={clsx(
        "w-52 cursor-pointer rounded-lg border px-3 py-2 text-left shadow-xs transition-shadow hover:shadow-md",
        TYPE_STYLE[info.type] ?? "border-line bg-surface",
        focus && "ring-2 ring-accent ring-offset-2 ring-offset-bg",
      )}
      title={info.title}
    >
      <Handle type="target" position={Position.Left} className="h-2! w-2! border-0! bg-muted!" />
      <div className="flex items-center justify-between gap-2">
        <span className="text-[10px] font-semibold uppercase tracking-wide text-muted">{ENTITY_LABELS[info.type] ?? info.type}</span>
        {info.status && <StatusBadge status={info.status} className="px-1.5! py-0! text-[10px]!" />}
      </div>
      <p className="mt-0.5 line-clamp-2 text-sm font-medium text-fg">{info.title}</p>
      <Handle type="source" position={Position.Right} className="h-2! w-2! border-0! bg-muted!" />
    </div>
  );
}

const nodeTypes = { entity: EntityNode };

const COL_W = 270;
const ROW_H = 96;

/**
 * Left-to-right layered layout. Data flows from dst to src for both derived_from and produced_by
 * (a run derived_from a dataset: dataset -> run; a dataset produced_by a step: step -> dataset).
 */
function layout(graph: Graph, focusId: string): { nodes: EntityNodeType[]; edges: Edge[] } {
  const ids = new Set(graph.nodes.map((n) => n.id));
  const flow = graph.edges.filter((e) => ids.has(e.source) && ids.has(e.target)).map((e) => ({ id: e.id, from: e.target, to: e.source, rel: e.rel }));
  const rank = new Map<string, number>(graph.nodes.map((n) => [n.id, 0]));
  // longest path from the sources (bounded, so cycles cannot loop forever)
  for (let i = 0; i < graph.nodes.length; i++) {
    let changed = false;
    for (const e of flow) {
      const r = (rank.get(e.from) ?? 0) + 1;
      if (r > (rank.get(e.to) ?? 0) && r <= graph.nodes.length) {
        rank.set(e.to, r);
        changed = true;
      }
    }
    if (!changed) break;
  }
  const cols = new Map<number, GraphNode[]>();
  for (const n of graph.nodes) {
    const r = rank.get(n.id) ?? 0;
    cols.set(r, [...(cols.get(r) ?? []), n]);
  }
  const maxRows = Math.max(1, ...[...cols.values()].map((c) => c.length));
  const nodes: EntityNodeType[] = [];
  for (const [r, col] of cols) {
    col.sort((a, b) => a.type.localeCompare(b.type) || a.title.localeCompare(b.title));
    const offset = ((maxRows - col.length) * ROW_H) / 2;
    col.forEach((n, i) =>
      nodes.push({ id: n.id, type: "entity", position: { x: r * COL_W, y: offset + i * ROW_H }, data: { info: n, focus: n.id === focusId }, draggable: true, connectable: false }),
    );
  }
  const edges: Edge[] = flow.map((e) => ({
    id: e.id,
    source: e.from,
    target: e.to,
    label: e.rel === "produced_by" ? "produced" : "used by",
    animated: false,
    markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16 },
    style: { strokeWidth: 1.5 },
    labelStyle: { fontSize: 10 },
    labelBgPadding: [4, 2] as [number, number],
  }));
  return { nodes, edges };
}

/** Steps, runs and datasets that made or used this dataset, as a graph (core links). */
export function PipelineGraph({ projectSlug, datasetId }: { projectSlug: string; datasetId: string }) {
  const navigate = useNavigate();
  const dark = useIsDark();
  const { data, isLoading, error } = usePipeline(projectSlug, datasetId);
  const focusId = `dataset:${datasetId}`;
  const { nodes, edges } = useMemo(() => (data ? layout(data, focusId) : { nodes: [], edges: [] }), [data, focusId]);

  if (error) return <ErrorBox error={error} />;
  if (isLoading) return <PageSpinner />;
  if (!data || data.edges.length === 0)
    return (
      <EmptyState icon={<Workflow />} title="No pipeline yet">
        Nothing is linked to this dataset yet. When a step lists it as an input or output, or a run or dataset is made from it, the pipeline shows here.
        Use <span className="font-medium">Links → Made from / Produced by</span> to link it by hand.
      </EmptyState>
    );

  return (
    <div className="space-y-2">
      <div className="h-[22rem] overflow-hidden rounded-lg border border-line bg-bg sm:h-[30rem]">
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          fitView
          minZoom={0.2}
          maxZoom={1.5}
          nodesConnectable={false}
          forceColorMode={dark ? "dark" : "light"}
          proOptions={{ hideAttribution: true }}
          onNodeClick={(_e, n) => navigate((n.data as NodeData).info.url)}
        >
          <Background gap={20} size={1} />
          <Controls showInteractive={false} />
        </ReactFlow>
      </div>
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
        <span>Arrows show how data flows. Click a box to open it.</span>
        <span className="inline-flex items-center gap-1">
          <span className="h-2.5 w-2.5 rounded-sm border border-info/50 bg-info-soft" /> dataset
        </span>
        <span className="inline-flex items-center gap-1">
          <span className="h-2.5 w-2.5 rounded-sm border border-warn/50 bg-warn-soft" /> step
        </span>
        <span className="inline-flex items-center gap-1">
          <span className="h-2.5 w-2.5 rounded-sm border border-violet/50 bg-violet-soft" /> run
        </span>
      </p>
    </div>
  );
}
