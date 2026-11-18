import { useReactFlow, useViewportStore } from "@xyflow/react";
import { useEffect, useMemo, useRef } from "react";
import { NODE_H, NODE_W, type Point } from "./layout";

/** Below this zoom the box text is too small to read, so we do not zoom out further on open. */
export const READABLE_ZOOM = 0.75;
const MAX_OPEN_ZOOM = 1;
const PAD = 24;

type Box = { x: number; y: number; w: number; h: number };

function boundsOf(points: Point[]): Box | null {
  if (points.length === 0) return null;
  const minX = Math.min(...points.map((p) => p.x));
  const minY = Math.min(...points.map((p) => p.y));
  const maxX = Math.max(...points.map((p) => p.x)) + NODE_W;
  const maxY = Math.max(...points.map((p) => p.y)) + NODE_H;
  return { x: minX, y: minY, w: maxX - minX, h: maxY - minY };
}

/**
 * Sets the opening view once per layout (render it inside <ReactFlow>). A refetch that gives the
 * same layout does not move the view, so the user's pan and zoom stay.
 * - Whole graph fits at a readable zoom: show all of it.
 * - Otherwise, the main part fits: show the main part.
 * - Otherwise, open at a readable zoom on the anchor box (if given), or on the start of the main part.
 * The fit-view button and the mini map still show everything.
 * Box sizes come from the layout, so this does not wait for React Flow to measure the nodes.
 */
export function AutoFit({ positions, primary, anchor }: { positions: Map<string, Point>; primary: string[]; anchor?: string }) {
  const rf = useReactFlow();
  const width = useViewportStore((s) => s.width);
  const height = useViewportStore((s) => s.height);
  const done = useRef<string | null>(null);
  const layoutKey = useMemo(
    () =>
      [...positions]
        .map(([id, p]) => `${id}@${Math.round(p.x)},${Math.round(p.y)}`)
        .sort()
        .join(";"),
    [positions],
  );

  useEffect(() => {
    if (!rf.viewportInitialized || !width || !height || done.current === layoutKey) return;
    const all = boundsOf([...positions.values()]);
    if (!all) return;
    done.current = layoutKey;
    const availW = Math.max(1, width - 2 * PAD);
    const availH = Math.max(1, height - 2 * PAD);
    const zoomFor = (b: Box) => Math.min(availW / b.w, availH / b.h, MAX_OPEN_ZOOM);
    const center = (b: Box, zoom: number) => ({ x: width / 2 - (b.x + b.w / 2) * zoom, y: height / 2 - (b.y + b.h / 2) * zoom, zoom });

    if (zoomFor(all) >= READABLE_ZOOM) {
      void rf.setViewport(center(all, zoomFor(all)));
      return;
    }
    const main = boundsOf(primary.map((id) => positions.get(id)).filter((p): p is Point => !!p)) ?? all;
    if (zoomFor(main) >= READABLE_ZOOM) {
      void rf.setViewport(center(main, zoomFor(main)));
      return;
    }
    const zoom = READABLE_ZOOM;
    const a = anchor ? positions.get(anchor) : undefined;
    if (a) {
      void rf.setViewport(center({ x: a.x, y: a.y, w: NODE_W, h: NODE_H }, zoom));
      return;
    }
    // start of the main part: its left edge, centered on it vertically when it fits, else its top
    const y = main.h * zoom <= availH ? height / 2 - (main.y + main.h / 2) * zoom : PAD - main.y * zoom;
    void rf.setViewport({ x: PAD - main.x * zoom, y, zoom });
  }, [rf, rf.viewportInitialized, width, height, layoutKey, positions, primary, anchor]);

  return null;
}
