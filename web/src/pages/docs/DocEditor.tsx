/**
 * Full-width doc editor: CodeMirror + live preview, save with base_version, and a conflict
 * dialog (diff, combine both changes, overwrite, or take the saved version) on 409.
 */
import { AlertTriangle, ArrowLeft, Check, Columns2, Eye, GitMerge, PenLine, Save } from "lucide-react";
import { useCallback, useDeferredValue, useEffect, useMemo, useState } from "react";
import { errorMessage } from "@/api/client";
import { conflictOf, DOC_KINDS, useSaveDoc, type Doc, type DocConflict, type DocKind } from "@/api/docs";
import { actorName, Badge, Button, Input, Markdown, Modal, Select, TimeAgo } from "@/components";
import { hasConflictMarkers, merge3 } from "./diff";
import { MarkdownEditor } from "./MarkdownEditor";
import { ConfirmDialog, DiffView, KIND_LABELS, Segmented } from "./shared";

type Snapshot = { version: number; title: string; body: string; kind: DocKind };
type Draft = Snapshot & { at: number };
type View = "write" | "split" | "preview";

const draftKey = (id: string) => `cairn-doc-draft:${id}`;

function readDraft(id: string): Draft | null {
  try {
    const raw = localStorage.getItem(draftKey(id));
    return raw ? (JSON.parse(raw) as Draft) : null;
  } catch {
    return null;
  }
}
function writeDraft(id: string, d: Draft | null) {
  try {
    if (d) localStorage.setItem(draftKey(id), JSON.stringify(d));
    else localStorage.removeItem(draftKey(id));
  } catch {
    /* storage may be blocked */
  }
}

function useMediaQuery(q: string): boolean {
  const [match, setMatch] = useState(() => typeof window !== "undefined" && window.matchMedia(q).matches);
  useEffect(() => {
    const mq = window.matchMedia(q);
    const on = () => setMatch(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, [q]);
  return match;
}

export function DocEditor({ doc, projectSlug, onClose }: { doc: Doc; projectSlug: string; onClose: () => void }) {
  const [base, setBase] = useState<Snapshot>({ version: doc.version, title: doc.title, body: doc.body, kind: doc.kind });
  const [title, setTitle] = useState(doc.title);
  const [kind, setKind] = useState<DocKind>(doc.kind);
  const [body, setBody] = useState(doc.body);
  const [message, setMessage] = useState("");
  const wide = useMediaQuery("(min-width: 1024px)");
  const [view, setView] = useState<View>(wide ? "split" : "write");
  const [conflict, setConflict] = useState<DocConflict | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [savedAt, setSavedAt] = useState<number | null>(null);
  const [confirmLeave, setConfirmLeave] = useState(false);
  const [draft, setDraft] = useState<Draft | null>(() => {
    const d = readDraft(doc.id);
    return d && (d.body !== doc.body || d.title !== doc.title) ? d : null;
  });
  const save = useSaveDoc(projectSlug, doc.id);
  // Debounced: the preview (and its wikilink lookups) updates when typing pauses, not on every key,
  // so typing [[Method notes]] does not look up "M", "Me", "Met"...
  const preview = useDeferredValue(useDebounced(body, 400));
  const previewEl = useMemo(
    () => (preview.trim() ? <Markdown projectSlug={projectSlug}>{preview}</Markdown> : <p className="text-sm text-muted">Nothing to preview yet.</p>),
    [preview, projectSlug],
  );

  const dirty = title !== base.title || body !== base.body || kind !== base.kind;
  const markers = hasConflictMarkers(body);
  const effectiveView: View = !wide && view === "split" ? "write" : view;

  // Keep an unsaved draft in this browser, so a closed tab does not lose work.
  useEffect(() => {
    if (draft) return;
    if (!dirty) {
      writeDraft(doc.id, null);
      return;
    }
    const t = window.setTimeout(() => writeDraft(doc.id, { version: base.version, title, body, kind, at: Date.now() }), 800);
    return () => window.clearTimeout(t);
  }, [dirty, draft, doc.id, base.version, title, body, kind]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const doSave = useCallback(
    (baseVersion?: number, overrides?: Partial<Snapshot>) => {
      if (save.isPending) return;
      const next = { title: overrides?.title ?? title, body: overrides?.body ?? body, kind: overrides?.kind ?? kind };
      if (!next.title.trim()) return;
      save.mutate(
        { base_version: baseVersion ?? base.version, body: next.body, title: next.title.trim(), kind: next.kind, message: message.trim() },
        {
          onSuccess: (d) => {
            setBase({ version: d.version, title: d.title, body: d.body, kind: d.kind });
            setTitle(d.title);
            setBody(d.body);
            setKind(d.kind);
            setMessage("");
            setConflict(null);
            setNotice(null);
            setSavedAt(Date.now());
            writeDraft(doc.id, null);
          },
          onError: (err) => {
            const c = conflictOf(err);
            if (c) setConflict(c);
          },
        },
      );
    },
    [save, title, body, kind, base.version, message, doc.id],
  );

  // Ctrl/⌘+S anywhere on the page (the editor has its own binding too).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        if (dirty) doSave();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [dirty, doSave]);

  const leave = () => {
    if (dirty) setConfirmLeave(true);
    else onClose();
  };

  const status = save.isPending ? (
    <span className="text-muted">Saving…</span>
  ) : dirty ? (
    <span className="text-warn">Unsaved changes</span>
  ) : savedAt ? (
    <span className="inline-flex items-center gap-1 text-ok">
      <Check size={13} aria-hidden /> Saved as version {base.version}
    </span>
  ) : (
    <span className="text-muted">Version {base.version}</span>
  );

  return (
    <div className="space-y-4">
      <div className="sticky top-14 z-20 -mx-4 border-b border-line bg-bg/95 px-4 py-2.5 backdrop-blur sm:-mx-6 sm:px-6 lg:-mx-8 lg:px-8">
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="ghost" size="sm" icon={<ArrowLeft size={15} />} onClick={leave}>
            {dirty ? "Cancel" : "Done"}
          </Button>
          <span className="text-xs">{status}</span>
          <div className="ml-auto flex items-center gap-2">
            <Segmented<View>
              label="Editor view"
              value={effectiveView}
              onChange={setView}
              options={[
                { id: "write", label: <span className="inline-flex items-center gap-1"><PenLine size={13} aria-hidden /> Write</span> },
                { id: "split", label: <span className="inline-flex items-center gap-1"><Columns2 size={13} aria-hidden /> Split</span>, className: "hidden lg:inline-flex" },
                { id: "preview", label: <span className="inline-flex items-center gap-1"><Eye size={13} aria-hidden /> Preview</span> },
              ]}
            />
            <Button variant="primary" size="sm" icon={<Save size={14} />} loading={save.isPending} disabled={!dirty || !title.trim()} onClick={() => doSave()} title="Save (Ctrl/⌘+S)">
              Save
            </Button>
          </div>
        </div>
      </div>

      {draft && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-info/30 bg-info-soft px-3 py-2 text-sm">
          <span className="text-fg">
            You have unsaved changes from <TimeAgo date={new Date(draft.at)} /> in this browser.
          </span>
          <div className="ml-auto flex gap-2">
            <Button
              size="sm"
              variant="ghost"
              onClick={() => {
                writeDraft(doc.id, null);
                setDraft(null);
              }}
            >
              Discard
            </Button>
            <Button
              size="sm"
              onClick={() => {
                setTitle(draft.title);
                setBody(draft.body);
                setKind(draft.kind);
                // Saving checks against the version the draft started from.
                setBase((b) => ({ ...b, version: draft.version }));
                setDraft(null);
              }}
            >
              Restore
            </Button>
          </div>
        </div>
      )}

      {notice && (
        <div className="flex items-start gap-2 rounded-lg border border-accent/30 bg-accent-soft px-3 py-2 text-sm text-fg">
          <GitMerge size={15} className="mt-0.5 shrink-0 text-accent" aria-hidden />
          <span className="flex-1">{notice}</span>
          <button type="button" className="text-xs text-muted hover:text-fg" onClick={() => setNotice(null)}>
            Hide
          </button>
        </div>
      )}
      {markers && (
        <div className="flex items-start gap-2 rounded-lg border border-warn/30 bg-warn-soft px-3 py-2 text-sm text-fg">
          <AlertTriangle size={15} className="mt-0.5 shrink-0 text-warn" aria-hidden />
          <span>
            The text still has conflict marks (<code>&lt;&lt;&lt;&lt;&lt;&lt;&lt;</code>, <code>=======</code>, <code>&gt;&gt;&gt;&gt;&gt;&gt;&gt;</code>). Keep the right lines, remove the marks, then save.
          </span>
        </div>
      )}
      {save.error && !conflictOf(save.error) && <p className="text-sm text-danger">{errorMessage(save.error)}</p>}

      <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_10rem]">
        <Input aria-label="Title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Title" className="h-10 text-base font-semibold" error={!title.trim() ? "A title is needed" : undefined} />
        <Select aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value as DocKind)} options={DOC_KINDS.map((k) => ({ value: k, label: KIND_LABELS[k] }))} />
      </div>

      <div className={effectiveView === "split" ? "grid grid-cols-2 gap-4" : ""}>
        {effectiveView !== "preview" && (
          <div className="min-w-0 overflow-hidden rounded-lg border border-line bg-surface focus-within:border-accent focus-within:ring-2 focus-within:ring-accent/20">
            <MarkdownEditor
              value={body}
              onChange={setBody}
              projectSlug={projectSlug}
              placeholder="Write in Markdown. Type [[ to link a doc, an issue, a run…"
              minHeight="60vh"
              onSave={() => dirty && doSave()}
              autoFocus
              ariaLabel="Doc text"
            />
          </div>
        )}
        {effectiveView !== "write" && (
          <div className="min-w-0 rounded-lg border border-line bg-surface px-4 py-3 sm:px-6 sm:py-5" aria-label="Preview">
            {previewEl}
          </div>
        )}
      </div>

      <Input
        label="What changed? (optional)"
        value={message}
        onChange={(e) => setMessage(e.target.value)}
        maxLength={300}
        placeholder="e.g. Added the results of run baseline-v2"
        hint="Shown in the version history."
      />

      {conflict && (
        <ConflictDialog
          conflict={conflict}
          mine={{ title, body, kind }}
          baseSnapshot={base}
          saving={save.isPending}
          onClose={() => setConflict(null)}
          onOverwrite={() => doSave(conflict.current.version)}
          onTakeTheirs={() => {
            const c = conflict.current;
            setBase({ version: c.version, title: c.title, body: c.body, kind: c.kind });
            setTitle(c.title);
            setBody(c.body);
            setKind(c.kind);
            setConflict(null);
            writeDraft(doc.id, null);
            setNotice(`You now have version ${c.version}. Your changes were dropped.`);
          }}
          onCombine={(merged, n) => {
            const c = conflict.current;
            const baseTitle = conflict.base?.title ?? base.title;
            setBase({ version: c.version, title: c.title, body: c.body, kind: c.kind });
            setTitle(title !== baseTitle ? title : c.title);
            setKind(kind !== base.kind ? kind : c.kind);
            setBody(merged);
            setConflict(null);
            setNotice(
              n === 0
                ? `Your changes are combined with version ${c.version}. Check the text, then save.`
                : `Your changes are combined with version ${c.version}. ${n} place${n === 1 ? "" : "s"} changed on both sides ${n === 1 ? "is" : "are"} marked in the text. Fix ${n === 1 ? "it" : "them"}, then save.`,
            );
          }}
        />
      )}

      <ConfirmDialog
        open={confirmLeave}
        title="Leave without saving?"
        confirmLabel="Discard changes"
        onClose={() => setConfirmLeave(false)}
        onConfirm={() => {
          writeDraft(doc.id, null);
          setConfirmLeave(false);
          onClose();
        }}
      >
        Your changes since version {base.version} will be lost.
      </ConfirmDialog>
    </div>
  );
}

type Compare = "theirs" | "mine" | "both";

function ConflictDialog({
  conflict,
  mine,
  baseSnapshot,
  saving,
  onClose,
  onOverwrite,
  onTakeTheirs,
  onCombine,
}: {
  conflict: DocConflict;
  mine: { title: string; body: string; kind: DocKind };
  baseSnapshot: Snapshot;
  saving: boolean;
  onClose: () => void;
  onOverwrite: () => void;
  onTakeTheirs: () => void;
  onCombine: (text: string, conflicts: number) => void;
}) {
  const [compare, setCompare] = useState<Compare>("both");
  const current = conflict.current;
  const baseBody = conflict.base?.body ?? baseSnapshot.body;
  const merged = useMemo(() => merge3(baseBody, mine.body, current.body), [baseBody, mine.body, current.body]);
  const from = compare === "mine" ? baseBody : compare === "theirs" ? baseBody : current.body;
  const to = compare === "theirs" ? current.body : mine.body;
  const [fromLabel, toLabel] =
    compare === "theirs"
      ? [`your starting point (v${conflict.base?.version ?? baseSnapshot.version})`, `saved version ${current.version}`]
      : compare === "mine"
        ? [`your starting point (v${conflict.base?.version ?? baseSnapshot.version})`, "your text"]
        : [`saved version ${current.version}`, "your text"];
  return (
    <Modal
      open
      onClose={onClose}
      size="xl"
      title="Someone else saved this doc"
      footer={
        <div className="flex w-full flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <Button variant="ghost" onClick={onTakeTheirs}>
            Drop my changes
          </Button>
          <Button variant="secondary" loading={saving} onClick={onOverwrite}>
            Overwrite with mine
          </Button>
          <Button variant="primary" icon={<GitMerge size={15} />} onClick={() => onCombine(merged.text, merged.conflicts)}>
            Combine both
          </Button>
        </div>
      }
    >
      <div className="space-y-4">
        <p className="text-sm text-fg">
          <strong>{actorName(current.last_edited_by)}</strong> saved version {current.version} <TimeAgo date={current.updated_at} /> while you were editing version {conflict.base?.version ?? baseSnapshot.version}.
          {current.title !== (conflict.base?.title ?? baseSnapshot.title) && (
            <>
              {" "}
              They also renamed it to <strong>{current.title}</strong>.
            </>
          )}
        </p>
        {merged.conflicts === 0 ? (
          <div className="flex items-start gap-2 rounded-lg bg-ok-soft px-3 py-2 text-sm text-fg">
            <Check size={15} className="mt-0.5 shrink-0 text-ok" aria-hidden />
            Your changes and theirs touch different lines. <strong>Combine both</strong> keeps all of them; you can check the text before you save.
          </div>
        ) : (
          <div className="flex items-start gap-2 rounded-lg bg-warn-soft px-3 py-2 text-sm text-fg">
            <AlertTriangle size={15} className="mt-0.5 shrink-0 text-warn" aria-hidden />
            <span>
              <Badge tone="warn" className="mr-1">
                {merged.conflicts}
              </Badge>
              place{merged.conflicts === 1 ? " was" : "s were"} changed by both of you. <strong>Combine both</strong> keeps all other changes and marks {merged.conflicts === 1 ? "this place" : "these places"} in the text, so you can choose by hand.
            </span>
          </div>
        )}
        <Segmented<Compare>
          label="Compare"
          value={compare}
          onChange={setCompare}
          options={[
            { id: "both", label: "Saved vs mine" },
            { id: "theirs", label: "Their changes" },
            { id: "mine", label: "My changes" },
          ]}
        />
        <DiffView from={from} to={to} fromLabel={fromLabel} toLabel={toLabel} />
      </div>
    </Modal>
  );
}

/** `value`, but only after it has stopped changing for `ms` milliseconds. */
function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}
