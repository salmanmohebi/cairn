import "@xyflow/react/dist/style.css";
import { Background, Controls, Handle, MarkerType, Position, ReactFlow, type Edge, type Node, type NodeProps } from "@xyflow/react";
import clsx from "clsx";
import { Workflow } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router";
import { ENTITY_LABELS, type Graph, type GraphNode } from "@/api/core";
import { usePipeline } from "@/api/data";
import { AutoFit } from "@/pages/graph/AutoFit";
import { layoutGraph, type GraphLayout } from "@/pages/graph/layout";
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
        <span className="text-[11px] font-semibold uppercase tracking-wide text-muted">{ENTITY_LABELS[info.type] ?? info.type}</span>
        {info.status && <StatusBadge status={info.status} className="px-1.5! py-0! text-[10px]!" />}
      </div>
      <p className="mt-0.5 line-clamp-2 text-sm font-medium text-fg">{info.title}</p>
      <Handle type="source" position={Position.Right} className="h-2! w-2! border-0! bg-muted!" />
    </div>
  );
}

const nodeTypes = { entity: EntityNode };

/** Left-to-right layered layout (shared with the project Graph page). Data flows from inputs to outputs. */
function layout(graph: Graph, focusId: string): { nodes: EntityNodeType[]; edges: Edge[]; result: GraphLayout } {
  const result = layoutGraph(graph);
  const nodes: EntityNodeType[] = graph.nodes.map((n) => ({
    id: n.id,
    type: "entity",
    position: result.positions.get(n.id) ?? { x: 0, y: 0 },
    data: { info: n, focus: n.id === focusId },
    draggable: true,
    connectable: false,
  }));
  const edges: Edge[] = result.edges.map((e) => ({
    id: e.id,
    source: e.from,
    target: e.to,
    label: e.rel === "produced_by" ? "produced" : "used by",
    animated: false,
    markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16 },
    style: { strokeWidth: 1.5 },
    labelStyle: { fontSize: 11 },
    labelBgPadding: [4, 2] as [number, number],
  }));
  return { nodes, edges, result };
}

/** Steps, runs and datasets that made or used this dataset, as a graph (core links). */
export function PipelineGraph({ projectSlug, datasetId }: { projectSlug: string; datasetId: string }) {
  const navigate = useNavigate();
  const dark = useIsDark();
  const { data, isLoading, error } = usePipeline(projectSlug, datasetId);
  const focusId = `dataset:${datasetId}`;
  const laid = useMemo(() => (data ? layout(data, focusId) : null), [data, focusId]);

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
          nodes={laid?.nodes ?? []}
          edges={laid?.edges ?? []}
          nodeTypes={nodeTypes}
          minZoom={0.1}
          maxZoom={1.5}
          nodesConnectable={false}
          forceColorMode={dark ? "dark" : "light"}
          proOptions={{ hideAttribution: true }}
          onNodeClick={(_e, n) => navigate((n.data as NodeData).info.url)}
        >
          <Background gap={20} size={1} />
          <Controls showInteractive={false} fitViewOptions={{ padding: 0.05 }} />
          {laid && <AutoFit positions={laid.result.positions} primary={laid.result.primary} anchor={focusId} />}
        </ReactFlow>
      </div>
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
        <span>Arrows show how data flows. Click a box to open it. Drag to move around; the frame button shows the whole pipeline.</span>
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
