/**
 * Anchored comments on the *rendered* text: turn a selection into {quote, prefix, suffix,
 * heading_path}, find it again later (exact, then fuzzy after edits), and highlight it with the
 * CSS Custom Highlight API (no DOM changes, so React keeps full control of the Markdown).
 */
export type Anchor = { quote: string; prefix: string; suffix: string; heading_path?: string[] | null; field?: string | null };

const CONTEXT = 32;

export type TextIndex = { text: string; nodes: { node: Text; start: number }[] };

/** Text nodes inside these elements are not part of the readable text (heading "#" links, KaTeX MathML). */
// live numbers (D5) are not part of the Markdown source: comment anchors skip them
const SKIP_SELECTOR = ".docview-noprint, .docview-live, .katex-mathml, [aria-hidden='true']";

/** All readable text of `root`, plus where each text node starts in it. */
export function indexText(root: HTMLElement): TextIndex {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: (n) => (n.parentElement?.closest(SKIP_SELECTOR) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
  });
  const nodes: TextIndex["nodes"] = [];
  let text = "";
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const t = n as Text;
    nodes.push({ node: t, start: text.length });
    text += t.data;
  }
  return { text, nodes };
}

/** Position of (container, offset) in the indexed text. */
function offsetIn(index: TextIndex, container: Node, offset: number): number | null {
  if (container.nodeType === Node.TEXT_NODE) {
    const hit = index.nodes.find((n) => n.node === container);
    if (hit) return hit.start + Math.min(offset, hit.node.data.length);
  }
  // an element boundary: the first indexed text node after it
  const r = document.createRange();
  try {
    r.setStart(container, offset);
  } catch {
    return null;
  }
  for (const n of index.nodes) {
    if (r.comparePoint(n.node, 0) >= 0) return n.start;
  }
  return index.text.length;
}

/** Headings (h1-h4) above a node, outermost first, as plain text. */
export function headingPathFor(root: HTMLElement, node: Node): string[] {
  const heads = Array.from(root.querySelectorAll<HTMLElement>("h1, h2, h3, h4, h5, h6"));
  const stack: [number, string][] = [];
  for (const h of heads) {
    const pos = h.compareDocumentPosition(node);
    if (!(pos & Node.DOCUMENT_POSITION_FOLLOWING) && !(pos & Node.DOCUMENT_POSITION_CONTAINED_BY)) break;
    const level = Number(h.tagName[1]);
    while (stack.length && stack[stack.length - 1][0] >= level) stack.pop();
    stack.push([level, headingText(h)]);
  }
  return stack.map(([, t]) => t);
}

export function headingText(h: HTMLElement): string {
  const clone = h.cloneNode(true) as HTMLElement;
  clone.querySelectorAll(SKIP_SELECTOR).forEach((e) => e.remove());
  return (clone.textContent ?? "").split(/\s+/).filter(Boolean).join(" ");
}

/** The anchor of the current selection inside `root`, or null. */
export function anchorFromSelection(root: HTMLElement): { anchor: Anchor; rect: DOMRect } | null {
  const sel = window.getSelection();
  if (!sel || sel.rangeCount === 0 || sel.isCollapsed) return null;
  const range = sel.getRangeAt(0);
  if (!root.contains(range.commonAncestorContainer)) return null;
  const idx = indexText(root);
  let start = offsetIn(idx, range.startContainer, range.startOffset);
  let end = offsetIn(idx, range.endContainer, range.endOffset);
  if (start === null || end === null) return null;
  const { text } = idx;
  while (start < end && /\s/.test(text[start])) start++;
  while (end > start && /\s/.test(text[end - 1])) end--;
  if (end - start < 1) return null;
  if (end - start > 2000) end = start + 2000;
  const heads = headingPathFor(root, range.startContainer);
  return {
    anchor: {
      quote: text.slice(start, end),
      prefix: text.slice(Math.max(0, start - CONTEXT), start),
      suffix: text.slice(end, end + CONTEXT),
      ...(heads.length ? { heading_path: heads.slice(0, 8) } : {}),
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

/** Dice similarity of character bigrams (0..1). */
export function similarity(a: string, b: string): number {
  const x = a.toLowerCase().replace(/\s+/g, " ");
  const y = b.toLowerCase().replace(/\s+/g, " ");
  if (x === y) return 1;
  if (x.length < 2 || y.length < 2) return 0;
  const grams = new Map<string, number>();
  for (let i = 0; i < x.length - 1; i++) {
    const g = x.slice(i, i + 2);
    grams.set(g, (grams.get(g) ?? 0) + 1);
  }
  let hits = 0;
  for (let i = 0; i < y.length - 1; i++) {
    const g = y.slice(i, i + 2);
    const c = grams.get(g) ?? 0;
    if (c > 0) {
      grams.set(g, c - 1);
      hits++;
    }
  }
  return (2 * hits) / (x.length - 1 + (y.length - 1));
}

export type AnchorHit = { start: number; end: number; exact: boolean };

/** Where the anchor is in `text`. Exact first (prefix/suffix pick between repeats), then
 * white-space/case-insensitive, then fuzzy: by the context around it, or by a similar window. */
export function findAnchor(text: string, anchor: Anchor): AnchorHit | null {
  const q = anchor.quote;
  if (!q) return null;
  const prefix = anchor.prefix ?? "";
  const suffix = anchor.suffix ?? "";
  const scoreAt = (i: number, len: number) =>
    commonSuffix(text.slice(Math.max(0, i - prefix.length), i), prefix) + commonPrefix(text.slice(i + len, i + len + suffix.length), suffix);

  // 1. exact
  let best: AnchorHit | null = null;
  let bestScore = -1;
  for (let i = text.indexOf(q); i !== -1; i = text.indexOf(q, i + 1)) {
    const s = scoreAt(i, q.length);
    if (s > bestScore) {
      bestScore = s;
      best = { start: i, end: i + q.length, exact: true };
    }
  }
  if (best) return best;

  // 2. white space and case
  const words = q.trim().split(/\s+/).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  if (words.length && words.join("").length <= 1500) {
    const re = new RegExp(words.join("\\s+"), "gi");
    for (const m of text.matchAll(re)) {
      const i = m.index ?? 0;
      const s = scoreAt(i, m[0].length);
      if (s > bestScore) {
        bestScore = s;
        best = { start: i, end: i + m[0].length, exact: false };
      }
    }
    if (best) return best;
  }

  // 3. the context is still there: the text between prefix and suffix is the new quote
  const pre = prefix.slice(-20);
  const suf = suffix.slice(0, 20);
  if (pre.trim().length >= 4 && suf.trim().length >= 4) {
    for (let i = text.indexOf(pre); i !== -1; i = text.indexOf(pre, i + 1)) {
      const from = i + pre.length;
      const j = text.indexOf(suf, from);
      if (j === -1) break;
      const between = text.slice(from, j);
      if (between.trim() && between.length <= q.length * 2 + 40 && similarity(between, q) >= 0.5) {
        let s0 = from;
        let e0 = j;
        while (s0 < e0 && /\s/.test(text[s0])) s0++;
        while (e0 > s0 && /\s/.test(text[e0 - 1])) e0--;
        return { start: s0, end: e0, exact: false };
      }
    }
  }

  // 4. a similar window that starts or ends like the quote
  if (q.length >= 12 && q.length <= 400) {
    const head = q.slice(0, 8);
    const tail = q.slice(-8);
    let win: AnchorHit | null = null;
    let winSim = 0.72;
    const tryAt = (start: number) => {
      if (start < 0) return;
      for (const len of [q.length, Math.round(q.length * 0.9), Math.round(q.length * 1.1)]) {
        const cand = text.slice(start, start + len);
        const sim = similarity(cand, q);
        if (sim > winSim) {
          winSim = sim;
          win = { start, end: start + cand.length, exact: false };
        }
      }
    };
    for (let i = text.indexOf(head); i !== -1; i = text.indexOf(head, i + 1)) tryAt(i);
    for (let i = text.indexOf(tail); i !== -1; i = text.indexOf(tail, i + 1)) tryAt(i + tail.length - q.length);
    if (win) return win;
  }
  return null;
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

/** The text position under a point, as a (node, offset) pair. */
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

/** A "link to here" URL: the nearest heading id + a text fragment (#id:~:text=…). */
export function linkToHere(root: HTMLElement, anchor: Anchor, node: Node | null): string {
  let id = "";
  if (node) {
    const heads = Array.from(root.querySelectorAll<HTMLElement>("h1[id], h2[id], h3[id], h4[id], h5[id], h6[id]"));
    for (const h of heads) {
      const pos = h.compareDocumentPosition(node);
      if (pos & Node.DOCUMENT_POSITION_FOLLOWING || pos & Node.DOCUMENT_POSITION_CONTAINED_BY) id = h.id;
      else break;
    }
  }
  const enc = (s: string) => encodeURIComponent(s).replace(/-/g, "%2D").replace(/,/g, "%2C").replace(/&/g, "%26");
  const words = anchor.quote.split(/\s+/).filter(Boolean);
  const frag = words.length > 10 ? `${enc(words.slice(0, 5).join(" "))},${enc(words.slice(-5).join(" "))}` : enc(words.join(" "));
  const { origin, pathname, search } = window.location;
  return `${origin}${pathname}${search}#${id}:~:text=${frag}`;
}
