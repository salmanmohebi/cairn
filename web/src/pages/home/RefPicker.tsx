/** Pick entities to link (runs, datasets, ideas, …) by searching the project. Module J. */
import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { Link2, X } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { api } from "@/api/client";
import { ENTITY_LABELS, type EntityType, type Page, type SearchHit } from "@/api/core";
import { controlClass } from "@/components/Field";
import { Spinner } from "@/components/Spinner";

export type PickedRef = { type: string; id: string; title: string };

export function RefPicker({
  slug,
  value,
  onChange,
  types = ["run", "dataset", "idea", "step", "paper", "issue", "doc"],
  label = "Link runs, datasets, ideas…",
  disabled,
  showChips = true,
  placeholder = "Search by name…",
}: {
  slug: string;
  value: PickedRef[];
  onChange: (v: PickedRef[]) => void;
  types?: string[];
  label?: string;
  disabled?: boolean;
  /** false: the caller shows the picked items itself */
  showChips?: boolean;
  placeholder?: string;
}) {
  const id = useId();
  const [q, setQ] = useState("");
  const [debounced, setDebounced] = useState("");
  const [open, setOpen] = useState(false);
  const [index, setIndex] = useState(0);
  useEffect(() => {
    const t = setTimeout(() => setDebounced(q.trim()), 200);
    return () => clearTimeout(t);
  }, [q]);
  const { data, isFetching } = useQuery({
    queryKey: ["project", slug, "search", "refpicker", debounced, types.join(",")],
    queryFn: () => api.get<Page<SearchHit>>(`/projects/${slug}/search`, { q: debounced, types: types.join(","), limit: 8 }),
    enabled: !!slug && debounced.length >= 1,
    staleTime: 10_000,
  });
  const hits = (data?.items ?? []).filter((h) => !value.some((v) => v.type === h.type && v.id === h.id));
  const add = (h: SearchHit) => {
    onChange([...value, { type: h.type, id: h.id, title: h.title }]);
    setQ("");
    setIndex(0);
  };
  return (
    <div className="space-y-2">
      <label htmlFor={id} className="flex items-center gap-1.5 text-sm font-medium text-fg">
        <Link2 size={14} className="text-muted" aria-hidden /> {label}
      </label>
      {showChips && value.length > 0 && (
        <ul className="flex flex-wrap gap-1.5">
          {value.map((v) => (
            <li key={`${v.type}:${v.id}`} className="inline-flex max-w-full items-center gap-1 rounded-full border border-line bg-subtle py-0.5 pr-1 pl-2 text-xs">
              <span className="text-muted">{ENTITY_LABELS[v.type as EntityType] ?? v.type}:</span>
              <span className="truncate font-medium">{v.title}</span>
              <button
                type="button"
                disabled={disabled}
                onClick={() => onChange(value.filter((x) => !(x.type === v.type && x.id === v.id)))}
                className="rounded-full p-0.5 text-muted hover:bg-surface hover:text-fg"
                aria-label={`Remove ${v.title}`}
              >
                <X size={12} />
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="relative">
        <input
          id={id}
          value={q}
          disabled={disabled}
          onChange={(e) => {
            setQ(e.target.value);
            setOpen(true);
            setIndex(0);
          }}
          onFocus={() => setOpen(true)}
          onBlur={() => setTimeout(() => setOpen(false), 150)}
          onKeyDown={(e) => {
            // Enter in the search box picks an item; it never sends the form around it
            if (e.key === "Enter") e.preventDefault();
            if (!open || hits.length === 0) return;
            if (e.key === "ArrowDown") {
              e.preventDefault();
              setIndex((i) => (i + 1) % hits.length);
            } else if (e.key === "ArrowUp") {
              e.preventDefault();
              setIndex((i) => (i - 1 + hits.length) % hits.length);
            } else if (e.key === "Enter") {
              e.preventDefault();
              add(hits[Math.min(index, hits.length - 1)]);
            } else if (e.key === "Escape") {
              setOpen(false);
            }
          }}
          placeholder={placeholder}
          autoComplete="off"
          className={clsx(controlClass, "h-9")}
          role="combobox"
          aria-expanded={open && hits.length > 0}
        />
        {isFetching && <Spinner size={14} className="absolute top-1/2 right-3 -translate-y-1/2" />}
        {open && debounced && (
          <ul role="listbox" className="absolute left-0 z-40 mt-1 max-h-64 w-full overflow-y-auto rounded-lg border border-line bg-surface p-1 shadow-lg">
            {hits.length === 0 && !isFetching && <li className="px-2 py-1.5 text-sm text-muted">Nothing found.</li>}
            {hits.map((h, i) => (
              <li key={`${h.type}:${h.id}`} role="option" aria-selected={i === index}>
                <button
                  type="button"
                  onMouseDown={(e) => {
                    e.preventDefault();
                    add(h);
                  }}
                  onMouseEnter={() => setIndex(i)}
                  className={clsx("flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm", i === index && "bg-subtle")}
                >
                  <span className="shrink-0 rounded bg-subtle px-1.5 text-[11px] text-muted">{ENTITY_LABELS[h.type] ?? h.type}</span>
                  <span className="truncate">{h.title}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
