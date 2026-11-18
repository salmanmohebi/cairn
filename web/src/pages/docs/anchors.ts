/**
 * Anchored comments: turn a text selection in the rendered doc into {quote, prefix, suffix},
 * find it again later, and highlight it with the CSS Custom Highlight API (no DOM changes,
 * so React keeps full control of the rendered Markdown).
 */
import type { Anchor } from "@/api/docs";

const CONTEXT = 32;

type TextIndex = { text: string; nodes: { node: Text; start: number }[] };

/** All text of `root`, plus where each text node starts in it. */
export function indexText(root: HTMLElement): TextIndex {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const nodes: TextIndex["nodes"] = [];
  let text = "";
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const t = n as Text;
    nodes.push({ node: t, start: text.length });
    text += t.data;
  }
  return { text, nodes };
}

function offsetOf(root: HTMLElement, container: Node, offset: number): number {
  const r = document.createRange();
  r.setStart(root, 0);
  r.setEnd(container, offset);
  return r.toString().length;
}

/** The anchor of the current selection inside `root`, or null. */
export function anchorFromSelection(root: HTMLElement): { anchor: Anchor; rect: DOMRect } | null {
  const sel = window.getSelection();
  if (!sel || sel.rangeCount === 0 || sel.isCollapsed) return null;
  const range = sel.getRangeAt(0);
  if (!root.contains(range.commonAncestorContainer)) return null;
  const { text } = indexText(root);
  let start = offsetOf(root, range.startContainer, range.startOffset);
  let end = offsetOf(root, range.endContainer, range.endOffset);
  while (start < end && /\s/.test(text[start])) start++;
  while (end > start && /\s/.test(text[end - 1])) end--;
  if (end - start < 1) return null;
  if (end - start > 2000) end = start + 2000;
  return {
    anchor: {
      quote: text.slice(start, end),
      prefix: text.slice(Math.max(0, start - CONTEXT), start),
      suffix: text.slice(end, end + CONTEXT),
    },
    rect: range.getBoundingClientRect(),
  };
}

function commonSuffix(a: string, b: string): number {
  let n = 0;
  while (n < a.length && n < b.length && a[a.length - 1 - n] === b[b.length - 1 - n]) n++;
  return n;
}

function commonPrefix(a: string, b: string): number {
  let n = 0;
  while (n < a.length && n < b.length && a[n] === b[n]) n++;
  return n;
}

/** Where the anchor is in `text` ([start, end)), using prefix/suffix to pick between repeats. */
export function findAnchor(text: string, anchor: Anchor): [number, number] | null {
  const q = anchor.quote;
  if (!q) return null;
  let best: [number, number] | null = null;
  let bestScore = -1;
  for (let i = text.indexOf(q); i !== -1; i = text.indexOf(q, i + 1)) {
    const score =
      commonSuffix(text.slice(Math.max(0, i - anchor.prefix.length), i), anchor.prefix) +
      commonPrefix(text.slice(i + q.length, i + q.length + anchor.suffix.length), anchor.suffix);
    if (score > bestScore) {
      bestScore = score;
      best = [i, i + q.length];
    }
  }
  return best;
}

export function rangeFor(index: TextIndex, start: number, end: number): Range | null {
  const { nodes } = index;
  const locate = (pos: number, preferNext: boolean) => {
    for (let k = 0; k < nodes.length; k++) {
      const n = nodes[k];
      const len = n.node.data.length;
      if (pos < n.start + len || (!preferNext && pos === n.start + len)) return { node: n.node, offset: pos - n.start };
    }
    const last = nodes[nodes.length - 1];
    return last ? { node: last.node, offset: last.node.data.length } : null;
  };
  const s = locate(start, true);
  const e = locate(end, false);
  if (!s || !e) return null;
  const r = document.createRange();
  r.setStart(s.node, s.offset);
  r.setEnd(e.node, e.offset);
  return r;
}

export function highlightsSupported(): boolean {
  return typeof CSS !== "undefined" && "highlights" in CSS && typeof Highlight !== "undefined";
}

/** Set (or clear, with no ranges) a named highlight. */
export function setHighlight(name: string, ranges: Range[]) {
  if (!highlightsSupported()) return;
  if (ranges.length === 0) CSS.highlights.delete(name);
  else CSS.highlights.set(name, new Highlight(...ranges));
}

/** The text position under a click, as a (node, offset) pair. */
export function caretAt(x: number, y: number): { node: Node; offset: number } | null {
  const doc = document as Document & { caretRangeFromPoint?: (x: number, y: number) => Range | null };
  if (typeof doc.caretPositionFromPoint === "function") {
    const p = doc.caretPositionFromPoint(x, y);
    return p ? { node: p.offsetNode, offset: p.offset } : null;
  }
  if (typeof doc.caretRangeFromPoint === "function") {
    const r = doc.caretRangeFromPoint(x, y);
    return r ? { node: r.startContainer, offset: r.startOffset } : null;
  }
  return null;
}
