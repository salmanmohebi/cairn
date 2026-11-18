/**
 * CodeMirror 6 Markdown editor used by docs and meetings.
 * - colors follow the app theme tokens (light and dark)
 * - [[ opens autocomplete for doc titles and typed links ([[issue:…]], [[run:…]], …)
 * - Ctrl/⌘+S calls onSave
 */
import { autocompletion, type Completion, type CompletionContext, type CompletionResult } from "@codemirror/autocomplete";
import { markdown, markdownLanguage } from "@codemirror/lang-markdown";
import { HighlightStyle, syntaxHighlighting } from "@codemirror/language";
import { tags as t } from "@lezer/highlight";
import CodeMirror, { EditorView, keymap, Prec } from "@uiw/react-codemirror";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/api/client";
import type { Page, SearchHit } from "@/api/core";
import type { DocListItem } from "@/api/docs";
import { livePreview as livePreviewExt } from "./livePreview";

/** True while <html> has the `dark` class (follows the theme toggle). */
export function useIsDark(): boolean {
  const [dark, setDark] = useState(() => typeof document !== "undefined" && document.documentElement.classList.contains("dark"));
  useEffect(() => {
    const el = document.documentElement;
    const obs = new MutationObserver(() => setDark(el.classList.contains("dark")));
    obs.observe(el, { attributes: true, attributeFilter: ["class"] });
    return () => obs.disconnect();
  }, []);
  return dark;
}

const MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace";

const highlight = HighlightStyle.define([
  { tag: t.heading1, fontWeight: "700", fontSize: "1.2em" },
  { tag: t.heading2, fontWeight: "700", fontSize: "1.1em" },
  { tag: [t.heading3, t.heading4, t.heading5, t.heading6], fontWeight: "700" },
  { tag: t.strong, fontWeight: "700" },
  { tag: t.emphasis, fontStyle: "italic" },
  { tag: t.strikethrough, textDecoration: "line-through" },
  { tag: [t.link, t.url], color: "var(--c-accent)" },
  { tag: t.monospace, fontFamily: MONO, color: "var(--c-violet)" },
  { tag: t.quote, color: "var(--c-muted)", fontStyle: "italic" },
  { tag: [t.processingInstruction, t.meta, t.contentSeparator, t.labelName], color: "var(--c-muted)" },
]);

function themeFor(dark: boolean) {
  return EditorView.theme(
    {
      "&": { backgroundColor: "var(--c-surface)", color: "var(--c-fg)", fontSize: "14px" },
      "&.cm-focused": { outline: "none" },
      ".cm-scroller": { fontFamily: MONO, lineHeight: "1.65" },
      ".cm-content": { caretColor: "var(--c-accent)", padding: "12px 0" },
      ".cm-line": { padding: "0 14px" },
      ".cm-cursor, .cm-dropCursor": { borderLeftColor: "var(--c-accent)" },
      "&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground, ::selection": {
        backgroundColor: "color-mix(in srgb, var(--c-accent) 22%, transparent) !important",
      },
      ".cm-activeLine": { backgroundColor: "color-mix(in srgb, var(--c-subtle) 70%, transparent)" },
      ".cm-gutters": { backgroundColor: "var(--c-surface)", color: "var(--c-muted)", border: "none" },
      ".cm-placeholder": { color: "var(--c-muted)" },
      ".cm-tooltip": { backgroundColor: "var(--c-surface)", color: "var(--c-fg)", border: "1px solid var(--c-line)", borderRadius: "8px", overflow: "hidden" },
      ".cm-tooltip-autocomplete > ul > li": { padding: "4px 10px !important" },
      ".cm-tooltip-autocomplete > ul > li[aria-selected]": { backgroundColor: "var(--c-accent-soft)", color: "var(--c-fg)" },
      ".cm-completionDetail": { color: "var(--c-muted)", fontStyle: "normal", marginLeft: "0.75em" },
      ".cm-panels": { backgroundColor: "var(--c-subtle)", color: "var(--c-fg)" },
      ".cm-searchMatch": { backgroundColor: "var(--c-warn-soft)" },
    },
    { dark },
  );
}

const TYPED_PREFIXES: { type: string; info: string }[] = [
  { type: "issue", info: "Data or code issue" },
  { type: "task", info: "Task" },
  { type: "decision", info: "Decision" },
  { type: "run", info: "Run (by name)" },
  { type: "dataset", info: "Dataset (by slug)" },
  { type: "paper", info: "Paper" },
  { type: "result", info: "Result" },
  { type: "idea", info: "Idea" },
  { type: "step", info: "Step" },
  { type: "meeting", info: "Meeting" },
  { type: "discussion", info: "Discussion" },
];
const SEARCH_TYPE: Record<string, string> = { result: "finding", discussion: "thread" };
const NUMBERED = new Set(["issue", "task", "decision", "idea", "thread"]);

/** The key to write after "type:" for a search hit: number for numbered types, else title/id. */
function keyFor(type: string, hit: SearchHit): string {
  if (NUMBERED.has(SEARCH_TYPE[type] ?? type)) {
    const m = /^[#A-Z]?(\d+)\b/.exec(hit.title);
    if (m) return m[1];
  }
  if (type === "run" && hit.title && !/[\]|]/.test(hit.title)) return hit.title;
  return hit.id;
}

function wikilinkSource(projectSlug: string) {
  return async (ctx: CompletionContext): Promise<CompletionResult | null> => {
    const m = ctx.matchBefore(/\[\[[^[\]\n|]*$/);
    if (!m) return null;
    const inner = m.text.slice(2);
    const from = m.from + 2;
    const closed = ctx.state.sliceDoc(ctx.pos, ctx.pos + 2) === "]]";
    const end = closed ? "" : "]]";
    const to = ctx.pos;
    const typed = /^([a-z]+):(.*)$/.exec(inner);
    try {
      if (typed) {
        const [, type, q] = typed;
        if (!q.trim()) return { from, to, options: [], filter: false };
        const res = await api.get<Page<SearchHit>>(`/projects/${projectSlug}/search`, { q, types: SEARCH_TYPE[type] ?? type, limit: 12 });
        if (ctx.aborted) return null;
        const options: Completion[] = res.items.map((h) => ({
          label: `${type}:${keyFor(type, h)}`,
          detail: h.title,
          apply: `${type}:${keyFor(type, h)}${end}`,
          type: "variable",
        }));
        return { from, to, options, filter: false };
      }
      const docs = await api.get<Page<DocListItem>>(`/projects/${projectSlug}/docs`, { q: inner || undefined, limit: 12, sort: "updated" });
      if (ctx.aborted) return null;
      const options: Completion[] = [
        ...docs.items.map((d) => ({ label: d.title, detail: "doc", apply: `${d.title}${end}`, type: "text", boost: 1 })),
        ...TYPED_PREFIXES.filter((p) => !inner || p.type.startsWith(inner.toLowerCase())).map((p) => ({
          label: `${p.type}:`,
          detail: p.info,
          apply: `${p.type}:`,
          type: "keyword",
        })),
      ];
      return { from, to, options, filter: false };
    } catch {
      return null;
    }
  };
}

export type MarkdownEditorProps = {
  value: string;
  onChange: (value: string) => void;
  projectSlug: string;
  placeholder?: string;
  minHeight?: string;
  maxHeight?: string;
  onSave?: () => void;
  autoFocus?: boolean;
  ariaLabel?: string;
  className?: string;
  /** show Markdown formatted, syntax only on the cursor line (like Obsidian's live preview) */
  livePreview?: boolean;
};

const ATTACHMENT_SRC = /^(?:attachment:|(?:\.\.\/)*attachments\/)([0-9A-Za-z]{20,32})(?:[-./][^/]*)?$/;

export function MarkdownEditor({ value, onChange, projectSlug, placeholder, minHeight = "24rem", maxHeight, onSave, autoFocus, ariaLabel = "Markdown editor", className, livePreview }: MarkdownEditorProps) {
  const dark = useIsDark();
  const saveRef = useRef(onSave);
  saveRef.current = onSave;
  const extensions = useMemo(
    () => [
      markdown({ base: markdownLanguage }),
      EditorView.lineWrapping,
      syntaxHighlighting(highlight),
      autocompletion({ override: [wikilinkSource(projectSlug)], activateOnTyping: true }),
      EditorView.contentAttributes.of({ "aria-label": ariaLabel }),
      ...(livePreview
        ? livePreviewExt({
            imageUrl: (src) => {
              const m = ATTACHMENT_SRC.exec(src);
              return m ? `/api/projects/${projectSlug}/attachments/${m[1]}/download` : null;
            },
          })
        : []),
      Prec.high(
        keymap.of([
          {
            key: "Mod-s",
            preventDefault: true,
            run: () => {
              saveRef.current?.();
              return true;
            },
          },
        ]),
      ),
    ],
    [projectSlug, ariaLabel, livePreview],
  );
  const theme = useMemo(() => themeFor(dark), [dark]);
  return (
    <div className={className}>
      <CodeMirror
        value={value}
        onChange={onChange}
        extensions={extensions}
        theme={theme}
        placeholder={placeholder}
        autoFocus={autoFocus}
        minHeight={minHeight}
        maxHeight={maxHeight}
        basicSetup={{ lineNumbers: false, foldGutter: false, highlightActiveLineGutter: false, autocompletion: false }}
      />
    </div>
  );
}
