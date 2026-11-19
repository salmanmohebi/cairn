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
 * A select is drawn as the value itself with a transparent native <select> on top, so it works
 * with the keyboard, screen readers and phone pickers, and the row does not jump when you edit.
 */
import clsx from "clsx";
import { ChevronDown } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";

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
};

const EMPTY = <span className="text-muted">—</span>;

export function PropertiesPanel({ rows, canEdit = false, saving, title = "Properties", footer, className }: PropertiesPanelProps) {
  const shown = rows.filter((r) => !r.hidden);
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

function Shown({ row }: { row: PropertyRow }) {
  if (row.value !== undefined && row.value !== null && row.value !== "") return <div className="min-w-0 truncate">{row.value}</div>;
  const e = row.edit;
  if (e?.type === "select") return <div className="truncate">{e.options.find((o) => o.value === e.value)?.label ?? EMPTY}</div>;
  if (e && e.value) return <div className="truncate">{e.value}</div>;
  return EMPTY;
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
