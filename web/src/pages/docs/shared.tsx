import clsx from "clsx";
import { useMemo, useState, type ReactNode } from "react";
import type { DocKind } from "@/api/docs";
import { Badge, Button, ErrorBox, Modal, type BadgeTone } from "@/components";
import { diffLines, diffStats, type DiffOp } from "./diff";

export const KIND_LABELS: Record<DocKind, string> = {
  note: "Note",
  report: "Report",
  paper: "Paper draft",
  rebuttal: "Rebuttal",
  readme: "Readme",
  other: "Other",
};
const KIND_TONES: Record<DocKind, BadgeTone> = { note: "neutral", report: "info", paper: "violet", rebuttal: "warn", readme: "accent", other: "neutral" };

export function KindBadge({ kind }: { kind: DocKind }) {
  return <Badge tone={KIND_TONES[kind] ?? "neutral"}>{KIND_LABELS[kind] ?? kind}</Badge>;
}

/** Line diff from `from` to `to`, with unchanged runs folded. */
export function DiffView({ from, to, fromLabel, toLabel, context = 3, className }: { from: string; to: string; fromLabel?: ReactNode; toLabel?: ReactNode; context?: number; className?: string }) {
  const ops = useMemo(() => diffLines(from, to), [from, to]);
  const stats = diffStats(ops);
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const blocks = useMemo(() => fold(ops, context), [ops, context]);
  return (
    <div className={clsx("overflow-hidden rounded-lg border border-line bg-surface", className)}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-line bg-subtle px-3 py-2 text-xs text-muted">
        {fromLabel && (
          <span>
            <span className="font-semibold text-danger">−</span> {fromLabel}
          </span>
        )}
        {toLabel && (
          <span>
            <span className="font-semibold text-ok">+</span> {toLabel}
          </span>
        )}
        <span className="ml-auto tabular-nums">
          <span className="text-ok">+{stats.added}</span> <span className="text-danger">−{stats.removed}</span>
        </span>
      </div>
      {stats.added === 0 && stats.removed === 0 ? (
        <p className="px-3 py-4 text-sm text-muted">No differences.</p>
      ) : (
        <div className="max-h-[60vh] overflow-auto font-mono text-xs leading-5">
          {blocks.map((b, i) =>
            b.kind === "fold" && !expanded.has(i) ? (
              <button
                key={i}
                type="button"
                onClick={() => setExpanded(new Set(expanded).add(i))}
                className="block w-full bg-subtle/60 px-3 py-0.5 text-left text-muted hover:bg-subtle hover:text-fg"
              >
                ··· {b.ops.length} unchanged line{b.ops.length === 1 ? "" : "s"}
              </button>
            ) : (
              b.ops.map((op, k) => <DiffLine key={`${i}-${k}`} op={op} />)
            ),
          )}
        </div>
      )}
    </div>
  );
}

function DiffLine({ op }: { op: DiffOp }) {
  return (
    <div className={clsx("flex min-w-fit", op.type === "add" && "bg-ok-soft", op.type === "del" && "bg-danger-soft")}>
      <span className={clsx("w-6 shrink-0 select-none text-center", op.type === "add" ? "text-ok" : op.type === "del" ? "text-danger" : "text-muted/60")}>
        {op.type === "add" ? "+" : op.type === "del" ? "−" : " "}
      </span>
      <span className="whitespace-pre-wrap break-words pr-3 text-fg">{op.text || " "}</span>
    </div>
  );
}

type Block = { kind: "show" | "fold"; ops: DiffOp[] };

function fold(ops: DiffOp[], context: number): Block[] {
  const keep = new Array(ops.length).fill(false);
  ops.forEach((op, i) => {
    if (op.type !== "same") for (let k = Math.max(0, i - context); k <= Math.min(ops.length - 1, i + context); k++) keep[k] = true;
  });
  const out: Block[] = [];
  ops.forEach((op, i) => {
    const kind = keep[i] ? "show" : "fold";
    const last = out[out.length - 1];
    if (last && last.kind === kind) last.ops.push(op);
    else out.push({ kind, ops: [op] });
  });
  return out;
}

export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel = "Delete",
  danger = true,
  loading,
  error,
  onConfirm,
  onClose,
}: {
  open: boolean;
  title: ReactNode;
  children?: ReactNode;
  confirmLabel?: string;
  danger?: boolean;
  loading?: boolean;
  error?: unknown;
  onConfirm: () => void;
  onClose: () => void;
}) {
  return (
    <Modal
      open={open}
      onClose={onClose}
      title={title}
      size="sm"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant={danger ? "danger" : "primary"} loading={loading} onClick={onConfirm}>
            {confirmLabel}
          </Button>
        </>
      }
    >
      <div className="text-sm text-muted">{children}</div>
      {error ? <ErrorBox error={error} className="mt-3" /> : null}
    </Modal>
  );
}

/** A small segmented control. */
export function Segmented<T extends string>({ value, onChange, options, className, label }: { value: T; onChange: (v: T) => void; options: { id: T; label: ReactNode; className?: string }[]; className?: string; label?: string }) {
  return (
    <div role="group" aria-label={label} className={clsx("inline-flex rounded-md border border-line bg-surface p-0.5 text-xs", className)}>
      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          aria-pressed={value === o.id}
          onClick={() => onChange(o.id)}
          className={clsx("rounded px-2.5 py-1", value === o.id ? "bg-subtle font-medium text-fg" : "text-muted hover:text-fg", o.className)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
