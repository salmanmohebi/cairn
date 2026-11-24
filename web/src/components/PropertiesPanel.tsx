/**
 * The properties box at the top of the side column of every entity page (PLAN B5): one row per
 * property, label on the left and value on the right, 32 px high. A row can be edited in place:
 * with a dropdown (`select`), a date field or a short text field. People who may not edit see
 * the plain value.
 *
 *   <PropertiesPanel
 *     canEdit={canWrite}
 *     saving={update.isPending}
 *     rows={[
 *       { label: "Status", value: <StatusBadge status={t.status} />,
 *         edit: { type: "select", value: t.status, options: statusOptions, onChange: (v) => save({ status: v }) } },
 *       { label: "Created", value: <TimeAgo date={t.created_at} /> },
 *     ]}
 *   />
 *
 * Cairn Lite: EntityPageShell takes the rows (`properties` prop) and shows the "Status" row as the
 * header badge, the rows marked `inline` (or the first four) under the title, and the rest in a
 * closed "Details" section, all with `variant="list"` (no box, no title).
 *
 * A select is drawn as the value itself with a transparent native <select> on top, so it works
 * with the keyboard, screen readers and phone pickers, and the row does not jump when you edit.
 */
import clsx from "clsx";
import { ChevronDown } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { formatDate } from "./TimeAgo";

export type PropertyOption = { value: string; label: string };

export type PropertyEdit =
  | {
      type: "select";
      value: string;
      options: PropertyOption[];
      onChange: (value: string) => void;
      /** an empty first option, e.g. "Nobody" or "No stage" */
      placeholder?: string;
    }
  | { type: "date"; value: string; onChange: (value: string) => void }
  | { type: "text"; value: string; onChange: (value: string) => void; placeholder?: string };

export type PropertyRow = {
  label: string;
  /** what people see (a badge, a link, a name). Leave out to show the option label / text. */
  value?: ReactNode;
  /** inline edit; used only when the panel has `canEdit` */
  edit?: PropertyEdit;
  /** skip this row (e.g. empty optional values for readers) */
  hidden?: boolean;
  /** Cairn Lite: show this row under the title (the others go into "Details") */
  inline?: boolean;
};

export type PropertiesPanelProps = {
  rows: PropertyRow[];
  canEdit?: boolean;
  /** show "Saving…" next to the title */
  saving?: boolean;
  title?: string;
  /** small lines under the rows (who created it, last change) */
  footer?: ReactNode;
  className?: string;
  /** "panel" (default): a box with a title; "list": plain rows, for Cairn Lite */
  variant?: "panel" | "list";
};

const EMPTY = <span className="text-muted">—</span>;

export function PropertiesPanel({ rows, canEdit = false, saving, title = "Properties", footer, className, variant = "panel" }: PropertiesPanelProps) {
  const shown = rows.filter((r) => !r.hidden);
  if (variant === "list")
    return (
      <div className={className} data-properties-panel>
        {shown.length > 0 && (
          <dl>
            {shown.map((r) => (
              <div key={r.label} className="grid min-h-8 grid-cols-[7.5rem_minmax(0,1fr)] items-center gap-3 text-sm">
                <dt className="truncate text-muted">{r.label}</dt>
                <dd className="min-w-0">
                  <PropertyValue row={r} canEdit={canEdit} plain />
                </dd>
              </div>
            ))}
          </dl>
        )}
        {saving && (
          <p className="text-meta text-muted" role="status">
            Saving…
          </p>
        )}
        {footer && <div className="mt-2 space-y-1 text-meta text-muted">{footer}</div>}
      </div>
    );
  return (
    <section aria-label={title} className={clsx("rounded-card border border-line bg-surface px-3 py-2", className)} data-properties-panel>
      <h2 className="flex h-7 items-center justify-between text-meta font-semibold tracking-wide text-muted uppercase">
        {title}
        {saving && (
          <span className="font-normal normal-case" role="status">
            Saving…
          </span>
        )}
      </h2>
      <dl className="divide-y divide-line/60">
        {shown.map((r) => (
          <div key={r.label} className="grid min-h-8 grid-cols-[6.5rem_minmax(0,1fr)] items-center gap-2 py-0.5 text-sm">
            <dt className="truncate text-muted">{r.label}</dt>
            <dd className="min-w-0">{canEdit && r.edit ? <EditValue row={r} edit={r.edit} /> : <Shown row={r} />}</dd>
          </div>
        ))}
      </dl>
      {footer && <div className="mt-1 space-y-1 border-t border-line pt-2 pb-1 text-meta text-muted">{footer}</div>}
    </section>
  );
}

/** One property value: editable in place when `canEdit` and the row has `edit`, else plain.
 * `plain` (Cairn Lite): a date or text shows as text and becomes a field only when clicked. */
export function PropertyValue({ row, canEdit, plain }: { row: PropertyRow; canEdit: boolean; plain?: boolean }) {
  if (canEdit && row.edit && plain && row.edit.type !== "select") return <ClickEdit row={row} edit={row.edit} />;
  return canEdit && row.edit ? <EditValue row={row} edit={row.edit} /> : <Shown row={row} />;
}

function Shown({ row }: { row: PropertyRow }) {
  if (row.value !== undefined && row.value !== null && row.value !== "") return <div className="min-w-0 truncate">{row.value}</div>;
  const e = row.edit;
  if (e?.type === "select") return <div className="truncate">{e.options.find((o) => o.value === e.value)?.label ?? EMPTY}</div>;
  if (e?.type === "date" && e.value) return <div className="truncate">{formatDate(e.value + "T00:00:00")}</div>;
  if (e && e.value) return <div className="truncate">{e.value}</div>;
  return EMPTY;
}

/** Lite: the value as text (one date format, "d MMM yyyy"); a click opens the field. */
function ClickEdit({ row, edit }: { row: PropertyRow; edit: Extract<PropertyEdit, { type: "date" | "text" }> }) {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const input = wrap.current?.querySelector("input");
    input?.focus();
    if (edit.type === "date") {
      try {
        input?.showPicker?.();
      } catch {
        /* showPicker needs a user gesture in some browsers */
      }
    }
  }, [open, edit.type]);
  if (open)
    return (
      <div
        ref={wrap}
        onBlur={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOpen(false);
        }}
        onKeyDown={(e) => {
          if (e.key === "Escape" || e.key === "Enter") window.setTimeout(() => setOpen(false), 0);
        }}
      >
        <TextEdit label={row.label} edit={edit} />
      </div>
    );
  const shown = row.value ?? (edit.value ? (edit.type === "date" ? formatDate(edit.value + "T00:00:00") : edit.value) : null);
  return (
    <button
      type="button"
      onClick={() => setOpen(true)}
      aria-label={`${row.label}: ${typeof shown === "string" ? shown : edit.value || "not set"}. Change`}
      className="-mx-1.5 flex h-7 w-[calc(100%+0.75rem)] min-w-0 items-center rounded-control px-1.5 text-left text-sm hover:bg-subtle focus-visible:ring-2 focus-visible:ring-accent/30 focus-visible:outline-none"
    >
      <span className="min-w-0 truncate">{shown ?? <span className="text-muted">{edit.type === "date" ? "Set a date" : (edit.placeholder ?? "Add")}</span>}</span>
    </button>
  );
}

function EditValue({ row, edit }: { row: PropertyRow; edit: PropertyEdit }) {
  if (edit.type === "select") {
    const label = edit.options.find((o) => o.value === edit.value)?.label;
    return (
      <div className="group relative -mx-1.5 flex h-7 min-w-0 items-center gap-1 rounded-control px-1.5 hover:bg-subtle focus-within:bg-subtle focus-within:ring-2 focus-within:ring-accent/30">
        <span className="min-w-0 flex-1 truncate">{row.value ?? label ?? <span className="text-muted">{edit.placeholder ?? "—"}</span>}</span>
        <ChevronDown size={13} className="shrink-0 text-muted opacity-0 group-hover:opacity-100 group-focus-within:opacity-100" aria-hidden />
        <select
          aria-label={row.label}
          value={edit.value}
          onChange={(e) => edit.onChange(e.target.value)}
          className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
        >
          {edit.placeholder !== undefined && <option value="">{edit.placeholder}</option>}
          {edit.options.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      </div>
    );
  }
  return <TextEdit label={row.label} edit={edit} />;
}

/** A date or a short text, saved on blur / Enter; Escape puts the old value back. */
function TextEdit({ label, edit }: { label: string; edit: Extract<PropertyEdit, { type: "date" | "text" }> }) {
  const [text, setText] = useState(edit.value);
  useEffect(() => setText(edit.value), [edit.value]);
  const commit = () => text !== edit.value && edit.onChange(text);
  return (
    <input
      aria-label={label}
      type={edit.type}
      value={text}
      placeholder={edit.type === "text" ? edit.placeholder : undefined}
      onChange={(e) => {
        setText(e.target.value);
        // a date picker is a single choice: save it at once
        if (edit.type === "date" && e.target.value !== edit.value && (e.target.value === "" || /^\d{4}-\d{2}-\d{2}$/.test(e.target.value))) edit.onChange(e.target.value);
      }}
      onBlur={edit.type === "text" ? commit : undefined}
      onKeyDown={(e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          // text saves on blur; a date was saved when it changed
          (e.target as HTMLInputElement).blur();
        } else if (e.key === "Escape") {
          setText(edit.value);
        }
      }}
      className="-mx-1.5 h-7 w-[calc(100%+0.75rem)] min-w-0 rounded-control border border-transparent bg-transparent px-1.5 text-sm text-fg placeholder:text-muted hover:bg-subtle focus:border-accent focus:bg-surface focus:ring-2 focus:ring-accent/20 focus:outline-none"
    />
  );
}
