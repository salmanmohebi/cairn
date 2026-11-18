/** Brainstorm boards: list and create (module I). */
import clsx from "clsx";
import { CircleDot, Layers, Lightbulb, Plus, StickyNote, Vote } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { errorMessage } from "@/api/client";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { useBoards, useCreateBoard, type Board, type BoardStatus } from "@/api/ideas";
import { ActorBadge, Button, EmptyState, ErrorBox, Input, Modal, PageHeader, Spinner, StatusBadge, Tabs, TimeAgo, useTabParam } from "@/components";
import { ThinkTabs } from "./shared";
import { BoardForm, type BoardFormValues, boardFormToInput } from "./BoardForm";

export default function BoardsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const navigate = useNavigate();
  const [tab, setTab] = useTabParam("all", "status");
  const [q, setQ] = useState("");
  const [creating, setCreating] = useState(false);
  const { data, isLoading, error } = useBoards(slug, {});
  const all = data?.items ?? [];
  const counts = { open: 0, voting: 0, closed: 0 } as Record<BoardStatus, number>;
  for (const b of all) counts[b.status] += 1;
  const needle = q.trim().toLowerCase();
  const boards = all.filter((b) => (tab === "all" || b.status === tab) && (!needle || b.title.toLowerCase().includes(needle) || b.prompt.toLowerCase().includes(needle)));

  return (
    <div>
      <ThinkTabs slug={slug} active="boards" />
      <PageHeader
        title="Brainstorm boards"
        description="Ask one question, collect many short notes, group them, vote with dots, and promote the best to ideas."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
              New board
            </Button>
          )
        }
      />
      {all.length > 0 && (
        <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
          <Tabs
            className="min-w-0 flex-1"
            tabs={[
              { id: "all", label: "All", count: all.length },
              { id: "open", label: "Open", count: counts.open },
              { id: "voting", label: "Voting", count: counts.voting },
              { id: "closed", label: "Closed", count: counts.closed },
            ]}
            value={tab}
            onChange={setTab}
          />
          <Input aria-label="Filter boards" placeholder="Filter…" value={q} onChange={(e) => setQ(e.target.value)} wrapperClassName="w-full sm:w-56" className="w-full sm:w-56" />
        </div>
      )}
      {error ? (
        <ErrorBox error={error} />
      ) : isLoading ? (
        <div className="flex justify-center py-16">
          <Spinner label="Loading boards…" />
        </div>
      ) : all.length === 0 ? (
        <EmptyState
          icon={<StickyNote />}
          title="No brainstorm boards yet"
          action={
            canWrite && (
              <Button variant="primary" icon={<Plus size={16} />} onClick={() => setCreating(true)}>
                Start a board
              </Button>
            )
          }
        >
          A board is a shared canvas of sticky notes around one question, like “How can we cut the error in spring?”. People and agents add notes at the same time.
        </EmptyState>
      ) : boards.length === 0 ? (
        <EmptyState title="No boards here">Try another tab or filter.</EmptyState>
      ) : (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {boards.map((b) => (
            <BoardCard key={b.id} slug={slug} board={b} />
          ))}
        </div>
      )}
      <NewBoardModal slug={slug} open={creating} onClose={() => setCreating(false)} onCreated={(b) => navigate(`/p/${slug}/boards/${b.id}`)} />
    </div>
  );
}

function BoardCard({ slug, board }: { slug: string; board: Board }) {
  const closed = board.status === "closed";
  return (
    <Link
      to={`/p/${slug}/boards/${board.id}`}
      className={clsx("group flex flex-col rounded-lg border border-line bg-surface p-4 shadow-xs transition-colors hover:border-line-strong focus-visible:outline-2 focus-visible:outline-accent", closed && "opacity-80")}
    >
      <div className="flex items-start justify-between gap-2">
        <h3 className="min-w-0 font-medium text-fg group-hover:text-accent">{board.title}</h3>
        <StatusBadge status={board.status} className="shrink-0" />
      </div>
      {board.prompt && <p className="mt-1 line-clamp-2 text-sm text-muted">{board.prompt.replace(/[#>*_`]/g, "")}</p>}
      {/* a little stack of fake notes as a preview of how full the board is */}
      <div className="mt-3 flex h-6 items-end gap-1" aria-hidden>
        {Array.from({ length: Math.min(board.note_count, 12) }).map((_, i) => (
          <span key={i} className={clsx("h-4 w-4 rounded-sm border", ["border-amber-300 bg-amber-100 dark:border-amber-800 dark:bg-amber-950", "border-sky-300 bg-sky-100 dark:border-sky-800 dark:bg-sky-950", "border-emerald-300 bg-emerald-100 dark:border-emerald-800 dark:bg-emerald-950", "border-pink-300 bg-pink-100 dark:border-pink-800 dark:bg-pink-950"][i % 4])} style={{ transform: `rotate(${((i * 37) % 9) - 4}deg)` }} />
        ))}
        {board.note_count > 12 && <span className="text-xs text-muted">+{board.note_count - 12}</span>}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
        <span className="inline-flex items-center gap-1" title="Notes">
          <StickyNote size={12} /> {board.note_count}
        </span>
        {board.cluster_count > 0 && (
          <span className="inline-flex items-center gap-1" title="Clusters">
            <Layers size={12} /> {board.cluster_count}
          </span>
        )}
        {board.vote_count > 0 && (
          <span className="inline-flex items-center gap-1" title="Votes">
            <Vote size={12} /> {board.vote_count}
          </span>
        )}
        {board.promoted_count > 0 && (
          <span className="inline-flex items-center gap-1" title="Notes promoted to ideas">
            <Lightbulb size={12} /> {board.promoted_count}
          </span>
        )}
        {board.status === "voting" && (
          <span className="inline-flex items-center gap-1 text-violet">
            <CircleDot size={12} /> {board.votes_per_person} dots each
          </span>
        )}
      </div>
      <div className="mt-3 flex items-center justify-between gap-2 border-t border-line pt-2 text-xs text-muted">
        <ActorBadge actor={board.created_by} size="sm" />
        <span>
          Active <TimeAgo date={board.last_activity_at ?? board.updated_at} />
        </span>
      </div>
    </Link>
  );
}

function NewBoardModal({ slug, open, onClose, onCreated }: { slug: string; open: boolean; onClose: () => void; onCreated: (b: Board) => void }) {
  const create = useCreateBoard(slug);
  const empty: BoardFormValues = { title: "", prompt: "", votes_per_person: 3, closes_at: "", status: "open" };
  const [values, setValues] = useState<BoardFormValues>(empty);
  const close = () => {
    setValues(empty);
    create.reset();
    onClose();
  };
  const submit = () => {
    if (!values.title.trim()) return;
    create.mutate(boardFormToInput(values), {
      onSuccess: (b) => {
        close();
        onCreated(b);
      },
    });
  };
  return (
    <Modal
      open={open}
      onClose={close}
      title="New brainstorm board"
      footer={
        <>
          <Button variant="ghost" onClick={close}>
            Cancel
          </Button>
          <Button variant="primary" loading={create.isPending} disabled={!values.title.trim()} onClick={submit}>
            Create board
          </Button>
        </>
      }
    >
      <BoardForm slug={slug} values={values} onChange={setValues} onSubmit={submit} showStatus={false} />
      {create.error && <ErrorBox className="mt-3" error={errorMessage(create.error)} />}
      <p className="mt-3 text-xs text-muted">The board starts open for notes. Switch it to voting when you have enough notes.</p>
    </Modal>
  );
}
