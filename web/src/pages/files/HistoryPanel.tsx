import clsx from "clsx";
import { GitCommitHorizontal, History, RotateCcw } from "lucide-react";
import { useEffect, useState } from "react";
import { errorMessage } from "@/api/client";
import { useFileDiff, useFileHistory, useRestoreFile, type DiffRow, type FileCommit } from "@/api/files";
import { Button, EmptyState, ErrorBox, Modal, PageSpinner, Spinner, TimeAgo, formatDate } from "@/components";

type Compare = "now" | "before";

/** Git history of one file: a list of versions, a side-by-side diff and Restore. */
export function HistoryPanel({ slug, path, canRestore }: { slug: string; path: string; canRestore: boolean }) {
  const history = useFileHistory(slug, path);
  const [picked, setPicked] = useState<string | null>(null);
  const [compare, setCompare] = useState<Compare>("now");
  const items = history.data?.items ?? [];

  useEffect(() => {
    setPicked(null);
  }, [path]);

  if (history.isLoading) return <PageSpinner label="Loading history…" />;
  if (history.error) return <ErrorBox error={history.error} />;
  if (!history.data?.git)
    return (
      <EmptyState icon={<History />} title="No history yet">
        Git is turned off or not installed on this server, so old versions are not kept. The file itself is safe.
      </EmptyState>
    );
  if (!items.length)
    return (
      <EmptyState icon={<History />} title="No saved versions yet">
        Cairn saves a version a few seconds after each change. Come back in a moment.
      </EmptyState>
    );

  const index = picked ? items.findIndex((c) => c.sha === picked) : -1;
  const current = index >= 0 ? items[index] : null;
  const before = index >= 0 ? items[index + 1] ?? null : null;

  return (
    <div className="grid gap-4 lg:grid-cols-[18rem_minmax(0,1fr)]">
      <ol className="min-w-0 space-y-1" aria-label="Versions of this file">
        {items.map((c, i) => (
          <li key={c.sha}>
            <button
              type="button"
              onClick={() => setPicked(c.sha)}
              aria-current={c.sha === picked}
              className={clsx(
                "w-full rounded-md border px-3 py-2 text-left text-sm transition-colors",
                c.sha === picked ? "border-accent bg-accent-soft" : "border-line bg-surface hover:bg-subtle",
              )}
            >
              <span className="flex items-center gap-1.5 font-medium text-fg">
                <GitCommitHorizontal size={14} className="shrink-0 text-muted" />
                <span className="min-w-0 flex-1 truncate">{c.message}</span>
                {i === 0 && <span className="text-xs font-normal text-ok">latest</span>}
              </span>
              <span className="mt-0.5 block truncate text-xs text-muted">
                {c.author} · <TimeAgo date={c.date} />
              </span>
            </button>
          </li>
        ))}
      </ol>
      <div className="min-w-0">
        {!current ? (
          <EmptyState icon={<GitCommitHorizontal />} title="Pick a version">
            See what changed, side by side, and restore an old version if you need it.
          </EmptyState>
        ) : (
          <VersionDiff slug={slug} path={path} commit={current} previous={before} compare={compare} setCompare={setCompare} canRestore={canRestore && index > 0} onRestored={() => setPicked(null)} />
        )}
      </div>
    </div>
  );
}

function VersionDiff({
  slug,
  path,
  commit,
  previous,
  compare,
  setCompare,
  canRestore,
  onRestored,
}: {
  slug: string;
  path: string;
  commit: FileCommit;
  previous: FileCommit | null;
  compare: Compare;
  setCompare: (c: Compare) => void;
  canRestore: boolean;
  onRestored: () => void;
}) {
  const mode: Compare = compare === "before" && previous ? "before" : "now";
  const from = mode === "now" ? commit.sha : previous!.sha;
  const to = mode === "now" ? "current" : commit.sha;
  const diff = useFileDiff(slug, path, from, to);
  const restore = useRestoreFile(slug);
  const [confirm, setConfirm] = useState(false);

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div role="group" aria-label="Compare" className="inline-flex rounded-md border border-line bg-surface p-0.5 text-xs">
          {(
            [
              { id: "now", label: "This version → now" },
              { id: "before", label: "Version before → this", disabled: !previous },
            ] as const
          ).map((o) => (
            <button
              key={o.id}
              type="button"
              disabled={"disabled" in o && o.disabled}
              onClick={() => setCompare(o.id)}
              aria-pressed={mode === o.id}
              className={clsx("rounded px-2 py-1 disabled:opacity-40", mode === o.id ? "bg-accent-soft font-medium text-accent" : "text-muted hover:text-fg")}
            >
              {o.label}
            </button>
          ))}
        </div>
        {diff.data && (
          <span className="text-xs text-muted">
            <span className="text-ok">+{diff.data.added}</span> <span className="text-danger">−{diff.data.removed}</span> lines
          </span>
        )}
        <span className="flex-1" />
        {canRestore && (
          <Button size="sm" icon={<RotateCcw size={14} />} onClick={() => setConfirm(true)}>
            Restore this version
          </Button>
        )}
      </div>
      {diff.isLoading ? (
        <Spinner label="Comparing…" />
      ) : diff.error ? (
        <ErrorBox error={diff.error} />
      ) : diff.data && diff.data.added + diff.data.removed === 0 ? (
        <p className="rounded-md border border-line bg-subtle px-3 py-4 text-sm text-muted">No changes: the file is the same.</p>
      ) : diff.data ? (
        <SideBySide rows={diff.data.rows} left={mode === "now" ? shortLabel(commit) : previous ? shortLabel(previous) : ""} right={mode === "now" ? "Now" : shortLabel(commit)} />
      ) : null}
      <Modal
        open={confirm}
        onClose={() => setConfirm(false)}
        title="Restore this version?"
        footer={
          <>
            <Button variant="ghost" onClick={() => setConfirm(false)}>
              Cancel
            </Button>
            <Button
              variant="primary"
              loading={restore.isPending}
              onClick={() =>
                restore.mutate(
                  { path, sha: commit.sha },
                  {
                    onSuccess: () => {
                      setConfirm(false);
                      onRestored();
                    },
                  },
                )
              }
            >
              Restore
            </Button>
          </>
        }
      >
        <p className="text-sm text-fg">
          The file goes back to the version from {formatDate(commit.date, "d MMM yyyy, HH:mm")} by {commit.author}. This is saved as a new version, so the current text stays in the history.
        </p>
        {restore.error && <p className="mt-2 text-sm text-danger">{errorMessage(restore.error)}</p>}
      </Modal>
    </div>
  );
}

function shortLabel(c: FileCommit): string {
  return `${formatDate(c.date, "d MMM, HH:mm")} · ${c.sha.slice(0, 7)}`;
}

const tone = {
  del: "bg-danger-soft",
  add: "bg-ok-soft",
};

/** Side-by-side diff on wide screens; one column (− then +) on phones. */
export function SideBySide({ rows, left, right }: { rows: DiffRow[]; left: string; right: string }) {
  const [all, setAll] = useState(false);
  const visible = all ? rows : fold(rows);
  return (
    <div className="overflow-hidden rounded-md border border-line bg-surface text-xs">
      <div className="hidden grid-cols-2 border-b border-line bg-subtle font-medium text-muted md:grid">
        <div className="px-3 py-1.5">{left}</div>
        <div className="border-l border-line px-3 py-1.5">{right}</div>
      </div>
      <div className="overflow-x-auto font-mono leading-5">
        {visible.map((r, i) =>
          r === "gap" ? (
            <button key={`gap-${i}`} type="button" onClick={() => setAll(true)} className="block w-full border-y border-line bg-subtle px-3 py-1 text-left text-muted hover:text-fg">
              Show unchanged lines
            </button>
          ) : (
            <DiffLine key={i} row={r} />
          ),
        )}
      </div>
    </div>
  );
}

function DiffLine({ row }: { row: DiffRow }) {
  const leftTone = row.kind === "del" || row.kind === "change" ? (row.left !== null ? tone.del : "") : "";
  const rightTone = row.kind === "add" || row.kind === "change" ? (row.right !== null ? tone.add : "") : "";
  return (
    <>
      {/* wide: two columns */}
      <div className="hidden grid-cols-2 md:grid">
        <Cell no={row.left_no} text={row.left} className={leftTone} />
        <Cell no={row.right_no} text={row.right} className={clsx("border-l border-line", rightTone)} />
      </div>
      {/* narrow: one column */}
      <div className="md:hidden">
        {row.kind === "same" ? (
          <Cell no={row.right_no} text={row.right} sign=" " />
        ) : (
          <>
            {row.left !== null && <Cell no={row.left_no} text={row.left} sign="−" className={tone.del} />}
            {row.right !== null && <Cell no={row.right_no} text={row.right} sign="+" className={tone.add} />}
          </>
        )}
      </div>
    </>
  );
}

function Cell({ no, text, className, sign }: { no: number | null; text: string | null; className?: string; sign?: string }) {
  return (
    <div className={clsx("flex min-w-0", className)}>
      <span className="w-10 shrink-0 pr-2 text-right text-muted select-none">{no ?? ""}</span>
      {sign !== undefined && <span className="w-3 shrink-0 text-muted select-none">{sign}</span>}
      <span className="min-w-0 flex-1 pr-3 break-words whitespace-pre-wrap text-fg">{text ?? ""}</span>
    </div>
  );
}

/** Keep 3 lines of context around changes; long unchanged runs become a "gap". */
function fold(rows: DiffRow[], context = 3): (DiffRow | "gap")[] {
  const keep = new Array(rows.length).fill(false);
  rows.forEach((r, i) => {
    if (r.kind !== "same") for (let k = Math.max(0, i - context); k <= Math.min(rows.length - 1, i + context); k++) keep[k] = true;
  });
  const out: (DiffRow | "gap")[] = [];
  rows.forEach((r, i) => {
    if (keep[i]) out.push(r);
    else if (out[out.length - 1] !== "gap") out.push("gap");
  });
  return out;
}
