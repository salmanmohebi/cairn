/**
 * The rendered doc with anchored comments: select text -> "Comment" button; commented text is
 * highlighted (CSS Custom Highlight API); click a highlight to open its thread.
 */
import { MessageSquarePlus } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent } from "react";
import type { Anchor, Comment } from "@/api/docs";
import { Markdown } from "@/components";
import { anchorFromSelection, caretAt, findAnchor, highlightsSupported, indexText, rangeFor, setHighlight } from "./anchors";

const H_OPEN = "cairn-comment";
const H_ACTIVE = "cairn-comment-active";
const H_DRAFT = "cairn-comment-draft";

const HIGHLIGHT_CSS = `
::highlight(${H_OPEN}) { background-color: color-mix(in srgb, var(--c-warn) 22%, transparent); }
::highlight(${H_ACTIVE}) { background-color: color-mix(in srgb, var(--c-warn) 50%, transparent); }
::highlight(${H_DRAFT}) { background-color: color-mix(in srgb, var(--c-accent) 30%, transparent); }
`;

export type DocReaderProps = {
  projectSlug: string;
  body: string;
  /** root comments of the doc (anchored ones are highlighted when open) */
  threads: Comment[];
  activeId: string | null;
  onActivate: (id: string | null) => void;
  /** null when the viewer cannot comment */
  onComment: ((anchor: Anchor) => void) | null;
  draftAnchor: Anchor | null;
  onOrphans: (ids: Set<string>) => void;
};

export function DocReader({ projectSlug, body, threads, activeId, onActivate, onComment, draftAnchor, onOrphans }: DocReaderProps) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const rangesRef = useRef<Map<string, Range>>(new Map());
  const [pop, setPop] = useState<{ anchor: Anchor; top: number; left: number } | null>(null);
  const [tick, setTick] = useState(0);
  const orphanKey = useRef("");
  // Keep the same element between renders: re-rendering Markdown remounts its links, which
  // changes the DOM and would wake the MutationObserver below again.
  const content = useMemo(() => <Markdown projectSlug={projectSlug}>{body}</Markdown>, [projectSlug, body]);

  // Recompute when the rendered text changes (entity links resolve their titles later).
  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    let frame = 0;
    const obs = new MutationObserver(() => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => setTick((t) => t + 1));
    });
    obs.observe(root, { childList: true, subtree: true, characterData: true });
    return () => {
      cancelAnimationFrame(frame);
      obs.disconnect();
    };
  }, []);

  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    const idx = indexText(root);
    const open: Range[] = [];
    const active: Range[] = [];
    const map = new Map<string, Range>();
    const orphans = new Set<string>();
    for (const c of threads) {
      if (!c.anchor || c.parent_id) continue;
      const pos = findAnchor(idx.text, c.anchor);
      const r = pos ? rangeFor(idx, pos[0], pos[1]) : null;
      if (!r) {
        orphans.add(c.id);
        continue;
      }
      map.set(c.id, r);
      if (c.id === activeId) active.push(r);
      else if (!c.resolved) open.push(r);
    }
    rangesRef.current = map;
    setHighlight(H_OPEN, open);
    setHighlight(H_ACTIVE, active);
    let draft: Range[] = [];
    if (draftAnchor) {
      const pos = findAnchor(idx.text, draftAnchor);
      const r = pos ? rangeFor(idx, pos[0], pos[1]) : null;
      if (r) draft = [r];
    }
    setHighlight(H_DRAFT, draft);
    const key = [...orphans].sort().join(",");
    if (key !== orphanKey.current) {
      orphanKey.current = key;
      onOrphans(orphans);
    }
  }, [threads, activeId, draftAnchor, body, tick, onOrphans]);

  useEffect(
    () => () => {
      setHighlight(H_OPEN, []);
      setHighlight(H_ACTIVE, []);
      setHighlight(H_DRAFT, []);
    },
    [],
  );

  // Bring the active text into view when a thread is picked in the comments list.
  useEffect(() => {
    if (!activeId) return;
    const r = rangesRef.current.get(activeId);
    if (!r) return;
    const rect = r.getBoundingClientRect();
    if (rect.top < 64 || rect.bottom > window.innerHeight - 16) {
      window.scrollTo({ top: window.scrollY + rect.top - window.innerHeight / 3, behavior: "smooth" });
    }
  }, [activeId]);

  const updatePopover = useCallback(() => {
    const root = rootRef.current;
    const wrap = wrapRef.current;
    if (!root || !wrap || !onComment) return setPop(null);
    const found = anchorFromSelection(root);
    if (!found) return setPop(null);
    const w = wrap.getBoundingClientRect();
    const left = Math.min(Math.max(found.rect.left + found.rect.width / 2 - w.left, 60), w.width - 60);
    setPop({ anchor: found.anchor, top: found.rect.bottom - w.top + 8, left });
  }, [onComment]);

  useEffect(() => {
    let timer = 0;
    const onSel = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(updatePopover, 120);
    };
    document.addEventListener("selectionchange", onSel);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("selectionchange", onSel);
    };
  }, [updatePopover]);

  const onClick = (e: ReactMouseEvent) => {
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed) return;
    if ((e.target as HTMLElement).closest("a, button")) return;
    const pos = caretAt(e.clientX, e.clientY);
    if (!pos) return;
    for (const [id, r] of rangesRef.current) {
      try {
        if (r.isPointInRange(pos.node, pos.offset)) {
          onActivate(id);
          return;
        }
      } catch {
        /* node outside the range's document */
      }
    }
    if (activeId) onActivate(null);
  };

  return (
    <div ref={wrapRef} className="relative">
      <style>{HIGHLIGHT_CSS}</style>
      <div ref={rootRef} onClick={onClick} onMouseUp={updatePopover} onKeyUp={updatePopover}>
        {content}
      </div>
      {pop && onComment && (
        <div className="absolute z-20 -translate-x-1/2" style={{ top: pop.top, left: pop.left }}>
          <button
            type="button"
            aria-label="Comment on the selected text"
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => {
              onComment(pop.anchor);
              window.getSelection()?.removeAllRanges();
              setPop(null);
            }}
            className="inline-flex items-center gap-1.5 rounded-md bg-fg px-2.5 py-1.5 text-xs font-medium text-bg shadow-lg hover:opacity-90"
          >
            <MessageSquarePlus size={14} aria-hidden /> Comment
          </button>
        </div>
      )}
      {!highlightsSupported() && threads.some((c) => c.anchor) && (
        <p className="mt-3 text-xs text-muted">Your browser cannot highlight commented text. The comments are listed below.</p>
      )}
    </div>
  );
}
