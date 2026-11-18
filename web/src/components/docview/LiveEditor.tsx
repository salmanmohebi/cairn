/**
 * In-place editor of the document view: CodeMirror 6 with live preview (Markdown is shown
 * formatted; syntax only on the cursor line). Save calls the caller's onEdit (which does the
 * write with its own concurrency check). "Source mode" opens the caller's full editor.
 */
import { Code2, Save, X } from "lucide-react";
import { useEffect, useState } from "react";
import { errorMessage } from "@/api/client";
import { MarkdownEditor } from "@/pages/docs/MarkdownEditor";
import { Button } from "../Button";

export type LiveEditorProps = {
  projectSlug: string;
  initial: string;
  onSave: (markdown: string) => void | Promise<unknown>;
  onClose: () => void;
  onSourceMode?: () => void;
};

export function LiveEditor({ projectSlug, initial, onSave, onClose, onSourceMode }: LiveEditorProps) {
  const [text, setText] = useState(initial);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const dirty = text !== initial;

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const save = async () => {
    if (saving) return;
    if (!dirty) return onClose();
    setSaving(true);
    setError(null);
    try {
      await onSave(text);
      onClose();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };
  const cancel = () => {
    if (dirty && !window.confirm("Leave without saving? Your changes will be lost.")) return;
    onClose();
  };

  return (
    <div className="docview-live space-y-2">
      <div className="docview-noprint sticky top-14 z-20 flex flex-wrap items-center gap-2 rounded-lg border border-line bg-surface/95 px-2.5 py-1.5 shadow-sm backdrop-blur">
        <span className="text-xs font-medium text-muted">{dirty ? "Unsaved changes" : "Editing"}</span>
        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          {onSourceMode && (
            <Button size="sm" variant="ghost" icon={<Code2 size={14} />} onClick={onSourceMode} title="The full editor with a side-by-side preview">
              Source mode
            </Button>
          )}
          <Button size="sm" variant="ghost" icon={<X size={14} />} onClick={cancel}>
            Cancel
          </Button>
          <Button size="sm" variant="primary" icon={<Save size={14} />} loading={saving} onClick={save}>
            Save
          </Button>
        </div>
      </div>
      {error && (
        <p role="alert" className="rounded-md border border-danger/30 bg-danger-soft px-3 py-2 text-sm text-danger">
          {error}
        </p>
      )}
      <MarkdownEditor
        value={text}
        onChange={setText}
        projectSlug={projectSlug}
        onSave={save}
        autoFocus
        livePreview
        minHeight="20rem"
        ariaLabel="Edit the document"
        placeholder="Write in Markdown…"
        className="overflow-hidden rounded-md"
      />
      <p className="docview-noprint text-xs text-muted">Markdown is shown as you type. Ctrl/⌘ + S saves. [[ links to other pages.</p>
    </div>
  );
}
