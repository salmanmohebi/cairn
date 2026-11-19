/**
 * One filter bar for list pages (PLAN B3): a search box, a "Filter" button that opens a popover
 * with one group of chips per filter, the active filters as removable chips, a sort menu and a
 * view switch.
 *
 * On phones only the search box and "Filter (n)" are shown; sort and view move into the popover.
 * Filter values are strings ("" = no filter). A filter with `multiple` keeps several values
 * joined by commas ("open,testing"), like the URLs the pages already use.
 *
 *   <FilterBar
 *     search={{ value: q, onChange: setQ, placeholder: "Search tasks…" }}
 *     filters={[{ id: "stage", label: "Stage", value: stage, onChange: setStage, options: stageOptions }]}
 *     sort={{ value: sort, onChange: setSort, options: SORTS }}
 *     onClear={clearAll}
 *   />
 */
import clsx from "clsx";
import { Check, ListFilter, Search, X } from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Input } from "./Input";

export type FilterOption = { value: string; label: ReactNode; count?: number };

export type FilterDef = {
  /** a stable id (usually the URL key) */
  id: string;
  /** group title, also used in the active chip: "Stage: Train" */
  label: string;
  options: FilterOption[];
  /** "" (or `emptyValue`) = no filter; several values joined by "," when `multiple` */
  value: string;
  onChange: (value: string) => void;
  /** pick several values (joined by commas) */
  multiple?: boolean;
  /** the value that means "no filter" (default ""). Example: Issues use "active" for open + confirmed. */
  emptyValue?: string;
  /** text of the "no filter" chip in the popover (default "Any") */
  anyLabel?: string;
  /** hide this group (e.g. Status only in the list view) */
  hidden?: boolean;
};

export type SortDef = { value: string; onChange: (value: string) => void; options: { value: string; label: string }[]; label?: string };
export type ViewDef = { value: string; onChange: (value: string) => void; options: { value: string; label: string; icon?: ReactNode }[]; label?: string };
export type SearchDef = {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  /** accessible name of the box (default: the placeholder) */
  label?: string;
  /** wait this long after typing before `onChange` (ms, default 250; 0 = at once) */
  debounce?: number;
};

export type FilterBarProps = {
  search?: SearchDef;
  filters?: FilterDef[];
  sort?: SortDef;
  view?: ViewDef;
  /** "Clear filters": called when at least one filter or the search is set */
  onClear?: () => void;
  /** small things at the right end (a spinner, a count) */
  extra?: ReactNode;
  className?: string;
};

/** The values of a filter as a list ("a,b" -> ["a","b"]). */
export function filterValues(f: Pick<FilterDef, "value" | "multiple" | "emptyValue">): string[] {
  if (!f.value || f.value === (f.emptyValue ?? "")) return [];
  return f.multiple ? f.value.split(",").filter(Boolean) : [f.value];
}

/** True when the filter narrows the list. */
export function isFilterActive(f: Pick<FilterDef, "value" | "multiple" | "emptyValue">): boolean {
  return filterValues(f).length > 0;
}

/** The next value after clicking `option` in the popover. */
export function toggleFilterValue(f: Pick<FilterDef, "value" | "multiple" | "emptyValue">, option: string): string {
  const empty = f.emptyValue ?? "";
  if (!f.multiple) return f.value === option ? empty : option;
  const cur = filterValues(f);
  const next = cur.includes(option) ? cur.filter((v) => v !== option) : [...cur, option];
  return next.length ? next.join(",") : empty;
}

function optionText(f: FilterDef, value: string): ReactNode {
  return f.options.find((o) => o.value === value)?.label ?? value;
}

export function FilterBar({ search, filters = [], sort, view, onClear, extra, className }: FilterBarProps) {
  const shown = filters.filter((f) => !f.hidden);
  const active = shown.filter(isFilterActive);
  const anything = active.length > 0 || !!search?.value;
  return (
    <div className={clsx("mb-4 flex flex-col gap-2", className)} data-filterbar>
      <div className="flex min-w-0 items-center gap-2">
        {search && <SearchBox search={search} />}
        {(shown.length > 0 || sort || view) && <FilterPopover filters={shown} activeCount={active.length} sort={sort} view={view} onClear={onClear && anything ? onClear : undefined} />}
        {/* active chips sit next to the button on wide screens */}
        <div className="hidden min-w-0 flex-1 flex-wrap items-center gap-1.5 sm:flex">
          {active.map((f) => (
            <ActiveChips key={f.id} filter={f} />
          ))}
          {onClear && anything && (
            <button type="button" onClick={onClear} className="rounded-control px-2 py-1 text-meta text-muted hover:bg-subtle hover:text-fg">
              Clear filters
            </button>
          )}
        </div>
        <div className="ml-auto flex shrink-0 items-center gap-2">
          {extra}
          {sort && (
            <label className="hidden items-center gap-1.5 text-meta text-muted sm:flex">
              <span className="sr-only">{sort.label ?? "Sort by"}</span>
              <select
                value={sort.value}
                onChange={(e) => sort.onChange(e.target.value)}
                aria-label={sort.label ?? "Sort by"}
                className="h-9 rounded-control border border-line bg-surface px-2 pr-7 text-sm text-fg shadow-xs focus:border-accent focus:ring-2 focus:ring-accent/20 focus:outline-none"
              >
                {sort.options.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            </label>
          )}
          {view && (
            <div className="hidden sm:block">
              <ViewSwitch view={view} />
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function SearchBox({ search }: { search: SearchDef }) {
  const wait = search.debounce ?? 250;
  const [text, setText] = useState(search.value);
  const last = useRef(search.value);
  // follow changes from outside (Clear filters, back button). Pages may trim the text: a
  // trailing space the person just typed must not be taken away.
  useEffect(() => {
    if (search.value.trim() !== last.current.trim()) {
      last.current = search.value;
      setText(search.value);
    }
  }, [search.value]);
  useEffect(() => {
    if (text === last.current) return;
    const send = () => {
      last.current = text;
      search.onChange(text);
    };
    if (wait <= 0) return send();
    const t = setTimeout(send, wait);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text]);
  return (
    <div className="relative min-w-0 flex-1 sm:max-w-72 sm:flex-none sm:basis-64">
      <Search size={14} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted" aria-hidden />
      <Input type="search" value={text} onChange={(e) => setText(e.target.value)} placeholder={search.placeholder ?? "Search…"} aria-label={search.label ?? search.placeholder ?? "Search"} className="pl-8" />
    </div>
  );
}

function ActiveChips({ filter }: { filter: FilterDef }) {
  return (
    <>
      {filterValues(filter).map((v) => (
        <span key={v} className="inline-flex max-w-64 items-center gap-1 rounded-control border border-line bg-subtle py-0.5 pr-0.5 pl-2 text-meta text-fg">
          <span className="truncate">
            <span className="text-muted">{filter.label}:</span> {optionText(filter, v)}
          </span>
          <button
            type="button"
            onClick={() => filter.onChange(toggleFilterValue(filter, v))}
            className="rounded p-0.5 text-muted hover:bg-surface hover:text-fg"
            aria-label={`Remove filter ${filter.label}: ${typeof optionText(filter, v) === "string" ? optionText(filter, v) : v}`}
          >
            <X size={12} aria-hidden />
          </button>
        </span>
      ))}
    </>
  );
}

function ViewSwitch({ view }: { view: ViewDef }) {
  return (
    <div role="group" aria-label={view.label ?? "View"} className="inline-flex h-9 items-center rounded-control border border-line bg-surface p-0.5">
      {view.options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={view.value === o.value}
          onClick={() => view.onChange(o.value)}
          title={o.label}
          className={clsx("inline-flex h-7 items-center gap-1.5 rounded px-2.5 text-meta font-medium", view.value === o.value ? "bg-subtle text-fg" : "text-muted hover:text-fg")}
        >
          {o.icon}
          <span className={clsx(o.icon && "sr-only lg:not-sr-only")}>{o.label}</span>
        </button>
      ))}
    </div>
  );
}

function FilterPopover({ filters, activeCount, sort, view, onClear }: { filters: FilterDef[]; activeCount: number; sort?: SortDef; view?: ViewDef; onClear?: () => void }) {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const id = useId();
  useEffect(() => {
    if (!open) return;
    panel.current?.querySelector<HTMLElement>("button, select")?.focus();
    const onDown = (e: MouseEvent) => !wrap.current?.contains(e.target as Node) && setOpen(false);
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      e.stopPropagation();
      setOpen(false);
      button.current?.focus();
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey, true);
    };
  }, [open]);
  // nothing to filter on wide screens (only sort/view): the button is for phones only
  const phoneOnly = filters.length === 0;
  return (
    <div ref={wrap} className={clsx("relative shrink-0", phoneOnly && "sm:hidden")}>
      <button
        ref={button}
        type="button"
        aria-expanded={open}
        aria-controls={id}
        aria-haspopup="dialog"
        onClick={() => setOpen((o) => !o)}
        className={clsx(
          "inline-flex h-9 items-center gap-1.5 rounded-control border px-3 text-sm font-medium shadow-xs transition-colors",
          activeCount > 0 ? "border-accent/60 bg-accent-soft text-fg" : "border-line bg-surface text-fg hover:bg-subtle",
        )}
      >
        <ListFilter size={15} aria-hidden />
        {phoneOnly ? "View" : "Filter"}
        {activeCount > 0 && <span className="tabular-nums">({activeCount})</span>}
      </button>
      {open && (
        <div
          ref={panel}
          id={id}
          role="dialog"
          aria-label="Filters"
          className="absolute left-0 z-40 mt-1.5 max-h-[70vh] w-[min(22rem,calc(100vw-2rem))] overflow-y-auto rounded-card border border-line bg-surface p-3 shadow-lg"
        >
          <div className="space-y-3">
            {filters.map((f) => (
              <fieldset key={f.id}>
                <legend className="mb-1.5 text-meta font-semibold text-muted">{f.label}</legend>
                <div className="flex flex-wrap gap-1.5">
                  {!f.multiple && (
                    <Chip pressed={!isFilterActive(f)} onClick={() => f.onChange(f.emptyValue ?? "")}>
                      {f.anyLabel ?? "Any"}
                    </Chip>
                  )}
                  {f.options.map((o) => (
                    <Chip key={o.value} pressed={filterValues(f).includes(o.value)} onClick={() => f.onChange(toggleFilterValue(f, o.value))}>
                      {o.label}
                      {o.count !== undefined && <span className="tabular-nums text-muted">{o.count}</span>}
                    </Chip>
                  ))}
                </div>
              </fieldset>
            ))}
            {sort && (
              <label className="block sm:hidden">
                <span className="mb-1.5 block text-meta font-semibold text-muted">{sort.label ?? "Sort by"}</span>
                <select value={sort.value} onChange={(e) => sort.onChange(e.target.value)} className="h-9 w-full rounded-control border border-line bg-surface px-2 text-sm text-fg">
                  {sort.options.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {view && (
              <div className="sm:hidden">
                <span className="mb-1.5 block text-meta font-semibold text-muted">{view.label ?? "View"}</span>
                <ViewSwitch view={view} />
              </div>
            )}
          </div>
          <div className="mt-3 flex items-center justify-between gap-2 border-t border-line pt-3">
            {onClear ? (
              <button type="button" onClick={onClear} className="rounded-control px-2 py-1 text-sm text-muted hover:bg-subtle hover:text-fg">
                Clear filters
              </button>
            ) : (
              <span />
            )}
            <button
              type="button"
              onClick={() => {
                setOpen(false);
                button.current?.focus();
              }}
              className="h-8 rounded-control bg-accent px-3 text-sm font-medium text-accent-fg hover:bg-accent-hover"
            >
              Done
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function Chip({ pressed, onClick, children }: { pressed: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      className={clsx(
        "inline-flex items-center gap-1 rounded-control border px-2.5 py-1 text-meta transition-colors",
        pressed ? "border-accent bg-accent-soft font-medium text-fg" : "border-line bg-surface text-muted hover:text-fg",
      )}
    >
      {pressed && <Check size={12} aria-hidden />}
      {children}
    </button>
  );
}
