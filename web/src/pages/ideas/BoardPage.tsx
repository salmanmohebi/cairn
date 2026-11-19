/** A brainstorm board: canvas of sticky notes (@xyflow/react), fast entry, clusters, dot voting,
 *  results, promote to idea, and live updates by polling (module I). */
import "@xyflow/react/dist/style.css";
import { Background, BackgroundVariant, Controls, ReactFlow, ReactFlowProvider, useNodesState, useReactFlow, type Node, type NodeProps } from "@xyflow/react";
import { useQueryClient } from "@tanstack/react-query";
import clsx from "clsx";
import { ArrowUpRight, Ellipsis, Layers, LayoutGrid, Lightbulb, Minus, Pencil, Plus, Settings, StickyNote, Tag, Trash, Trophy, Wifi, WifiOff } from "lucide-react";
import { createContext, memo, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { ApiError, errorMessage } from "@/api/client";
import { useCanContribute, useCanWrite, useMe, useProjectSlug } from "@/api/core";
import {
  BOARD_STATUS_LABELS,
  boardKey,
  fetchBoardChanges,
  NOTE_COLORS,
  useBoard,
  useBoardMutations,
  useDeleteBoard,
  type BoardDetail,
  type BoardNote,
  type BoardStatus,
  type Cluster,
  type NoteColor,
} from "@/api/ideas";
import { Avatar, actorName, Button, ButtonLink, CommentsPanel, EmptyState, ErrorBox, Markdown, Menu, Modal, PageHeader, PageSpinner, Reactions, StatusBadge, Tabs, TimeAgo, useTabParam } from "@/components";
import { BoardForm, boardFormToInput, boardToForm, type BoardFormValues } from "./BoardForm";
import { NOTE_STYLES, useIsDark } from "./shared";
import { prefersReducedMotion } from "@/components/motion";

const POLL_MS = 2500;
const NOTE_W = 200;
/** Fit the whole board on open and with the fit button, also on a phone (small zoom allowed). */
const BOARD_FIT = { padding: 0.12, maxZoom: 1.1, minZoom: 0.25 };

export default function BoardPage() {
  const slug = useProjectSlug();
  const { boardId = "" } = useParams();
  const { data: board, isLoading, error } = useBoard(slug, boardId);
  const live = useBoardPolling(slug, boardId, board?.cursor, !!board);

  if (isLoading) return <PageSpinner label="Loading board…" />;
  if (error || !board) {
    const missing = error instanceof ApiError && error.status === 404;
    return missing ? (
      <EmptyState title="Board not found" action={<ButtonLink to={`/p/${slug}/boards`}>Back to boards</ButtonLink>}>
        This board does not exist in this project. It may have been deleted.
      </EmptyState>
    ) : (
      <ErrorBox error={error ?? "Could not load the board."} />
    );
  }
  return <BoardView slug={slug} board={board} live={live} />;
}

// ---------------------------------------------------------------- live updates

/** Poll the cheap /changes endpoint; reload the board when something changed. */
function useBoardPolling(slug: string, id: string, cursor: number | undefined, enabled: boolean): boolean {
  const qc = useQueryClient();
  const cursorRef = useRef<number | undefined>(cursor);
  const [live, setLive] = useState(true);
  useEffect(() => {
    if (cursor !== undefined && (cursorRef.current === undefined || cursor > cursorRef.current)) cursorRef.current = cursor;
  }, [cursor]);
  useEffect(() => {
    if (!enabled || !id) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const ctrl = new AbortController();
    const schedule = () => {
      if (!stopped) timer = setTimeout(tick, POLL_MS);
    };
    const tick = async () => {
      if (document.hidden || cursorRef.current === undefined) return schedule();
      try {
        const ch = await fetchBoardChanges(slug, id, cursorRef.current, ctrl.signal);
        setLive(true);
        if (ch.changed) await qc.invalidateQueries({ queryKey: boardKey(slug, id) });
        if (cursorRef.current === undefined || ch.cursor > cursorRef.current) cursorRef.current = ch.cursor;
      } catch (e) {
        if (ctrl.signal.aborted) return;
        if (e instanceof ApiError && e.status === 404) qc.invalidateQueries({ queryKey: boardKey(slug, id) });
        setLive(false);
      }
      schedule();
    };
    const onVisible = () => {
      if (!document.hidden && !stopped) {
        clearTimeout(timer);
        void tick();
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    schedule();
    return () => {
      stopped = true;
      clearTimeout(timer);
      ctrl.abort();
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [slug, id, enabled, qc]);
  return live;
}

// ---------------------------------------------------------------- page

type Actions = ReturnType<typeof useBoardMutations>;

type BoardCtxValue = {
  slug: string;
  board: BoardDetail;
  canWrite: boolean; // editor or owner: board settings, status, promote
  canManage: boolean; // editor or owner and board not closed: arrange, promote clusters
  canAdd: boolean; // commenter or higher and board not closed: add notes
  canChange: (note: BoardNote) => boolean; // canAdd, and the note is mine (or I am an editor/owner)
  canVote: boolean; // commenter or higher and board is voting
  manager: boolean; // canWrite: may change every note, not only own ones
  editingId: string | null;
  setEditingId: (id: string | null) => void;
  actions: Actions;
  clusterNames: string[];
};
const BoardCtx = createContext<BoardCtxValue | null>(null);
function useBoardCtx(): BoardCtxValue {
  const v = useContext(BoardCtx);
  if (!v) throw new Error("BoardCtx missing");
  return v;
}

function BoardView({ slug, board, live }: { slug: string; board: BoardDetail; live: boolean }) {
  const canWrite = useCanWrite(slug);
  const canContribute = useCanContribute(slug);
  const myId = useMe().data?.user?.id ?? null;
  const actions = useBoardMutations(slug, board.id);
  const [tab, setTab] = useTabParam("canvas", "view");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [settings, setSettings] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const open = board.status !== "closed";
  const canManage = canWrite && open;
  const canAdd = canContribute && open;
  const canVote = canContribute && board.status === "voting";
  // Commenters may change only their own notes; editors and owners any note (the API checks the same).
  const canChange = useCallback((note: BoardNote) => canAdd && (canWrite || (!!myId && note.created_by.user?.id === myId)), [canAdd, canWrite, myId]);
  const clusterNames = useMemo(() => board.clusters.map((c) => c.name).filter(Boolean), [board.clusters]);
  const ctx: BoardCtxValue = { slug, board, canWrite, canManage, canAdd, canChange, canVote, manager: canWrite, editingId, setEditingId, actions, clusterNames };
  const anyError = actions.updateNote.error || actions.addNote.error || actions.vote.error || actions.update.error || actions.promote.error || actions.deleteNote.error || actions.arrange.error;

  return (
    <BoardCtx.Provider value={ctx}>
      <PageHeader
        breadcrumbs={[{ label: "Brainstorm", to: `/p/${slug}/boards` }, { label: board.title }]}
        title={board.title}
        badges={
          <>
            <StatusBadge status={board.status} />
            <span className="text-xs text-muted">
              {plural(board.note_count, "note")} · {plural(board.vote_count, "vote")} · started by {actorName(board.created_by)} <TimeAgo date={board.created_at} />
            </span>
            {board.closes_at && board.status !== "closed" && (
              <span className="text-xs text-muted">
                · closes <TimeAgo date={board.closes_at} />
              </span>
            )}
            <span className={clsx("inline-flex items-center gap-1 text-xs", live ? "text-ok" : "text-warn")} title={live ? "Live: changes by others show up in a few seconds" : "Offline: trying to reconnect"}>
              {live ? <Wifi size={12} /> : <WifiOff size={12} />}
              {live ? "Live" : "Reconnecting…"}
            </span>
          </>
        }
        actions={
          canWrite && (
            <>
              <StatusSwitch board={board} onChange={(s) => actions.update.mutate({ status: s })} loading={actions.update.isPending} />
              <Menu
                label="Board actions"
                trigger={
                  <span className="inline-flex h-9 w-9 items-center justify-center rounded-md border border-line bg-surface text-muted hover:bg-subtle hover:text-fg">
                    <Ellipsis size={16} />
                  </span>
                }
                items={[
                  { label: "Edit board", icon: <Settings size={14} />, onClick: () => setSettings(true) },
                  ...(canManage ? [{ label: "Arrange notes by cluster", icon: <LayoutGrid size={14} />, onClick: () => actions.arrange.mutate() }] : []),
                  { divider: true },
                  { label: "Delete board", icon: <Trash size={14} />, danger: true, onClick: () => setConfirmDelete(true) },
                ]}
              />
            </>
          )
        }
      />

      {board.prompt.trim() && (
        <div className="mb-4 rounded-lg border-l-4 border-accent bg-accent-soft/50 px-4 py-2.5">
          <Markdown projectSlug={slug} compact>
            {board.prompt}
          </Markdown>
        </div>
      )}

      <Tabs
        className="mb-3"
        tabs={[
          { id: "canvas", label: "Board", icon: <StickyNote size={14} /> },
          { id: "results", label: "Results", icon: <Trophy size={14} />, count: board.vote_count || undefined },
          { id: "comments", label: "Discussion", icon: <Layers size={14} /> },
        ]}
        value={tab}
        onChange={setTab}
      />

      {anyError && <ErrorBox className="mb-3" error={errorMessage(anyError)} />}

      {tab === "canvas" && (
        <>
          <VotingBar board={board} canVote={canVote} />
          {canAdd && <FastEntry />}
          <ReactFlowProvider>
            <Canvas />
          </ReactFlowProvider>
          {board.status === "closed" && <p className="mt-2 text-xs text-muted">This board is closed. Notes are read-only. See the Results tab, or open the board again to change it.</p>}
        </>
      )}
      {tab === "results" && <Results />}
      {tab === "comments" && (
        <div className="max-w-3xl space-y-6">
          <Reactions projectSlug={slug} targetType="board" targetId={board.id} />
          <CommentsPanel projectSlug={slug} targetType="board" targetId={board.id} />
        </div>
      )}

      <EditBoardModal slug={slug} board={board} open={settings} onClose={() => setSettings(false)} />
      <DeleteBoardModal slug={slug} board={board} open={confirmDelete} onClose={() => setConfirmDelete(false)} />
    </BoardCtx.Provider>
  );
}

function StatusSwitch({ board, onChange, loading }: { board: BoardDetail; onChange: (s: BoardStatus) => void; loading: boolean }) {
  const items: { s: BoardStatus; label: string; help: string }[] = [
    { s: "open", label: "Collect", help: "Everyone adds and groups notes." },
    { s: "voting", label: "Vote", help: `Everyone gets ${board.votes_per_person} dots to vote.` },
    { s: "closed", label: "Close", help: "Freeze the board and keep the results." },
  ];
  return (
    <div className={clsx("inline-flex rounded-md border border-line bg-subtle p-0.5", loading && "opacity-70")} role="radiogroup" aria-label="Board status">
      {items.map(({ s, label, help }) => (
        <button
          key={s}
          type="button"
          role="radio"
          aria-checked={board.status === s}
          title={help}
          disabled={loading}
          onClick={() => board.status !== s && onChange(s)}
          className={clsx("rounded px-3 py-1 text-sm", board.status === s ? "bg-surface font-medium text-fg shadow-xs" : "text-muted hover:text-fg")}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

function VotingBar({ board, canVote }: { board: BoardDetail; canVote: boolean }) {
  if (board.status !== "voting") return null;
  return (
    <div className="mb-3 flex flex-wrap items-center gap-3 rounded-lg border border-violet/30 bg-violet-soft px-3 py-2 text-sm text-violet">
      <span className="font-medium">Voting is open.</span>
      {canVote ? (
        <>
          <span className="inline-flex items-center gap-1" role="img" aria-label={`${board.my_votes_left} of ${board.votes_per_person} votes left`}>
            {Array.from({ length: board.votes_per_person }).map((_, i) => (
              <span key={i} className={clsx("h-3 w-3 rounded-full border border-violet", i < board.my_votes_left ? "bg-violet" : "bg-transparent opacity-50")} />
            ))}
          </span>
          <span>
            {board.my_votes_left} of {board.votes_per_person} votes left. Use + and − on a note. You can put several dots on one note.
          </span>
        </>
      ) : (
        <span>You can see the votes. You need the commenter role or higher to vote.</span>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- fast entry

function FastEntry() {
  const { actions, clusterNames, board } = useBoardCtx();
  const [text, setText] = useState("");
  const [color, setColor] = useState<NoteColor>("yellow");
  const [cluster, setCluster] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const listId = `clusters-${board.id}`;
  const add = () => {
    const t = text.trim();
    if (!t) return;
    actions.addNote.mutate({ text: t, color, cluster: cluster.trim() });
    setText("");
    input.current?.focus();
  };
  return (
    <form
      className="mb-3 flex flex-wrap items-center gap-2 rounded-lg border border-line bg-surface p-2"
      onSubmit={(e) => {
        e.preventDefault();
        add();
      }}
    >
      <ColorPicker value={color} onChange={setColor} />
      <input
        ref={input}
        aria-label="New note"
        className="h-9 min-w-0 flex-1 basis-full rounded-md sm:basis-48 border border-line bg-bg px-3 text-sm text-fg placeholder:text-muted focus:border-accent focus:outline-none"
        placeholder="Type a note and press Enter…"
        value={text}
        maxLength={2000}
        onChange={(e) => setText(e.target.value)}
      />
      <input
        aria-label="Cluster for new notes"
        list={listId}
        className="h-9 w-32 rounded-md border border-line bg-bg px-2 text-sm text-fg placeholder:text-muted focus:border-accent focus:outline-none sm:w-40"
        placeholder="Cluster"
        title="Optional: a group name for the new notes"
        value={cluster}
        maxLength={200}
        onChange={(e) => setCluster(e.target.value)}
      />
      <datalist id={listId}>
        {clusterNames.map((c) => (
          <option key={c} value={c} />
        ))}
      </datalist>
      {/* no loading state here: a disabled submit button would block the next Enter while saving */}
      <Button type="submit" variant="primary" icon={<Plus size={15} />} disabled={!text.trim()}>
        Add
      </Button>
    </form>
  );
}

function ColorPicker({ value, onChange, size = "md" }: { value: NoteColor; onChange: (c: NoteColor) => void; size?: "sm" | "md" }) {
  return (
    <div className="nodrag nopan flex items-center gap-1" role="radiogroup" aria-label="Note color">
      {NOTE_COLORS.map((c) => (
        <button
          key={c}
          type="button"
          role="radio"
          aria-checked={value === c}
          aria-label={NOTE_STYLES[c].label}
          title={NOTE_STYLES[c].label}
          onClick={(e) => {
            e.stopPropagation();
            onChange(c);
          }}
          className={clsx("rounded-full border border-black/10 transition-transform", NOTE_STYLES[c].dot, size === "sm" ? "h-4 w-4" : "h-5 w-5", value === c ? "scale-110 ring-2 ring-accent ring-offset-1 ring-offset-surface" : "hover:scale-110")}
        />
      ))}
    </div>
  );
}

// ---------------------------------------------------------------- canvas

type StickyData = { note: BoardNote; focused: boolean };
type StickyNodeType = Node<StickyData, "sticky">;
type ClusterData = { cluster: Cluster };
type ClusterNodeType = Node<ClusterData, "cluster">;
type BoardNodeType = StickyNodeType | ClusterNodeType;

const nodeTypes = { sticky: memo(StickyNodeView), cluster: memo(ClusterLabelView) };

function clusterNodes(notes: BoardNote[], clusters: Cluster[]): ClusterNodeType[] {
  const out: ClusterNodeType[] = [];
  for (const c of clusters) {
    if (!c.name) continue;
    const ns = notes.filter((n) => n.cluster === c.name);
    if (!ns.length) continue;
    const x = Math.min(...ns.map((n) => n.x));
    const y = Math.min(...ns.map((n) => n.y));
    out.push({ id: `cluster:${c.name}`, type: "cluster", position: { x, y: y - 40 }, data: { cluster: c }, draggable: false, selectable: false, focusable: false, zIndex: 0 });
  }
  return out;
}

function Canvas() {
  const { board, canAdd, canChange, manager, actions, setEditingId } = useBoardCtx();
  const dark = useIsDark();
  const flow = useReactFlow();
  const [params, setParams] = useSearchParams();
  const focusNote = params.get("note");
  const [nodes, setNodes, onNodesChange] = useNodesState<BoardNodeType>([]);
  const pendingMoves = useRef(new Set<string>());
  const focused = useRef<string | null>(null);

  // Sync server notes into the canvas, but keep local positions while a drag or save is in flight.
  useEffect(() => {
    setNodes((prev) => {
      const byId = new Map(prev.map((n) => [n.id, n]));
      const stickies: StickyNodeType[] = board.notes.map((note) => {
        const p = byId.get(note.id) as StickyNodeType | undefined;
        const keep = p && (p.dragging || pendingMoves.current.has(note.id));
        return {
          id: note.id,
          type: "sticky",
          position: keep ? p.position : { x: note.x, y: note.y },
          data: { note, focused: note.id === focusNote },
          selected: p?.selected ?? false,
          draggable: canChange(note),
          zIndex: 1,
        };
      });
      return [...clusterNodes(board.notes, board.clusters), ...stickies];
    });
  }, [board.notes, board.clusters, canChange, focusNote, setNodes]);

  // ?note=<id>: center on that note once
  useEffect(() => {
    if (!focusNote || focused.current === focusNote) return;
    const n = board.notes.find((x) => x.id === focusNote);
    if (!n) return;
    focused.current = focusNote;
    const t = setTimeout(() => flow.setCenter(n.x + NOTE_W / 2, n.y + 60, { zoom: 1.1, duration: prefersReducedMotion() ? 0 : 400 }), 150);
    return () => clearTimeout(t);
  }, [focusNote, board.notes, flow]);

  const onDragStop = useCallback(
    (_e: unknown, _node: BoardNodeType, dragged: BoardNodeType[]) => {
      for (const n of dragged) {
        if (n.type !== "sticky") continue;
        const note = (n.data as StickyData).note;
        const x = Math.round(n.position.x * 10) / 10;
        const y = Math.round(n.position.y * 10) / 10;
        if (Math.abs(note.x - x) < 0.5 && Math.abs(note.y - y) < 0.5) continue;
        pendingMoves.current.add(n.id);
        actions.updateNote.mutate({ noteId: n.id, patch: { x, y } }, { onSettled: () => pendingMoves.current.delete(n.id) });
      }
    },
    [actions.updateNote],
  );

  const onPaneClick = useCallback(
    (e: React.MouseEvent) => {
      setEditingId(null);
      if (focusNote) {
        const next = new URLSearchParams(params);
        next.delete("note");
        setParams(next, { replace: true });
      }
      if (!canAdd || e.detail !== 2) return;
      // double-click on empty canvas: add a note right there and start typing
      const pos = flow.screenToFlowPosition({ x: e.clientX, y: e.clientY });
      actions.addNote.mutate(
        { text: "New note", x: Math.round(pos.x - NOTE_W / 2), y: Math.round(pos.y - 30) },
        { onSuccess: (n) => setEditingId(n.id) },
      );
    },
    [canAdd, flow, actions.addNote, setEditingId, focusNote, params, setParams],
  );

  return (
    <div className="relative h-[calc(100dvh-18rem)] min-h-[420px] w-full overflow-hidden rounded-lg border border-line bg-subtle/40">
      <ReactFlow
        nodes={nodes}
        onNodesChange={onNodesChange}
        nodeTypes={nodeTypes}
        onNodeDragStop={onDragStop}
        onPaneClick={onPaneClick}
        fitView
        fitViewOptions={BOARD_FIT}
        minZoom={0.2}
        maxZoom={2}
        zoomOnDoubleClick={false}
        deleteKeyCode={null}
        selectionKeyCode={null}
        multiSelectionKeyCode="Shift"
        nodesConnectable={false}
        nodeDragThreshold={3}
        forceColorMode={dark ? "dark" : "light"}
        proOptions={{ hideAttribution: true }}
      >
        <Background variant={BackgroundVariant.Dots} gap={24} size={1.2} />
        <Controls showInteractive={false} position="bottom-right" fitViewOptions={BOARD_FIT} />
      </ReactFlow>
      {board.notes.length === 0 && (
        <div className="pointer-events-none absolute inset-0 flex items-center justify-center p-6 text-center">
          <div className="max-w-sm text-sm text-muted">
            <StickyNote className="mx-auto mb-2 h-8 w-8" />
            {canAdd ? "No notes yet. Type one in the box above and press Enter, or double-click here." : "No notes on this board yet."}
          </div>
        </div>
      )}
      {canAdd && board.notes.length > 0 && (
        <p className="pointer-events-none absolute bottom-2 left-3 hidden text-xs text-muted sm:block">
          {manager ? "Drag to move · double-click a note to edit · double-click the canvas to add" : "Drag your notes to move them · double-click your note to edit · double-click the canvas to add"}
        </p>
      )}
    </div>
  );
}

function StickyNodeView({ id, data, selected }: NodeProps<StickyNodeType>) {
  const { slug, canChange, canWrite, canVote, board, editingId, setEditingId, actions, clusterNames } = useBoardCtx();
  const note = data.note;
  const canEdit = canChange(note);
  const editing = editingId === id;
  const [mode, setMode] = useState<"none" | "cluster">("none");
  const style = NOTE_STYLES[note.color] ?? NOTE_STYLES.yellow;
  const showVotes = board.status !== "open" || note.votes > 0;
  const save = (patch: Parameters<Actions["updateNote"]["mutate"]>[0]["patch"]) => actions.updateNote.mutate({ noteId: id, patch });
  const voteBusy = actions.vote.isPending && actions.vote.variables?.noteId === id;

  return (
    <div
      className={clsx(
        "group relative flex min-h-[120px] w-[200px] flex-col rounded-md border p-2.5 text-left shadow-sm transition-shadow",
        style.card,
        selected && "shadow-lg ring-2 ring-accent",
        data.focused && !selected && "ring-2 ring-info",
      )}
      onDoubleClick={(e) => {
        if (!canEdit) return;
        e.stopPropagation();
        setEditingId(id);
      }}
    >
      {selected && canEdit && !editing && (
        <div className="nodrag nopan absolute bottom-full left-0 z-10 mb-1.5 flex items-center gap-1 rounded-md border border-line bg-surface p-1 text-fg shadow-md">
          {mode === "cluster" ? (
            <ClusterInput
              initial={note.cluster}
              options={clusterNames}
              onDone={(v) => {
                setMode("none");
                if (v !== null && v !== note.cluster) save({ cluster: v });
              }}
            />
          ) : (
            <>
              <ColorPicker size="sm" value={note.color} onChange={(c) => save({ color: c })} />
              <span className="mx-0.5 h-4 w-px bg-line" />
              <ToolButton label="Edit text" onClick={() => setEditingId(id)}>
                <Pencil size={13} />
              </ToolButton>
              <ToolButton label="Set cluster" onClick={() => setMode("cluster")}>
                <Tag size={13} />
              </ToolButton>
              {canWrite && !note.promoted_idea && (
                <ToolButton label="Promote to idea" onClick={() => actions.promote.mutate({ note_id: id })}>
                  <Lightbulb size={13} />
                </ToolButton>
              )}
              <ToolButton label="Delete note" danger onClick={() => actions.deleteNote.mutate(id)}>
                <Trash size={13} />
              </ToolButton>
            </>
          )}
        </div>
      )}

      {note.cluster && (
        <span className="mb-1 inline-flex max-w-full self-start truncate rounded bg-black/5 px-1.5 py-0.5 text-meta font-medium dark:bg-white/10" title={`Cluster: ${note.cluster}`}>
          {note.cluster}
        </span>
      )}

      {editing ? (
        <NoteEditor
          initial={note.text}
          onDone={(text) => {
            setEditingId(null);
            if (text !== null && text.trim() && text.trim() !== note.text) save({ text: text.trim() });
          }}
        />
      ) : (
        <p className="line-clamp-6 flex-1 text-sm leading-snug break-words whitespace-pre-wrap" title={note.text.length > 180 ? note.text : undefined}>
          {note.text}
        </p>
      )}

      <div className="mt-2 flex items-center justify-between gap-1 text-meta opacity-80">
        <span className="inline-flex min-w-0 items-center gap-1" title={actorName(note.created_by)}>
          <Avatar name={note.created_by.agent?.name ?? note.created_by.user?.name ?? "?"} size={14} />
          <span className="truncate">{actorName(note.created_by)}</span>
        </span>
        {note.promoted_idea && (
          <Link to={`/p/${slug}/ideas/${note.promoted_idea.number}`} className="nodrag inline-flex shrink-0 items-center gap-0.5 rounded bg-black/5 px-1 font-medium hover:underline dark:bg-white/10" title={`Promoted to idea #${note.promoted_idea.number}`}>
            <Lightbulb size={11} />#{note.promoted_idea.number}
          </Link>
        )}
      </div>

      {showVotes && (
        <div className="mt-1.5 flex items-center justify-between gap-1 border-t border-black/10 pt-1.5 dark:border-white/10">
          <span className="inline-flex items-center gap-0.5" aria-label={`${note.votes} votes`}>
            {Array.from({ length: Math.min(note.votes, 8) }).map((_, i) => (
              <span key={i} className={clsx("h-2.5 w-2.5 rounded-full", i < note.my_votes ? "bg-violet" : "bg-current opacity-50")} />
            ))}
            <span className="ml-1 text-xs font-semibold tabular-nums">{note.votes}</span>
          </span>
          {canVote && (
            <span className="nodrag nopan inline-flex items-center gap-0.5">
              <VoteButton label="Take back a vote" disabled={note.my_votes === 0 || voteBusy} onClick={() => actions.vote.mutate({ noteId: id, delta: -1 })}>
                <Minus size={12} />
              </VoteButton>
              <VoteButton label="Add a vote" disabled={board.my_votes_left === 0 || voteBusy} onClick={() => actions.vote.mutate({ noteId: id, delta: 1 })}>
                <Plus size={12} />
              </VoteButton>
            </span>
          )}
        </div>
      )}
    </div>
  );
}

function ToolButton({ label, onClick, children, danger }: { label: string; onClick: () => void; children: ReactNode; danger?: boolean }) {
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      onClick={(e) => {
        e.stopPropagation();
        onClick();
      }}
      className={clsx("flex h-6 w-6 items-center justify-center rounded", danger ? "text-muted hover:bg-danger-soft hover:text-danger" : "text-muted hover:bg-subtle hover:text-fg")}
    >
      {children}
    </button>
  );
}

function VoteButton({ label, onClick, disabled, children }: { label: string; onClick: () => void; disabled: boolean; children: ReactNode }) {
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      disabled={disabled}
      onClick={(e) => {
        e.stopPropagation();
        onClick();
      }}
      className="flex h-6 w-6 items-center justify-center rounded-full border border-current/30 bg-white/40 hover:bg-white/80 disabled:opacity-30 dark:bg-black/20 dark:hover:bg-black/40"
    >
      {children}
    </button>
  );
}

function NoteEditor({ initial, onDone }: { initial: string; onDone: (text: string | null) => void }) {
  const [text, setText] = useState(initial);
  const ref = useRef<HTMLTextAreaElement>(null);
  const finished = useRef(false);
  useEffect(() => {
    ref.current?.focus();
    ref.current?.select();
  }, []);
  const finish = (value: string | null) => {
    if (finished.current) return;
    finished.current = true;
    onDone(value);
  };
  return (
    <textarea
      ref={ref}
      aria-label="Note text"
      className="nodrag nopan nowheel min-h-[72px] w-full flex-1 resize-none rounded border border-black/20 bg-white/60 p-1 text-sm leading-snug focus:outline-none dark:border-white/20 dark:bg-black/30"
      value={text}
      maxLength={2000}
      onChange={(e) => setText(e.target.value)}
      onBlur={() => finish(text)}
      onKeyDown={(e) => {
        e.stopPropagation();
        if (e.key === "Enter" && !e.shiftKey) {
          e.preventDefault();
          finish(text);
        }
        if (e.key === "Escape") finish(null);
      }}
    />
  );
}

function ClusterInput({ initial, options, onDone }: { initial: string; options: string[]; onDone: (v: string | null) => void }) {
  const [v, setV] = useState(initial);
  const finished = useRef(false);
  const finish = (value: string | null) => {
    if (finished.current) return;
    finished.current = true;
    onDone(value === null ? null : value.trim());
  };
  const listId = useMemo(() => `cl-${Math.random().toString(36).slice(2)}`, []);
  return (
    <>
      <input
        autoFocus
        list={listId}
        aria-label="Cluster"
        placeholder="Cluster name"
        className="h-6 w-36 rounded border border-line bg-bg px-1.5 text-xs text-fg focus:border-accent focus:outline-none"
        value={v}
        maxLength={200}
        onChange={(e) => setV(e.target.value)}
        onBlur={() => finish(v)}
        onKeyDown={(e) => {
          e.stopPropagation();
          if (e.key === "Enter") finish(v);
          if (e.key === "Escape") finish(null);
        }}
      />
      <datalist id={listId}>
        {options.map((o) => (
          <option key={o} value={o} />
        ))}
      </datalist>
    </>
  );
}

function ClusterLabelView({ data }: NodeProps<ClusterNodeType>) {
  const { slug, canManage, actions } = useBoardCtx();
  const c = data.cluster;
  return (
    <div className="flex w-[200px] items-center gap-1.5 text-sm">
      <Layers size={13} className="shrink-0 text-muted" />
      <span className="min-w-0 truncate font-semibold text-fg" title={c.name}>
        {c.name}
      </span>
      <span className="shrink-0 text-xs text-muted">
        {c.note_count}
        {c.votes > 0 && ` · ${c.votes}★`}
      </span>
      {c.promoted_idea ? (
        <Link to={`/p/${slug}/ideas/${c.promoted_idea.number}`} className="nodrag pointer-events-auto ml-auto shrink-0 text-xs text-accent hover:underline">
          #{c.promoted_idea.number}
        </Link>
      ) : (
        canManage && (
          <button type="button" className="nodrag pointer-events-auto ml-auto shrink-0 rounded p-0.5 text-muted hover:bg-subtle hover:text-accent" title="Promote this cluster to an idea" aria-label={`Promote cluster ${c.name} to an idea`} onClick={() => actions.promote.mutate({ cluster: c.name })}>
            <Lightbulb size={13} />
          </button>
        )
      )}
    </div>
  );
}

// ---------------------------------------------------------------- results

function Results() {
  const { slug, board, canWrite, actions } = useBoardCtx();
  const canPromote = canWrite;
  const ranked = [...board.notes].sort((a, b) => b.votes - a.votes || a.created_at.localeCompare(b.created_at));
  const max = Math.max(1, ...ranked.map((n) => n.votes));
  const clusters = board.clusters.filter((c) => c.name);
  if (board.notes.length === 0) return <EmptyState icon={<Trophy />} title="No notes yet">Add notes on the board first, then vote.</EmptyState>;
  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
      <section>
        <h2 className="mb-2 text-sm font-semibold text-fg">Notes by votes</h2>
        {board.vote_count === 0 && <p className="mb-2 text-sm text-muted">No votes yet. {board.status === "open" ? "Switch the board to Vote when you are ready." : ""}</p>}
        <ol className="divide-y divide-line rounded-lg border border-line bg-surface">
          {ranked.map((n, i) => (
            <li key={n.id} className="flex items-start gap-3 px-3 py-2.5">
              <span className="w-6 shrink-0 pt-0.5 text-right text-sm font-semibold text-muted tabular-nums">{i + 1}</span>
              <span className={clsx("mt-1 h-3 w-3 shrink-0 rounded-sm border border-black/10", NOTE_STYLES[n.color]?.dot)} aria-hidden />
              <div className="min-w-0 flex-1">
                <Link to={`?note=${n.id}`} className="text-sm break-words whitespace-pre-wrap text-fg hover:text-accent">
                  {n.text}
                </Link>
                <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted">
                  {n.cluster && <span className="rounded bg-subtle px-1.5">{n.cluster}</span>}
                  <span>{actorName(n.created_by)}</span>
                  {n.my_votes > 0 && <span className="text-violet">your dots: {n.my_votes}</span>}
                </div>
                <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-subtle">
                  <div className="h-full rounded-full bg-violet" style={{ width: `${(n.votes / max) * 100}%` }} />
                </div>
              </div>
              <div className="flex shrink-0 flex-col items-end gap-1">
                <span className="text-sm font-semibold tabular-nums">{n.votes}</span>
                {n.promoted_idea ? (
                  <Link to={`/p/${slug}/ideas/${n.promoted_idea.number}`} className="inline-flex items-center gap-0.5 text-xs text-accent hover:underline">
                    Idea #{n.promoted_idea.number} <ArrowUpRight size={11} />
                  </Link>
                ) : (
                  canPromote && (
                    <Button size="sm" variant="ghost" icon={<Lightbulb size={12} />} loading={actions.promote.isPending && actions.promote.variables?.note_id === n.id} onClick={() => actions.promote.mutate({ note_id: n.id })}>
                      Promote
                    </Button>
                  )
                )}
              </div>
            </li>
          ))}
        </ol>
      </section>
      <section>
        <h2 className="mb-2 text-sm font-semibold text-fg">Clusters</h2>
        {clusters.length === 0 ? (
          <p className="rounded-lg border border-dashed border-line px-3 py-4 text-sm text-muted">No clusters. Select a note and use the tag button to group it.</p>
        ) : (
          <ul className="divide-y divide-line rounded-lg border border-line bg-surface">
            {clusters.map((c) => (
              <li key={c.name} className="flex items-center gap-2 px-3 py-2 text-sm">
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">{c.name}</span>
                  <span className="text-xs text-muted">
                    {plural(c.note_count, "note")} · {plural(c.votes, "vote")}
                  </span>
                </span>
                {c.promoted_idea ? (
                  <Link to={`/p/${slug}/ideas/${c.promoted_idea.number}`} className="text-xs text-accent hover:underline">
                    Idea #{c.promoted_idea.number}
                  </Link>
                ) : (
                  canPromote && (
                    <Button size="sm" variant="ghost" icon={<Lightbulb size={12} />} loading={actions.promote.isPending && actions.promote.variables?.cluster === c.name} onClick={() => actions.promote.mutate({ cluster: c.name })}>
                      Promote
                    </Button>
                  )
                )}
              </li>
            ))}
          </ul>
        )}
        {actions.promote.data && (
          <p className="mt-3 rounded-lg bg-ok-soft px-3 py-2 text-sm text-ok">
            Created{" "}
            <Link className="font-medium underline" to={`/p/${slug}/ideas/${actions.promote.data.idea.number}`}>
              idea #{actions.promote.data.idea.number}
            </Link>
            .
          </p>
        )}
      </section>
    </div>
  );
}

// ---------------------------------------------------------------- modals

function EditBoardModal({ slug, board, open, onClose }: { slug: string; board: BoardDetail; open: boolean; onClose: () => void }) {
  const { actions } = useBoardCtx();
  const [values, setValues] = useState<BoardFormValues>(() => boardToForm(board));
  useEffect(() => {
    if (open) setValues(boardToForm(board));
    // only when the modal opens
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  const submit = () => {
    if (!values.title.trim()) return;
    actions.update.mutate(boardFormToInput(values), { onSuccess: onClose });
  };
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Edit board"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={actions.update.isPending} disabled={!values.title.trim()} onClick={submit}>
            Save
          </Button>
        </>
      }
    >
      <BoardForm slug={slug} values={values} onChange={setValues} onSubmit={submit} />
      <p className="mt-3 text-xs text-muted">Status: {BOARD_STATUS_LABELS[board.status]}.</p>
    </Modal>
  );
}

function DeleteBoardModal({ slug, board, open, onClose }: { slug: string; board: BoardDetail; open: boolean; onClose: () => void }) {
  const del = useDeleteBoard(slug);
  const navigate = useNavigate();
  return (
    <Modal
      open={open}
      onClose={onClose}
      size="sm"
      title="Delete this board?"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="danger" loading={del.isPending} onClick={() => del.mutate(board.id, { onSuccess: () => navigate(`/p/${slug}/boards`) })}>
            Delete board
          </Button>
        </>
      }
    >
      <p className="text-sm text-muted">
        “{board.title}” and its {board.note_count} notes will be removed. Ideas promoted from it stay. To keep the notes, close the board instead.
      </p>
      {del.error && <ErrorBox className="mt-3" error={errorMessage(del.error)} />}
    </Modal>
  );
}

function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}
