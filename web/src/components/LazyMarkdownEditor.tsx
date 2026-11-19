/**
 * The Markdown editor (CodeMirror 6, pages/docs/MarkdownEditor.tsx), loaded only when a page
 * shows it (PLAN A14). Read views must not pull CodeMirror into their JavaScript: use this
 * wrapper instead of importing MarkdownEditor directly. Same props as MarkdownEditor.
 */
import { lazy, Suspense } from "react";
import type { MarkdownEditorProps } from "@/pages/docs/MarkdownEditor";
import { Spinner } from "./Spinner";

const Editor = lazy(() => import("@/pages/docs/MarkdownEditor").then((m) => ({ default: m.MarkdownEditor })));

export function EditorFallback({ minHeight = "12rem" }: { minHeight?: string }) {
  return (
    <div className="flex items-center justify-center rounded-lg border border-line bg-surface" style={{ minHeight }}>
      <Spinner label="Loading the editor" />
    </div>
  );
}

export function LazyMarkdownEditor(props: MarkdownEditorProps) {
  return (
    <Suspense fallback={<EditorFallback minHeight={props.minHeight} />}>
      <Editor {...props} />
    </Suspense>
  );
}
