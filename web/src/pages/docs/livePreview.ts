/**
 * Live preview for the CodeMirror Markdown editor (SPEC-V2 S.0.8, like Obsidian): headings,
 * bold, italics, code, links, task boxes and images are shown formatted; the Markdown syntax is
 * shown only on the line(s) with the cursor, so it can still be edited.
 */
import { syntaxTree } from "@codemirror/language";
import { RangeSetBuilder, type EditorState, type Range } from "@codemirror/state";
import { Decoration, EditorView, ViewPlugin, WidgetType, type DecorationSet, type ViewUpdate } from "@codemirror/view";

export type LivePreviewOptions = {
  /** URL of an image source (e.g. attachments of the project) */
  imageUrl?: (src: string) => string | null;
};

class CheckboxWidget extends WidgetType {
  constructor(
    readonly checked: boolean,
    readonly pos: number,
  ) {
    super();
  }
  eq(other: CheckboxWidget) {
    return other.checked === this.checked && other.pos === this.pos;
  }
  toDOM(view: EditorView) {
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = this.checked;
    box.className = "cm-lp-task";
    box.setAttribute("aria-label", this.checked ? "Done" : "Not done");
    box.addEventListener("mousedown", (e) => e.preventDefault());
    box.addEventListener("click", (e) => {
      e.preventDefault();
      const ch = view.state.sliceDoc(this.pos + 1, this.pos + 2);
      view.dispatch({ changes: { from: this.pos + 1, to: this.pos + 2, insert: ch === " " ? "x" : " " } });
    });
    return box;
  }
  ignoreEvent() {
    return false;
  }
}

class ImageWidget extends WidgetType {
  constructor(
    readonly src: string,
    readonly alt: string,
  ) {
    super();
  }
  eq(other: ImageWidget) {
    return other.src === this.src && other.alt === this.alt;
  }
  toDOM() {
    const wrap = document.createElement("span");
    wrap.className = "cm-lp-image";
    const img = document.createElement("img");
    img.src = this.src;
    img.alt = this.alt;
    img.loading = "lazy";
    wrap.appendChild(img);
    return wrap;
  }
}

class BulletWidget extends WidgetType {
  eq() {
    return true;
  }
  toDOM() {
    const s = document.createElement("span");
    s.className = "cm-lp-bullet";
    s.textContent = "•";
    return s;
  }
}

class RuleWidget extends WidgetType {
  eq() {
    return true;
  }
  toDOM() {
    const s = document.createElement("span");
    s.className = "cm-lp-hr";
    return s;
  }
}

const hide = Decoration.replace({});
const lineClass = (cls: string) => Decoration.line({ class: cls });
const markClass = (cls: string) => Decoration.mark({ class: cls });

function activeLines(state: EditorState): Set<number> {
  const out = new Set<number>();
  for (const r of state.selection.ranges) {
    const a = state.doc.lineAt(r.from).number;
    const b = state.doc.lineAt(r.to).number;
    for (let n = a; n <= b; n++) out.add(n);
  }
  return out;
}

function build(view: EditorView, opts: LivePreviewOptions): DecorationSet {
  const { state } = view;
  const active = activeLines(state);
  const decos: Range<Decoration>[] = [];
  const onActive = (from: number, to: number) => {
    const a = state.doc.lineAt(from).number;
    const b = state.doc.lineAt(to).number;
    for (let n = a; n <= b; n++) if (active.has(n)) return true;
    return false;
  };
  for (const { from, to } of view.visibleRanges) {
    syntaxTree(state).iterate({
      from,
      to,
      enter: (node) => {
        const name = node.name;
        const m = /^ATXHeading(\d)$/.exec(name) ?? /^SetextHeading(\d)$/.exec(name);
        if (m) {
          decos.push(lineClass(`cm-lp-h${m[1]}`).range(state.doc.lineAt(node.from).from));
          return;
        }
        if (name === "FencedCode" || name === "CodeBlock") {
          for (let pos = node.from; pos <= node.to; ) {
            const line = state.doc.lineAt(pos);
            decos.push(lineClass("cm-lp-codeblock").range(line.from));
            pos = line.to + 1;
          }
          return false;
        }
        if (name === "Blockquote") {
          for (let pos = node.from; pos <= node.to; ) {
            const line = state.doc.lineAt(pos);
            decos.push(lineClass("cm-lp-quote").range(line.from));
            pos = line.to + 1;
          }
          return;
        }
        if (name === "HorizontalRule" && !onActive(node.from, node.to)) {
          decos.push(Decoration.replace({ widget: new RuleWidget() }).range(node.from, node.to));
          return false;
        }
        const parent = node.node.parent;
        const pf = parent?.from ?? node.from;
        const pt = parent?.to ?? node.to;
        if (name === "HeaderMark") {
          if (!onActive(node.from, node.to)) {
            const after = state.sliceDoc(node.to, node.to + 1) === " " ? node.to + 1 : node.to;
            if (parent?.name.startsWith("ATXHeading") && node.from === pf) decos.push(hide.range(node.from, after));
            else if (node.from > pf) decos.push(hide.range(node.from, node.to));
          }
          return;
        }
        if (name === "EmphasisMark" || name === "StrikethroughMark" || (name === "CodeMark" && parent?.name === "InlineCode")) {
          if (!onActive(pf, pt)) decos.push(hide.range(node.from, node.to));
          return;
        }
        if (name === "StrongEmphasis") decos.push(markClass("cm-lp-strong").range(node.from, node.to));
        else if (name === "Emphasis") decos.push(markClass("cm-lp-em").range(node.from, node.to));
        else if (name === "Strikethrough") decos.push(markClass("cm-lp-strike").range(node.from, node.to));
        else if (name === "InlineCode") decos.push(markClass("cm-lp-code").range(node.from, node.to));
        if (name === "Link") {
          const isActive = onActive(node.from, node.to);
          // [[wikilink]]: Markdown sees a link "[...]" inside brackets
          if (state.sliceDoc(node.from - 1, node.from) === "[" && state.sliceDoc(node.to, node.to + 1) === "]") {
            decos.push(markClass("cm-lp-link").range(node.from + 1, node.to - 1));
            if (!isActive) {
              // [[target|label]] shows only the label
              const bar = state.sliceDoc(node.from + 1, node.to - 1).indexOf("|");
              decos.push(hide.range(node.from - 1, bar >= 0 ? node.from + 2 + bar : node.from + 1));
              decos.push(hide.range(node.to - 1, node.to + 1));
            }
            return false;
          }
          if (!state.sliceDoc(node.from, node.to).includes("](")) {
            decos.push(markClass("cm-lp-link").range(node.from, node.to));
            return false;
          }
          decos.push(markClass("cm-lp-link").range(node.from, node.to));
          if (!isActive) {
            const cur = node.node.cursor();
            if (cur.firstChild()) {
              do {
                if (cur.name === "LinkMark" || cur.name === "URL" || cur.name === "LinkTitle" || cur.name === "LinkLabel") {
                  // keep the text between the first [ and ]
                  const t = state.sliceDoc(cur.from, cur.to);
                  if (cur.name === "LinkMark" && t === "[" && cur.from === node.from) decos.push(hide.range(cur.from, cur.to));
                  else if (cur.from > node.from) {
                    decos.push(hide.range(cur.from, node.to));
                    break;
                  }
                }
              } while (cur.nextSibling());
            }
          }
          return false;
        }
        if (name === "Image") {
          if (!onActive(node.from, node.to)) {
            const text = state.sliceDoc(node.from, node.to);
            const im = /^!\[([^\]]*)\]\(\s*<?([^)\s>]+)>?/.exec(text);
            const src = im ? (opts.imageUrl?.(im[2]) ?? (/^https?:\/\//.test(im[2]) || im[2].startsWith("/") ? im[2] : null)) : null;
            if (src) decos.push(Decoration.replace({ widget: new ImageWidget(src, im?.[1] ?? "") }).range(node.from, node.to));
          }
          return false;
        }
        if (name === "TaskMarker") {
          if (!onActive(node.from, node.to)) {
            const checked = /x/i.test(state.sliceDoc(node.from, node.to));
            decos.push(Decoration.replace({ widget: new CheckboxWidget(checked, node.from) }).range(node.from, node.to));
          }
          return;
        }
        if (name === "ListMark") {
          const t = state.sliceDoc(node.from, node.to);
          const isTask = state.sliceDoc(node.to, node.to + 4).trimStart().startsWith("[");
          if ((t === "-" || t === "*" || t === "+") && !onActive(node.from, node.to)) {
            if (isTask) decos.push(hide.range(node.from, Math.min(node.to + 1, state.doc.length)));
            else decos.push(Decoration.replace({ widget: new BulletWidget() }).range(node.from, node.to));
          }
          return;
        }
        if (name === "QuoteMark" && !onActive(node.from, node.to)) {
          decos.push(markClass("cm-lp-dim").range(node.from, node.to));
          return;
        }
      },
    });
  }
  // RangeSetBuilder needs sorted ranges; replace and line decorations may share a start.
  decos.sort((a, b) => a.from - b.from || a.value.startSide - b.value.startSide);
  const builder = new RangeSetBuilder<Decoration>();
  let lastTo = -1;
  for (const d of decos) {
    const isReplace = d.from !== d.to && (d.value as Decoration & { point?: boolean }).point;
    if (isReplace && d.from < lastTo) continue; // overlapping replaces: keep the first
    builder.add(d.from, d.to, d.value);
    if (isReplace) lastTo = d.to;
  }
  return builder.finish();
}

export function livePreview(opts: LivePreviewOptions = {}) {
  const plugin = ViewPlugin.fromClass(
    class {
      decorations: DecorationSet;
      constructor(view: EditorView) {
        this.decorations = build(view, opts);
      }
      update(u: ViewUpdate) {
        if (u.docChanged || u.viewportChanged || u.selectionSet || syntaxTree(u.startState) !== syntaxTree(u.state)) {
          this.decorations = build(u.view, opts);
        }
      }
    },
    { decorations: (v) => v.decorations },
  );
  const theme = EditorView.baseTheme({
    ".cm-lp-h1": { fontSize: "1.6em", fontWeight: "700", lineHeight: "1.3" },
    ".cm-lp-h2": { fontSize: "1.35em", fontWeight: "700", lineHeight: "1.35" },
    ".cm-lp-h3": { fontSize: "1.15em", fontWeight: "650" },
    ".cm-lp-h4, .cm-lp-h5, .cm-lp-h6": { fontWeight: "650" },
    ".cm-lp-strong": { fontWeight: "700" },
    ".cm-lp-em": { fontStyle: "italic" },
    ".cm-lp-strike": { textDecoration: "line-through" },
    ".cm-lp-code": { fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace", backgroundColor: "var(--c-subtle)", borderRadius: "4px", padding: "0 2px" },
    ".cm-lp-link": { color: "var(--c-accent)", textDecoration: "underline", textDecorationColor: "color-mix(in srgb, var(--c-accent) 40%, transparent)" },
    ".cm-lp-quote": { borderLeft: "3px solid var(--c-line-strong)", paddingLeft: "10px !important", color: "var(--c-muted)" },
    ".cm-lp-codeblock": { fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace", backgroundColor: "var(--c-subtle)", fontSize: "0.92em" },
    ".cm-lp-dim": { color: "var(--c-muted)" },
    ".cm-lp-bullet": { color: "var(--c-muted)", padding: "0 0.15em" },
    ".cm-lp-task": { margin: "0 0.35em 0 0", verticalAlign: "middle", cursor: "pointer", accentColor: "var(--c-accent)" },
    ".cm-lp-image img": { maxWidth: "100%", maxHeight: "20rem", borderRadius: "6px", border: "1px solid var(--c-line)", display: "block", margin: "4px 0" },
    ".cm-lp-hr": { display: "inline-block", width: "100%", borderTop: "1px solid var(--c-line-strong)", verticalAlign: "middle" },
  });
  return [plugin, theme];
}
