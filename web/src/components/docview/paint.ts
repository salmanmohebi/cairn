/**
 * Named text highlights shared by every DocumentView on the page. Each view paints its own
 * ranges; the browser highlight of a name is the union of all views (CSS Custom Highlight API).
 */
import { highlightsSupported } from "./anchors";

export const H = {
  open: "cairn-comment",
  resolved: "cairn-comment-resolved",
  suggest: "cairn-comment-suggest",
  hover: "cairn-comment-hover",
  active: "cairn-comment-active",
  draft: "cairn-comment-draft",
} as const;
export type HighlightName = (typeof H)[keyof typeof H];

const PRIORITY: Record<HighlightName, number> = {
  "cairn-comment-resolved": 0,
  "cairn-comment": 1,
  "cairn-comment-suggest": 1,
  "cairn-comment-hover": 2,
  "cairn-comment-active": 3,
  "cairn-comment-draft": 4,
};

const byView = new Map<string, Map<HighlightName, Range[]>>();

function flush(name: HighlightName) {
  if (!highlightsSupported()) return;
  const all: Range[] = [];
  for (const m of byView.values()) all.push(...(m.get(name) ?? []));
  if (all.length) {
    const h = new Highlight(...all);
    h.priority = PRIORITY[name];
    CSS.highlights.set(name, h);
  }
  else CSS.highlights.delete(name);
}

export function paint(view: string, ranges: Partial<Record<HighlightName, Range[]>>) {
  const m = byView.get(view) ?? new Map<HighlightName, Range[]>();
  byView.set(view, m);
  for (const name of Object.values(H)) {
    m.set(name, ranges[name] ?? []);
    flush(name);
  }
}

export function clearPaint(view: string) {
  byView.delete(view);
  for (const name of Object.values(H)) flush(name);
}
