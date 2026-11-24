import clsx from "clsx";
import { ChevronsLeft, ChevronsRight, Eye, EyeOff, History, MessageSquare, MessageSquarePlus, MessagesSquare, Pencil, Printer, X } from "lucide-react";
import { lazy, Suspense, useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router";
import { errorMessage } from "@/api/client";
import { useIsGuest, useMe } from "@/api/core";
import { fileUrl } from "@/api/files";
import { Button, ButtonLink } from "./Button";
import { COLLAPSE_KEYS, useCollapsed } from "./collapse";
import { useFocusTrap } from "./focusTrap";
import { anchorFromSelection, caretAt, findAnchor, highlightsSupported, indexText, linkToHere, rangeFor, type Anchor } from "./docview/anchors";
import { presenceTarget, targetRef, useAcceptSuggestion, useAddDocComment, useDocComments, useDocContext, type DocComment } from "./docview/api";
import { CommentCard, CommentInput, GuestName, readGuestName, saveGuestName, SectionTitle, type Abilities } from "./docview/CommentCard";
import { DraftCard, type Draft } from "./docview/DraftCard";
import { NoteComposer } from "./docview/NoteComposer";
import { MAIN_FIELD, marginKey, registerField, registerMargin, registerPageNotes, useShownFields } from "./docview/marginRegistry";
import { applySuggestion, sha256Hex } from "./docview/markdownSource";
import { Outline, readOutline, type OutlineItem } from "./docview/Outline";
import { clearPaint, H, paint, type HighlightName } from "./docview/paint";
import { EditingWarning, PresenceAvatars, usePresence } from "./docview/Presence";
import { SelectionToolbar } from "./docview/SelectionToolbar";
import { EditorFallback } from "./LazyMarkdownEditor";
import { Markdown, sameTitle } from "./Markdown";
import { scrollBehavior } from "./motion";

/** The in-place editor (CodeMirror) loads only when someone presses Edit (PLAN A14). */
const LiveEditor = lazy(() => import("./docview/LiveEditor").then((m) => ({ default: m.LiveEditor })));

/**
 * DocumentView (module N): Google-Docs-like reading of a Markdown text with comments in the
 * right margin (SPEC-V2 N). Used for docs, meeting notes, Start here, idea/decision/issue/result
 * bodies (read mode), discussion first posts, project-folder files and the shared view.
 *
 * Props contract (fixed; other modules rely on it):
 * - projectSlug: the project
 * - markdown: the text to show
 * - target: what the comments are on: an entity ({ type, id } with the real id) or a file of
 *   the project folder ({ path }). No target = no comments.
 * - editable: the viewer may edit (Edit button, task-list toggles, accept suggestions)
 * - onEdit: save a new full Markdown text (the caller does the write, with its own concurrency)
 * - comments: show margin comments (default true when a target is given)
 * - shareToken: render inside a share link (/s/<token>): use the share API, links to items that
 *   are not shared show as "private item"
 *
 * Optional extras (module N): title (printed at the top), variant ("page" = a white page,
 * "plain" = no frame, for bodies inside entity pages), showEdit (false hides the Edit button
 * when the page has its own edit form), onSourceMode (the full editor), onHistory /
 * historyHref (null hides History), field (which Markdown field of the entity, e.g.
 * "motivation"), actions (extra toolbar buttons), empty (shown when the text is empty),
 * pageComments (list comments that are not on a passage; default on in share links).
 *
 * Lite extras ("notes in the margin", Cairn Lite): lite (calm toolbar without History/Print, no
 * outline, the word "note", and on narrow screens the notes are listed below the text instead of
 * in a bottom sheet), pageNotes (default = lite: list the notes on the whole page at the top of
 * the margin, with an "Add a note" button; also lists notes on a field that no view on screen
 * shows, so nothing disappears; give it to one view per page), outline (false hides the outline
 * column), editing + onEditingChange (control the in-place editor from outside, e.g. from the
 * page header's Edit button).
 *
 * Sections (pages with several text fields, e.g. a decision's Context / Decision / Alternatives):
 * `sections` shows all the fields in ONE view, with one margin, one notes header and (narrow) one
 * notes list at the end, like one Google Doc. Each section has its own field, title and onEdit;
 * a note made on a section's text is anchored in that field. No in-place editor in this mode
 * (the page has its own edit form); `markdown`, `field` and `onEdit` are not used.
 *
 * Layout: by the width of its container (not the window): outline | page | margin (wide),
 * page | margin (medium), page + a comments button and bottom sheet (narrow, phones).
 */
export type DocumentTarget = { type: string; id: string } | { path: string };

export type DocSection = {
  /** the Markdown field; leave out for the entity's main field */
  field?: string;
  /** shown above the text (a heading) */
  title?: ReactNode;
  markdown: string;
  /** save a new text of this field (task-list toggles, accepted suggestions) */
  onEdit?: (markdown: string) => void | Promise<unknown>;
  /** shown instead of the text when it is empty */
  empty?: ReactNode;
  /** class of the box around the text (e.g. an accent border) */
  className?: string;
};

export type DocumentViewProps = {
  projectSlug: string;
  markdown: string;
  target?: DocumentTarget;
  editable?: boolean;
  onEdit?: (markdown: string) => void | Promise<unknown>;
  comments?: boolean;
  shareToken?: string;
  className?: string;
  // ---- optional extras (module N)
  title?: string;
  variant?: "page" | "plain";
  showEdit?: boolean;
  onSourceMode?: () => void;
  onHistory?: () => void;
  historyHref?: string | null;
  field?: string;
  actions?: ReactNode;
  empty?: ReactNode;
  pageComments?: boolean;
  // ---- Lite extras
  lite?: boolean;
  pageNotes?: boolean;
  outline?: boolean;
  editing?: boolean;
  onEditingChange?: (editing: boolean) => void;
  /** several fields in one view (see above) */
  sections?: DocSection[];
};

/** Types whose text an accepted suggestion can change (backend: comments.ACCEPT_TYPES, + files). */
const SUGGEST_TYPES = new Set(["doc", "meeting", "project", "idea", "decision", "issue", "finding", "file"]);
/** Types that got the document view with the Lite round; suggestions there could not be accepted. */
const NO_SUGGEST_TYPES = new Set(["task", "dataset", "run", "step"]);

type Mode = "full" | "margin" | "compact";
type Hit = { range: Range; exact: boolean };
const GAP = 8;
/** The text element of a section inside the view (data-docfield = the section's key). */
const SECTION_ATTR = "data-docfield";
/** Before the final round the margin state was kept under this key ("collapsed" / "open"). */
const OLD_MARGIN_KEY = "cairn-docview-margin";
function oldCollapsed(): boolean {
  try {
    return localStorage.getItem(OLD_MARGIN_KEY) === "collapsed";
  } catch {
    return false;
  }
}

function useWidth(ref: React.RefObject<HTMLElement | null>): number {
  const [w, setW] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    setW(el.getBoundingClientRect().width);
    const obs = new ResizeObserver((entries) => setW(entries[0].contentRect.width));
    obs.observe(el);
    return () => obs.disconnect();
  }, [ref]);
  return w;
}

export function DocumentView(props: DocumentViewProps) {
  const {
    projectSlug,
    markdown,
    target,
    editable,
    onEdit,
    comments,
    shareToken,
    className,
    title,
    variant = "page",
    showEdit = true,
    onSourceMode,
    onHistory,
    historyHref,
    field,
    actions,
    empty,
    lite = false,
    outline: showOutline = !lite,
  } = props;
  const noun = lite ? "note" : "comment";
  const multi = !!props.sections;
  const secs: DocSection[] = props.sections ?? [{ field, markdown, onEdit, empty }];
  const secsRef = useRef(secs);
  secsRef.current = secs;
  const viewId = useId();
  const refKey = target ? ("path" in target ? `file\u0000${target.path}` : `${target.type}\u0000${target.id}`) : "";
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const ref = useMemo(() => (target ? targetRef(target) : null), [refKey]);
  const commentsOn = !!ref && (comments ?? true);
  const pageComments = props.pageComments ?? !!shareToken;
  const pageNotes = !!ref && !shareToken && commentsOn && (props.pageNotes ?? lite);
  const { data: me } = useMe();
  const isGuest = useIsGuest(projectSlug);
  const ctxQ = useDocContext(projectSlug, ref?.type ?? "", ref?.id ?? "", { field: multi ? undefined : field, enabled: !!ref && !shareToken });
  const ctx = ctxQ.data;
  const commentsQ = useDocComments(projectSlug, ref?.type ?? "", ref?.id ?? "", { shareToken, enabled: commentsOn });
  const accept = useAcceptSuggestion(projectSlug, ref?.type ?? "", ref?.id ?? "");

  const containerRef = useRef<HTMLDivElement>(null);
  const pageColRef = useRef<HTMLDivElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const marginRef = useRef<HTMLDivElement>(null);
  const width = useWidth(containerRef);
  // "full" (with the outline) from 960 px, so the outline shows on a 1280 px laptop with the sidebar open.
  const mode: Mode = width >= 960 && showOutline ? "full" : width >= 700 ? "margin" : "compact";
  /** Between 960 and 1120 px the outline and the margin are a bit narrower, so the page keeps its room. */
  const narrowFull = width < 1120;
  // SPEC-V2 U.1: the comment margin collapses to a thin bar with the comment count (remembered per browser)
  const [collapsed, setCollapsed] = useCollapsed(COLLAPSE_KEYS.docMargin, oldCollapsed());
  const showMargin = commentsOn && mode !== "compact" && !collapsed;
  // Lite, narrow: the notes are a list below the text (no bottom sheet)
  const notesBelow = lite && commentsOn && mode === "compact";

  // the in-place editor: controlled by the page (editing + onEditingChange) or by this view (not with sections)
  const [ownEditing, setOwnEditing] = useState(false);
  const editing = !multi && (props.editing ?? ownEditing);
  const { onEditingChange } = props;
  const setEditing = useCallback(
    (on: boolean) => {
      setOwnEditing(on);
      onEditingChange?.(on);
    },
    [onEditingChange],
  );
  const [composing, setComposing] = useState(false);
  const [allListed, setAllListed] = useState(false);
  const notesRef = useRef<HTMLDivElement>(null);
  const belowRef = useRef<HTMLElement>(null);
  const [notesHeight, setNotesHeight] = useState(0);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [hoverId, setHoverId] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [showResolved, setShowResolved] = useState(false);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [toolbar, setToolbar] = useState<{ anchor: Anchor; top: number; left: number; node: Node | null; sec: number } | null>(null);
  const [hits, setHits] = useState<Map<string, Hit>>(new Map());
  const [tops, setTops] = useState<Map<string, number>>(new Map());
  const [heights, setHeights] = useState<Map<string, number>>(new Map());
  const [rootHeight, setRootHeight] = useState(0);
  const [tick, setTick] = useState(0);
  const [outline, setOutline] = useState<OutlineItem[]>([]);
  const [editError, setEditError] = useState<string | null>(null);
  const [params] = useSearchParams();

  const canEdit = !!editable && (multi || !!onEdit) && !shareToken;
  const titleDropped = !multi && !!title && sameTitle(/^\s*#\s+(.*)$/m.exec(markdown.trimStart().split("\n", 1)[0] ?? "")?.[1] ?? "", title);
  const hasText = secs.some((s) => !!s.markdown.trim());
  const can: Abilities = shareToken
    ? { comment: commentsOn && comments === true, moderate: false, accept: false, myUserId: null, guest: true }
    : {
        comment: !!ctx?.can_comment,
        moderate: !!ctx?.can_edit,
        accept: !!ctx?.can_accept && (ref?.type !== "file" || canEdit),
        myUserId: me?.user?.id ?? null,
        guest: false,
      };
  const suggestOk = !!ref && (SUGGEST_TYPES.has(ref.type) || (!lite && !NO_SUGGEST_TYPES.has(ref.type)));
  const key = ref ? marginKey(projectSlug, ref.type, ref.id) : "";
  const shownFields = useShownFields(key);
  // the entity's main field. A single view of another field (`field`) asks the context for that
  // field, so ctx.field is then its own field, not the main one: no main field to map then.
  const mainField = !multi && field ? null : (ctx?.field ?? null);
  /** the section key of a field name (MAIN_FIELD for the entity's main field) */
  const keyOf = useCallback((f: string | null | undefined) => (!f || f === mainField ? MAIN_FIELD : f), [mainField]);
  const secKeys = secs.map((s) => keyOf(s.field)).join(",");
  const secOf = useCallback((f: string | null | undefined) => secsRef.current.findIndex((s) => keyOf(s.field) === keyOf(f)), [keyOf]);
  const sectionEl = (k: string): HTMLElement | null => rootRef.current?.querySelector<HTMLElement>(`[${SECTION_ATTR}="${k}"]`) ?? null;

  // ---------------------------------------------------------------- threads
  const { roots, replies, general, otherFields } = useMemo(() => {
    const items = (commentsQ.data?.items ?? []) as DocComment[];
    const rp = new Map<string, DocComment[]>();
    for (const c of items) if (c.parent_id) rp.set(c.parent_id, [...(rp.get(c.parent_id) ?? []), c]);
    const keys = new Set(secKeys.split(","));
    const mine = (c: DocComment) => keys.has(keyOf(c.anchor?.field));
    // notes on a field that no view on screen shows (listed with the page notes)
    const shown = (c: DocComment) => {
      const f = c.anchor?.field ?? null;
      return f ? shownFields.has(f) : shownFields.has(MAIN_FIELD);
    };
    return {
      roots: items.filter((c) => !c.parent_id && c.anchor && mine(c)),
      replies: rp,
      general: items.filter((c) => !c.parent_id && !c.anchor),
      otherFields: pageNotes ? items.filter((c) => !c.parent_id && c.anchor && !mine(c) && !shown(c)) : [],
    };
  }, [commentsQ.data, keyOf, secKeys, pageNotes, shownFields]);
  const visible = useMemo(() => roots.filter((c) => !c.resolved || showResolved || c.id === activeId), [roots, showResolved, activeId]);
  // the notes on the whole page (and on fields no view shows): listed, not placed by a highlight
  const listed = useMemo(() => (pageNotes ? [...general, ...otherFields] : []), [pageNotes, general, otherFields]);
  const listedVisible = listed.filter((c) => !c.resolved || showResolved || c.id === activeId);
  const resolvedCount = roots.filter((c) => c.resolved).length + listed.filter((c) => c.resolved).length;
  const openCount = roots.length + listed.length - resolvedCount;

  // CommentsPanel (under entity pages) leaves out what the margin shows.
  useEffect(() => {
    if (!commentsOn || !ref || shareToken) return;
    return registerMargin(key);
  }, [commentsOn, ref, key, shareToken]);
  // which fields are on screen, and who lists the page notes (Lite)
  const fieldNames = secs.map((s) => s.field ?? MAIN_FIELD).join(",");
  useEffect(() => {
    if (!commentsOn || !ref || shareToken) return;
    const offs = fieldNames.split(",").map((f) => registerField(key, f));
    return () => offs.forEach((off) => off());
  }, [commentsOn, ref, key, shareToken, fieldNames]);
  const mainName = secs.some((s) => !s.field) ? (ctx?.field ?? null) : null;
  useEffect(() => {
    if (!commentsOn || !ref || shareToken || !mainName) return;
    return registerField(key, mainName);
  }, [commentsOn, ref, key, shareToken, mainName]);
  useEffect(() => {
    if (!pageNotes) return;
    return registerPageNotes(key);
  }, [pageNotes, key]);

  // ---------------------------------------------------------------- rendered text
  // task-list toggles save the section's text (the latest onEdit, so the text does not re-render each time)
  const editableSecs = secs.map((s) => (canEdit && !editing && !!s.onEdit ? "1" : "0")).join("");
  const onTaskChange = useMemo(
    () =>
      editableSecs.split("").map((on, i) =>
        on === "1"
          ? (md: string) => {
              setEditError(null);
              Promise.resolve(secsRef.current[i]?.onEdit?.(md)).catch((err: unknown) => setEditError(errorMessage(err)));
            }
          : undefined,
      ),
    [editableSecs],
  );
  const texts = JSON.stringify(secs.map((s) => s.markdown));
  const contents = useMemo(
    () =>
      (JSON.parse(texts) as string[]).map((md, i) => (
        <Markdown key={i} projectSlug={projectSlug} shareToken={shareToken} onChange={onTaskChange[i]} dropTitle={multi ? undefined : title}>
          {md}
        </Markdown>
      )),
    [projectSlug, shareToken, onTaskChange, texts, title, multi],
  );

  // Re-find anchors when the rendered text changes (links resolve their titles later, images load).
  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;
    let frame = 0;
    const bump = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => setTick((t) => t + 1));
    };
    const mo = new MutationObserver(bump);
    mo.observe(root, { childList: true, subtree: true, characterData: true });
    const ro = new ResizeObserver(() => {
      setRootHeight(root.getBoundingClientRect().height);
      bump();
    });
    ro.observe(root);
    return () => {
      cancelAnimationFrame(frame);
      mo.disconnect();
      ro.disconnect();
    };
  }, [editing, hasText]);

  useLayoutEffect(() => {
    const root = rootRef.current;
    if (!root || editing) return;
    const items = readOutline(root);
    setOutline((old) => (JSON.stringify(old) === JSON.stringify(items) ? old : items));
    // each note is found in the text of its own section (field)
    const indexes = new Map<string, ReturnType<typeof indexText> | null>();
    const idxOf = (f: string | null | undefined) => {
      const k = keyOf(f);
      if (!indexes.has(k)) {
        const el = root.querySelector<HTMLElement>(`[${SECTION_ATTR}="${k}"]`);
        indexes.set(k, el ? indexText(el) : null);
      }
      return indexes.get(k) ?? null;
    };
    const next = new Map<string, Hit>();
    for (const c of roots) {
      const idx = c.anchor ? idxOf(c.anchor.field) : null;
      if (!c.anchor || !idx) continue;
      const hit = findAnchor(idx.text, c.anchor);
      const r = hit ? rangeFor(idx, hit.start, hit.end) : null;
      if (r) next.set(c.id, { range: r, exact: hit!.exact });
    }
    let draftRange: Range | null = null;
    const draftIdx = draft ? idxOf(draft.anchor.field) : null;
    if (draft && draftIdx) {
      const hit = findAnchor(draftIdx.text, draft.anchor);
      draftRange = hit ? rangeFor(draftIdx, hit.start, hit.end) : null;
      if (draftRange) next.set("__draft__", { range: draftRange, exact: true });
    }
    setHits(next);
    const ranges: Partial<Record<HighlightName, Range[]>> = { [H.open]: [], [H.resolved]: [], [H.suggest]: [], [H.hover]: [], [H.active]: [], [H.draft]: [] };
    for (const c of roots) {
      const h = next.get(c.id);
      if (!h) continue;
      if (c.id === activeId) ranges[H.active]!.push(h.range);
      else if (c.id === hoverId) ranges[H.hover]!.push(h.range);
      else if (c.resolved) {
        if (showResolved) ranges[H.resolved]!.push(h.range);
      } else if (c.suggestion != null && c.suggestion_status === "open") ranges[H.suggest]!.push(h.range);
      else ranges[H.open]!.push(h.range);
    }
    if (draftRange) ranges[H.draft]!.push(draftRange);
    paint(viewId, ranges);
  }, [roots, activeId, hoverId, draft, showResolved, texts, tick, editing, viewId, keyOf]);

  useEffect(() => () => clearPaint(viewId), [viewId]);

  // ---------------------------------------------------------------- margin layout
  const placeCards = useCallback(() => {
    const margin = marginRef.current;
    if (!margin) return;
    const base = margin.getBoundingClientRect().top;
    const want: { id: string; top: number; order: number }[] = [];
    visible.forEach((c, i) => {
      const h = hits.get(c.id);
      if (h) want.push({ id: c.id, top: h.range.getBoundingClientRect().top - base, order: i });
    });
    const d = hits.get("__draft__");
    if (draft && d) want.push({ id: "__draft__", top: d.range.getBoundingClientRect().top - base, order: -1 });
    want.sort((a, b) => a.top - b.top || a.order - b.order);
    const hOf = (id: string) => heights.get(id) ?? (id === "__draft__" ? 220 : 110);
    const pos = want.map((w) => w.top);
    const focus = draft && d ? "__draft__" : activeId;
    const a = focus ? want.findIndex((w) => w.id === focus) : -1;
    // the listed page notes sit at the top of the margin; placed cards start below them
    const minTop = notesHeight > 0 ? notesHeight + GAP : 0;
    const down = (from: number) => {
      for (let i = Math.max(from, 0); i < want.length; i++) {
        const prev = i > 0 ? pos[i - 1] + hOf(want[i - 1].id) + GAP : minTop;
        pos[i] = Math.max(i === a ? pos[i] : want[i].top, prev, minTop);
      }
    };
    if (a >= 0) {
      pos[a] = Math.max(minTop, want[a].top);
      for (let i = a - 1; i >= 0; i--) pos[i] = Math.min(want[i].top, pos[i + 1] - hOf(want[i].id) - GAP);
      if (want.length && pos[0] < minTop) {
        pos[0] = minTop;
        for (let i = 1; i < want.length; i++) pos[i] = Math.max(pos[i], pos[i - 1] + hOf(want[i - 1].id) + GAP);
      } else {
        for (let i = a + 1; i < want.length; i++) pos[i] = Math.max(want[i].top, pos[i - 1] + hOf(want[i - 1].id) + GAP);
      }
    } else {
      down(0);
    }
    const next = new Map<string, number>();
    want.forEach((w, i) => next.set(w.id, pos[i]));
    setTops((old) => {
      if (old.size === next.size && [...next].every(([k, v]) => Math.abs((old.get(k) ?? -1) - v) < 0.5)) return old;
      return next;
    });
  }, [visible, hits, heights, draft, activeId, notesHeight]);

  useLayoutEffect(() => {
    if (showMargin) placeCards();
  }, [placeCards, showMargin, rootHeight, width]);

  // the height of the listed page notes at the top of the margin
  useLayoutEffect(() => {
    const el = notesRef.current;
    if (!el || !showMargin) {
      setNotesHeight(0);
      return;
    }
    setNotesHeight(el.offsetHeight);
    if (typeof ResizeObserver === "undefined") return;
    const obs = new ResizeObserver(() => setNotesHeight(el.offsetHeight));
    obs.observe(el);
    return () => obs.disconnect();
  }, [showMargin, pageNotes]);

  /** Lite, narrow: bring a note (or the new-note card) in the list below the text into view. */
  const showBelow = useCallback((id?: string) => {
    window.requestAnimationFrame(() => {
      const el = id ? document.getElementById(`comment-${id}`) : belowRef.current;
      el?.scrollIntoView({ behavior: scrollBehavior(), block: "nearest" });
    });
  }, []);

  const cardObserver = useMemo(
    () =>
      typeof ResizeObserver === "undefined"
        ? null
        : new ResizeObserver((entries) => {
            setHeights((old) => {
              let changed = false;
              const next = new Map(old);
              for (const e of entries) {
                const id = (e.target as HTMLElement).dataset.cardId;
                if (!id) continue;
                const h = (e.target as HTMLElement).offsetHeight;
                if (Math.abs((old.get(id) ?? 0) - h) > 0.5) {
                  next.set(id, h);
                  changed = true;
                }
              }
              return changed ? next : old;
            });
          }),
    [],
  );
  useEffect(() => () => cardObserver?.disconnect(), [cardObserver]);
  const cardRef = useCallback(
    (id: string) => (el: HTMLDivElement | null) => {
      if (!el || !cardObserver) return;
      el.dataset.cardId = id;
      cardObserver.observe(el);
    },
    [cardObserver],
  );

  // ---------------------------------------------------------------- selection toolbar
  const updateToolbar = useCallback(() => {
    const root = rootRef.current;
    const col = pageColRef.current;
    if (!root || !col || editing) return setToolbar(null);
    // the section (field) the selection is in
    const node = window.getSelection()?.anchorNode ?? null;
    const el = (node instanceof Element ? node : node?.parentElement)?.closest<HTMLElement>(`[${SECTION_ATTR}]`);
    if (!el || !root.contains(el)) return setToolbar(null);
    const sec = secOf(el.getAttribute(SECTION_ATTR) === MAIN_FIELD ? null : el.getAttribute(SECTION_ATTR));
    const found = anchorFromSelection(el);
    if (!found || sec < 0) return setToolbar(null);
    const c = col.getBoundingClientRect();
    const left = Math.min(Math.max(found.rect.left + found.rect.width / 2 - c.left, 120), c.width - 120);
    setToolbar({ anchor: found.anchor, top: found.rect.top - c.top - 8, left, node, sec });
  }, [editing, secOf]);

  useEffect(() => {
    let timer = 0;
    const onSel = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(updateToolbar, 150);
    };
    document.addEventListener("selectionchange", onSel);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("selectionchange", onSel);
    };
  }, [updateToolbar]);

  const startDraft = (mode: Draft["mode"]) => {
    if (!toolbar) return;
    const field_ = secsRef.current[toolbar.sec]?.field ?? null;
    setDraft({ anchor: { ...toolbar.anchor, ...(field_ ? { field: field_ } : {}) }, mode });
    setActiveId(null);
    window.getSelection()?.removeAllRanges();
    setToolbar(null);
    if (notesBelow) showBelow();
    else if (!showMargin) setSheetOpen(true);
    if (collapsed && mode !== undefined && commentsOn && width >= 700) {
      setCollapsed(false);
    }
  };

  // ---------------------------------------------------------------- clicks and hover on the text
  const idAt = (x: number, y: number): string | null => {
    const pos = caretAt(x, y);
    if (!pos) return null;
    for (const [id, h] of hits) {
      if (id === "__draft__") continue;
      try {
        if (h.range.isPointInRange(pos.node, pos.offset)) {
          const c = roots.find((r) => r.id === id);
          if (c && (!c.resolved || showResolved || id === activeId)) return id;
        }
      } catch {
        /* node outside the range's document */
      }
    }
    return null;
  };
  const onTextClick = (e: ReactMouseEvent) => {
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed) return;
    if ((e.target as HTMLElement).closest("a, button, input")) return;
    const id = idAt(e.clientX, e.clientY);
    if (id) {
      setActiveId(id);
      setDraft(null);
      if (notesBelow) showBelow(id);
      else if (!showMargin) setSheetOpen(true);
    } else if (activeId) setActiveId(null);
  };
  const hoverFrame = useRef(0);
  const onTextMove = (e: ReactMouseEvent) => {
    if (!hits.size) return;
    const { clientX, clientY } = e;
    cancelAnimationFrame(hoverFrame.current);
    hoverFrame.current = requestAnimationFrame(() => setHoverId(idAt(clientX, clientY)));
  };

  // Bring the highlight into view when a card is picked.
  useEffect(() => {
    if (!activeId) return;
    const h = hits.get(activeId);
    if (!h) return;
    const rect = h.range.getBoundingClientRect();
    if (rect.top < 80 || rect.bottom > window.innerHeight - 24) {
      window.scrollTo({ top: window.scrollY + rect.top - window.innerHeight / 3, behavior: scrollBehavior() });
    }
  }, [activeId]); // eslint-disable-line react-hooks/exhaustive-deps

  // ?comment=<id> or #comment-<id> opens that thread; #heading scrolls to it.
  const linked = useRef(false);
  useEffect(() => {
    if (linked.current || !commentsQ.data) return;
    const fromHash = /^#comment-(.+)$/.exec(window.location.hash)?.[1];
    const want = params.get("comment") ?? fromHash ?? null;
    const items = commentsQ.data.items as DocComment[];
    if (want) {
      const c = items.find((x) => x.id === want);
      const rootId = c?.parent_id ?? c?.id;
      if (rootId) {
        linked.current = true;
        if (items.find((x) => x.id === rootId)?.resolved) setShowResolved(true);
        setActiveId(rootId);
        if (notesBelow) showBelow(rootId);
        else if (!showMargin) setSheetOpen(true);
      }
    }
  }, [commentsQ.data, params, showMargin, notesBelow, showBelow]);
  const scrolled = useRef(false);
  useEffect(() => {
    if (scrolled.current) return;
    const id = decodeURIComponent(window.location.hash.slice(1).split(":~:")[0] ?? "");
    if (!id || id.startsWith("comment-")) return;
    const el = document.getElementById(id);
    if (el && rootRef.current?.contains(el)) {
      scrolled.current = true;
      el.scrollIntoView({ block: "start" });
    }
  }, [tick, markdown]);

  // ---------------------------------------------------------------- comment sheet (phones): a dialog (A13)
  const sheetRef = useRef<HTMLDivElement>(null);
  const sheetActive = commentsOn && mode === "compact" && sheetOpen && !notesBelow;
  useFocusTrap(sheetRef, sheetActive, {
    onEscape: () => {
      setSheetOpen(false);
      setActiveId(null);
    },
  });

  // ---------------------------------------------------------------- presence
  const presenceKey = ref && !shareToken ? (ref.type === "file" ? `file:${ref.id}` : presenceTarget(ref.type, ctx?.target_id ?? ref.id)) : null;
  const others = usePresence(projectSlug, presenceKey, editing, !!presenceKey && !!me?.user && (ref?.type === "file" || !!ctx));

  // ---------------------------------------------------------------- accept
  const onAccept = async (c: DocComment) => {
    if (!ref) return;
    if (ref.type === "file") {
      if (!onEdit || !c.anchor) throw new Error("This file cannot be changed here.");
      const next = applySuggestion(markdown, c.anchor, c.suggestion ?? "");
      if (next === null) throw new Error("The suggested text is no longer in the file. Edit it by hand.");
      await onEdit(next);
      await accept.mutateAsync({ commentId: c.id, applied: true });
      return;
    }
    const sec = secsRef.current[Math.max(secOf(c.anchor?.field), 0)];
    const sha = await sha256Hex(sec?.markdown ?? markdown);
    await accept.mutateAsync({ commentId: c.id, base_sha256: sha });
  };

  // ---------------------------------------------------------------- render
  // guests get no file history of an item: the file can name items they may not see (raw file is 404 for them)
  const historyLink =
    historyHref === null || (isGuest && !!target && !("path" in target))
      ? null
      : (historyHref ?? (ctx?.path && !shareToken ? fileUrl(projectSlug, ctx.path, "history") : null));
  const detached = roots.filter((c) => !hits.has(c.id) && (!c.resolved || showResolved));
  const moved = new Set([...hits].filter(([, h]) => !h.exact).map(([id]) => id));
  const totalOpen = openCount + (pageComments && !pageNotes ? general.filter((c) => !c.resolved).length : 0);

  const card = (c: DocComment, extra: { style?: React.CSSProperties; showQuote?: boolean; detached?: boolean; refFn?: (el: HTMLDivElement | null) => void; className?: string } = {}) =>
    ref && (
      <CommentCard
        key={c.id}
        ref={extra.refFn}
        projectSlug={projectSlug}
        targetType={ref.type}
        targetId={ref.id}
        shareToken={shareToken}
        root={c}
        replies={replies.get(c.id) ?? []}
        can={can}
        active={activeId === c.id}
        hovered={hoverId === c.id}
        detached={extra.detached}
        moved={moved.has(c.id)}
        showQuote={extra.showQuote}
        onActivate={(id) => {
          setActiveId(id);
          setDraft(null);
        }}
        onHover={setHoverId}
        onAccept={can.accept ? onAccept : undefined}
        style={extra.style}
        className={extra.className}
        quiet={lite}
      />
    );

  const draftCard = (style?: React.CSSProperties, refFn?: (el: HTMLDivElement | null) => void) =>
    ref &&
    draft && (
      <DraftCard
        key={`${draft.anchor.prefix}${draft.anchor.quote}`}
        ref={refFn}
        projectSlug={projectSlug}
        targetType={ref.type}
        targetId={ref.id}
        shareToken={shareToken}
        guest={can.guest}
        draft={draft}
        canSuggest={!can.guest && suggestOk}
        noun={noun}
        onMode={(m) => setDraft((d) => (d ? { ...d, mode: m } : d))}
        onDone={(created) => {
          setDraft(null);
          if (created) setActiveId(created.id);
        }}
        style={style}
      />
    );

  const addNote = () => {
    setComposing(true);
    setDraft(null);
    setActiveId(null);
    if (collapsed && width >= 700) setCollapsed(false);
    if (notesBelow) showBelow();
  };
  const addNoteButton = pageNotes && can.comment && !editing && (
    <Button size="sm" variant="ghost" icon={<MessageSquarePlus size={14} />} onClick={addNote} aria-expanded={composing}>
      Add a note
    </Button>
  );
  const toolbarNote = showMargin ? null : addNoteButton;
  const toolbarRow = lite ? (
    (actions || (canEdit && showEdit && !editing) || toolbarNote || others.length > 0) && (
      <div className="docview-noprint mb-2 flex flex-wrap items-center gap-2">
        <PresenceAvatars viewers={others} />
        <div className="ml-auto flex flex-wrap items-center gap-1">
          {actions}
          {canEdit && showEdit && !editing && (
            <Button size="sm" variant="ghost" icon={<Pencil size={14} />} onClick={() => setEditing(true)}>
              Edit
            </Button>
          )}
          {toolbarNote}
        </div>
      </div>
    )
  ) : (
    <div className="docview-noprint mb-3 flex flex-wrap items-center gap-2">
      <PresenceAvatars viewers={others} />
      <div className="ml-auto flex flex-wrap items-center gap-1.5">
        {actions}
        {canEdit && showEdit && !editing && (
          <Button size="sm" variant="secondary" icon={<Pencil size={14} />} onClick={() => setEditing(true)}>
            Edit
          </Button>
        )}
        {addNoteButton}
        {!editing &&
          (onHistory ? (
            <Button size="sm" variant="ghost" icon={<History size={14} />} onClick={onHistory}>
              History
            </Button>
          ) : historyLink ? (
            <ButtonLink size="sm" variant="ghost" icon={<History size={14} />} to={historyLink}>
              History
            </ButtonLink>
          ) : null)}
        {!editing && hasText && variant === "page" && (
          <Button size="sm" variant="ghost" icon={<Printer size={14} />} onClick={() => window.print()} title="Print or save as PDF">
            <span className="hidden sm:inline">Print</span>
          </Button>
        )}
        {commentsOn && mode === "compact" && (
          <Button size="sm" variant="ghost" icon={<MessageSquare size={14} />} onClick={() => setSheetOpen(true)} aria-label={`Comments (${totalOpen} open)`}>
            {totalOpen}
          </Button>
        )}
      </div>
    </div>
  );

  const page = (
    <article
      className={clsx(
        "docview-page docview-print-root min-w-0",
        variant === "page" ? "rounded-xl border border-line bg-surface px-5 py-7 shadow-sm sm:px-10 sm:py-10 lg:px-14" : "",
      )}
    >
      {/* the page header shows the title; a first "# heading" equal to it is hidden in the text (B4), so print it here */}
      {title && (!/^\s*#\s/.test(markdown) || titleDropped) && <h1 className="docview-print-only mb-6 text-2xl font-bold">{title}</h1>}
      {editing && onEdit ? (
        <Suspense fallback={<EditorFallback />}>
          <LiveEditor projectSlug={projectSlug} initial={markdown} onSave={onEdit} onClose={() => setEditing(false)} onSourceMode={onSourceMode} />
        </Suspense>
      ) : multi ? (
        <div ref={rootRef} className="space-y-8" onClick={onTextClick} onMouseMove={onTextMove} onMouseLeave={() => setHoverId(null)} onMouseUp={updateToolbar} onKeyUp={updateToolbar}>
          {secs.map((s, i) => (
            <section key={keyOf(s.field)}>
              {s.title}
              {s.markdown.trim() ? (
                <div {...{ [SECTION_ATTR]: keyOf(s.field) }} className={s.className}>
                  {contents[i]}
                </div>
              ) : (
                (s.empty ?? <p className="text-sm text-muted italic">Nothing written yet.</p>)
              )}
            </section>
          ))}
        </div>
      ) : hasText ? (
        <div ref={rootRef} onClick={onTextClick} onMouseMove={onTextMove} onMouseLeave={() => setHoverId(null)} onMouseUp={updateToolbar} onKeyUp={updateToolbar}>
          <div {...{ [SECTION_ATTR]: keyOf(field) }}>{contents[0]}</div>
        </div>
      ) : (
        <div ref={rootRef}>{empty ?? <p className="text-sm text-muted italic">Nothing written yet.</p>}</div>
      )}
      {!editing && editError && <p className="docview-noprint mt-3 text-sm text-danger">{editError}</p>}
      {!highlightsSupported() && roots.length > 0 && !editing && (
        <p className="docview-noprint mt-4 text-xs text-muted">Your browser cannot highlight commented text. The comments are listed next to the page.</p>
      )}
    </article>
  );

  const notesLabel = lite ? "notes" : "comments";
  const composer = ref && composing && (
    <NoteComposer
      projectSlug={projectSlug}
      target={ref}
      noun={noun}
      onDone={(created) => {
        setComposing(false);
        if (created) setActiveId(created.id);
      }}
    />
  );
  // the page notes (and notes on fields no view shows) at the top of the margin
  const LISTED_MAX = 3;
  const listedShown = allListed || listedVisible.length <= LISTED_MAX + 1 ? listedVisible : listedVisible.filter((c, i) => i < LISTED_MAX || c.id === activeId);
  const listedBlock = pageNotes && (
    <div ref={notesRef} className="space-y-2">
      {composer}
      {lite && listedShown.length > 0 && <p className="text-xs text-muted">On the whole page</p>}
      {listedShown.map((c) => card(c, { showQuote: true }))}
      {listedShown.length < listedVisible.length && (
        <button type="button" onClick={() => setAllListed(true)} className="text-xs font-medium text-accent hover:underline">
          Show {listedVisible.length - listedShown.length} more {listedVisible.length - listedShown.length === 1 ? "note" : "notes"} on the page
        </button>
      )}
    </div>
  );
  const hasNotes = openCount + resolvedCount > 0;
  const marginHeader = lite ? (
    (hasNotes || pageNotes) && (
      <div className="docview-noprint mb-2 flex min-h-8 flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs text-muted">
        {hasNotes && (
          <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
            <MessagesSquare size={14} aria-hidden />
            {openCount} open {openCount === 1 ? "note" : "notes"}
          </span>
        )}
        {resolvedCount > 0 && (
          <button type="button" onClick={() => setShowResolved((v) => !v)} className="rounded px-1 py-0.5 whitespace-nowrap hover:bg-subtle hover:text-fg" aria-pressed={showResolved}>
            {showResolved ? "Hide" : "Show"} resolved ({resolvedCount})
          </button>
        )}
        <span className="ml-auto flex items-center gap-0.5 whitespace-nowrap">
          {pageNotes && can.comment && !editing && !composing && (
            <Button size="sm" variant="ghost" icon={<MessageSquarePlus size={14} />} onClick={addNote}>
              Add a note
            </Button>
          )}
          <button type="button" onClick={() => setCollapsed(true)} className="rounded p-1 hover:bg-subtle hover:text-fg" aria-label="Hide notes" aria-expanded title="Hide notes">
            <ChevronsRight size={14} aria-hidden />
          </button>
        </span>
      </div>
    )
  ) : (
    <div className="docview-noprint mb-2 flex items-center gap-1.5 text-xs text-muted">
      <MessagesSquare size={14} aria-hidden />
      <span>{lite ? `${openCount} open ${openCount === 1 ? "note" : "notes"}` : `${openCount} open`}</span>
      {resolvedCount > 0 && (
        <button type="button" onClick={() => setShowResolved((v) => !v)} className="inline-flex items-center gap-1 rounded px-1 py-0.5 hover:bg-subtle hover:text-fg" aria-pressed={showResolved}>
          {showResolved ? <EyeOff size={12} aria-hidden /> : <Eye size={12} aria-hidden />}
          {showResolved ? "Hide" : "Show"} resolved ({resolvedCount})
        </button>
      )}
      <button
        type="button"
        onClick={() => {
          setCollapsed(true);
        }}
        className="ml-auto rounded p-1 hover:bg-subtle hover:text-fg"
        aria-label={`Hide ${notesLabel}`}
        aria-expanded
        title={`Hide ${notesLabel}`}
      >
        <ChevronsRight size={14} aria-hidden />
      </button>
    </div>
  );

  const marginCol = commentsOn && mode !== "compact" && (
    <aside aria-label={lite ? "Notes" : "Comments"} className={clsx("docview-noprint relative min-w-0", collapsed ? "w-9" : "")}>
      {collapsed ? (
        <button
          type="button"
          onClick={() => {
            setCollapsed(false);
          }}
          className="sticky top-20 flex w-9 flex-col items-center gap-1 rounded-lg border border-line bg-surface py-2 text-xs text-muted shadow-sm hover:text-fg"
          aria-label={`Show ${notesLabel} (${openCount} open)`}
          aria-expanded={false}
          title={`Show ${notesLabel}`}
        >
          <ChevronsLeft size={14} aria-hidden />
          <MessageSquare size={14} aria-hidden />
          <span className="font-medium tabular-nums">{openCount}</span>
        </button>
      ) : (
        <>
          {marginHeader}
          <div ref={marginRef} className="relative" style={{ minHeight: Math.max(lite ? 0 : rootHeight, ...[...tops].map(([id, t]) => t + (heights.get(id) ?? 110))) }}>
            {listedBlock}
            {visible.map((c) => {
              const top = tops.get(c.id);
              if (top === undefined || !hits.has(c.id)) return null;
              return card(c, { style: { position: "absolute", top, left: 0, right: 0, zIndex: activeId === c.id ? 10 : 1 }, refFn: cardRef(c.id) });
            })}
            {draft && hits.has("__draft__") && draftCard({ position: "absolute", top: tops.get("__draft__") ?? 0, left: 0, right: 0, zIndex: 20 }, cardRef("__draft__"))}
            {draft && !hits.has("__draft__") && draftCard()}
            {!roots.length && !draft && can.comment && hasText && !(lite && (listed.length > 0 || composing || !pageNotes)) && (
              <p className="text-xs text-muted">{lite ? "Select text to add a note." : "Select text to comment on it."}</p>
            )}
          </div>
          {detached.length > 0 && (
            <section className="mt-6 space-y-2" aria-label={lite ? "Detached notes" : "Detached comments"}>
              <SectionTitle>{lite ? "Detached notes" : "Detached comments"} ({detached.length})</SectionTitle>
              <p className="text-xs text-muted">The text these {notesLabel} were about was changed or removed.</p>
              {detached.map((c) => card(c, { detached: true }))}
            </section>
          )}
        </>
      )}
    </aside>
  );

  // the bottom sheet (phones) / drawer (narrow containers)
  const sorted = [...visible].sort((a, b) => {
    const ra = hits.get(a.id)?.range;
    const rb = hits.get(b.id)?.range;
    if (ra && rb) return ra.compareBoundaryPoints(Range.START_TO_START, rb);
    return ra ? -1 : rb ? 1 : 0;
  });
  // Lite, narrow: the notes as a list below the text, in reading order
  const belowItems = [...listedVisible, ...sorted];
  const below = notesBelow && (belowItems.length > 0 || !!draft || composing) && (
    <section ref={belowRef} aria-label="Notes" className="docview-noprint mt-5 space-y-2.5 border-t border-line pt-4">
      <div className="flex items-center gap-2 text-xs text-muted">
        <MessagesSquare size={14} aria-hidden />
        <span>
          {openCount} open {openCount === 1 ? "note" : "notes"}
        </span>
        {resolvedCount > 0 && (
          <button type="button" onClick={() => setShowResolved((v) => !v)} className="ml-auto rounded px-1 py-0.5 hover:bg-subtle hover:text-fg" aria-pressed={showResolved}>
            {showResolved ? "Hide" : "Show"} resolved ({resolvedCount})
          </button>
        )}
      </div>
      {draft && draftCard()}
      {composer}
      {belowItems.map((c) => card(c, { showQuote: true, detached: !!c.anchor && roots.includes(c) && !hits.has(c.id) }))}
    </section>
  );

  const sheet = sheetActive && (
    <div ref={sheetRef} className="docview-noprint fixed inset-0 z-50" role="dialog" aria-modal="true" aria-label="Comments">
      <div
        className="absolute inset-0 bg-black/30"
        onClick={() => {
          setSheetOpen(false);
          setActiveId(null);
        }}
      />
      <div className="docview-sheet absolute inset-x-0 bottom-0 flex max-h-[80vh] flex-col rounded-t-2xl border-t border-line bg-bg shadow-2xl sm:inset-y-0 sm:right-0 sm:left-auto sm:max-h-none sm:w-[26rem] sm:rounded-none sm:border-t-0 sm:border-l">
        <div className="flex items-center px-4 pt-2.5 pb-1 sm:hidden">
          <span className="mx-auto h-1 w-10 rounded-full bg-line-strong" aria-hidden />
        </div>
        <div className="flex items-center gap-2 border-b border-line px-4 py-2.5">
          <h2 className="text-sm font-semibold">Comments</h2>
          <span className="text-xs text-muted">{openCount} open</span>
          {resolvedCount > 0 && (
            <button type="button" onClick={() => setShowResolved((v) => !v)} className="text-xs text-accent hover:underline">
              {showResolved ? "Hide" : "Show"} resolved ({resolvedCount})
            </button>
          )}
          <button
            type="button"
            onClick={() => {
              setSheetOpen(false);
              setActiveId(null);
            }}
            className="ml-auto rounded p-1 text-muted hover:bg-subtle hover:text-fg"
            aria-label="Close comments"
          >
            <X size={16} />
          </button>
        </div>
        <div className="min-h-0 flex-1 space-y-2.5 overflow-y-auto px-4 pt-3 pb-6">
          {draft && draftCard()}
          {sorted.map((c) => card(c, { showQuote: true, detached: !hits.has(c.id) }))}
          {!sorted.length && !draft && <p className="py-6 text-center text-sm text-muted">{can.comment ? "No comments yet. Select text to comment on it." : "No comments yet."}</p>}
        </div>
      </div>
    </div>
  );

  const grid =
    mode === "full"
      ? narrowFull
        ? clsx("grid gap-5", commentsOn ? (collapsed ? "grid-cols-[9rem_minmax(0,1fr)_2.25rem]" : "grid-cols-[9rem_minmax(0,1fr)_15.5rem]") : "grid-cols-[9rem_minmax(0,1fr)_9rem]")
        : clsx("grid gap-6", commentsOn ? (collapsed ? "grid-cols-[11rem_minmax(0,1fr)_2.25rem]" : "grid-cols-[11rem_minmax(0,1fr)_17.5rem]") : "grid-cols-[11rem_minmax(0,1fr)_11rem]")
      : mode === "margin" && commentsOn
        ? clsx("grid gap-5", collapsed ? "grid-cols-[minmax(0,1fr)_2.25rem]" : lite && width >= 1000 ? "gap-8 grid-cols-[minmax(0,1fr)_17.5rem]" : "grid-cols-[minmax(0,1fr)_15.5rem]")
        : "block";

  return (
    <div ref={containerRef} className={clsx("docview min-w-0", className)}>
      {!editing && <EditingWarning viewers={others} meEditing={false} />}
      {editing && <EditingWarning viewers={others} meEditing />}
      {(others.some((v) => v.editing) ? <div className="h-3" /> : null)}
      <div className={grid}>
        {mode === "full" && (
          <div className="docview-noprint min-w-0">
            <div className="sticky top-20 max-h-[calc(100vh-6rem)] overflow-y-auto pr-1">{!editing && <Outline items={outline} />}</div>
          </div>
        )}
        <div ref={pageColRef} className="relative min-w-0">
          {toolbarRow}
          {page}
          {toolbar && (can.comment || true) && !editing && (
            <SelectionToolbar
              top={toolbar.top}
              left={toolbar.left}
              canComment={commentsOn && can.comment}
              canSuggest={commentsOn && can.comment && !can.guest && suggestOk}
              noun={noun}
              onComment={() => startDraft("comment")}
              onSuggest={() => startDraft("suggest")}
              onCopyLink={async () => {
                const el = sectionEl(keyOf(secs[toolbar.sec]?.field));
                if (!el) return;
                await navigator.clipboard?.writeText(linkToHere(el, toolbar.anchor, toolbar.node)).catch(() => undefined);
              }}
            />
          )}
          {pageComments && ref && general.length + (can.comment ? 1 : 0) > 0 && (
            <PageComments
              projectSlug={projectSlug}
              shareToken={shareToken}
              target={ref}
              general={general}
              replies={replies}
              can={can}
              card={(c) => card(c)}
            />
          )}
          {below}
        </div>
        {mode === "full" && !commentsOn && <div />}
        {marginCol}
      </div>
      {sheet}
      {commentsQ.error && !shareToken && (
        <p className="docview-noprint mt-2 text-xs text-danger">
          {lite ? "Notes" : "Comments"} could not be loaded: {errorMessage(commentsQ.error)}
        </p>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- comments on the whole page

function PageComments({
  projectSlug,
  shareToken,
  target,
  general,
  can,
  card,
}: {
  projectSlug: string;
  shareToken?: string;
  target: { type: string; id: string };
  general: DocComment[];
  replies: Map<string, DocComment[]>;
  can: Abilities;
  card: (c: DocComment) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <section className="docview-noprint mt-6 space-y-2.5" aria-label="Comments on the whole page">
      <SectionTitle icon={<MessageSquare size={13} aria-hidden />}>Comments on the whole page ({general.length})</SectionTitle>
      {general.map((c) => card(c))}
      {can.comment &&
        (open ? (
          <DraftLikeComposer projectSlug={projectSlug} shareToken={shareToken} target={target} guest={can.guest} onDone={() => setOpen(false)} />
        ) : (
          <Button size="sm" variant="secondary" icon={<MessageSquare size={14} />} onClick={() => setOpen(true)}>
            Add a comment
          </Button>
        ))}
      {!can.comment && !general.length && <p className="text-sm text-muted">No comments.</p>}
      {!can.comment && !shareToken && (
        <p className="text-xs text-muted">
          <Link to={`/login?next=${encodeURIComponent(window.location.pathname)}`} className="text-accent hover:underline">
            Log in
          </Link>{" "}
          to comment.
        </p>
      )}
    </section>
  );
}

function DraftLikeComposer({ projectSlug, shareToken, target, guest, onDone }: { projectSlug: string; shareToken?: string; target: { type: string; id: string }; guest: boolean; onDone: () => void }) {
  const [text, setText] = useState("");
  const [name, setName] = useState(readGuestName);
  const add = useAddDocComment(projectSlug, target.type, target.id, shareToken);
  const ok = !!text.trim() && (!guest || !!name.trim());
  const submit = () => {
    if (!ok || add.isPending) return;
    if (guest) saveGuestName(name.trim());
    add.mutate({ body: text, ...(guest ? { guest_name: name.trim() } : {}) }, { onSuccess: () => (setText(""), onDone()) });
  };
  return (
    <div className="space-y-2 rounded-lg border border-line bg-surface p-3">
      {guest && <GuestName value={name} onChange={setName} />}
      <CommentInput projectSlug={projectSlug} guest={guest} value={text} onChange={setText} onSubmit={submit} onCancel={onDone} placeholder="Write a comment…" label="New comment" rows={3} autoFocus />
      {add.error && <p className="text-xs text-danger">{errorMessage(add.error)}</p>}
      <div className="flex justify-end gap-1.5">
        <Button size="sm" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        <Button size="sm" variant="primary" loading={add.isPending} disabled={!ok} onClick={submit}>
          Comment
        </Button>
      </div>
    </div>
  );
}

