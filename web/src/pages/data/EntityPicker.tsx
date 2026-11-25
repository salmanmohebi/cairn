import { useQuery } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { useEffect, useState } from "react";
import { ApiError, api } from "@/api/client";
import type { EntityType, Page, SearchHit } from "@/api/core";
import { Button, Input, Select, Spinner, typeLabel } from "@/components";

export type PickedEntity = { type: EntityType; id: string; title: string };

/** Types offered as targets of "affects": the things a data or code bug can break. */
export const AFFECTABLE_TYPES: EntityType[] = ["dataset", "run", "finding", "step", "doc"];

function useDebounced<T>(value: T, ms = 250): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

/**
 * Find an entity of the project by text (uses project search). With `manualTypes`, people can
 * also enter a type and id by hand. Calls onPick for each chosen entity.
 */
export function EntityPicker({
  projectSlug,
  onPick,
  types = AFFECTABLE_TYPES,
  exclude = [],
  placeholder = "Search datasets, runs, results…",
  manualTypes,
}: {
  projectSlug: string;
  onPick: (e: PickedEntity) => void;
  types?: EntityType[];
  exclude?: string[];
  placeholder?: string;
  /** Types offered when entering an id by hand (none: no manual entry). */
  manualTypes?: EntityType[];
}) {
  const [q, setQ] = useState("");
  const [type, setType] = useState<string>("");
  const [manual, setManual] = useState(false);
  const [manualType, setManualType] = useState<EntityType>(manualTypes?.[0] ?? "dataset");
  const [manualId, setManualId] = useState("");
  const dq = useDebounced(q.trim());
  const { data, isFetching, isError, error } = useQuery({
    queryKey: ["project", projectSlug, "picker", dq, type],
    queryFn: () => api.get<Page<SearchHit>>(`/projects/${projectSlug}/search`, { q: dq, types: type || types.join(","), limit: 12 }),
    enabled: !!projectSlug && dq.length > 0,
    staleTime: 10_000,
  });
  const hits = (data?.items ?? []).filter((h) => !exclude.includes(`${h.type}:${h.id}`));

  if (manual && manualTypes) {
    return (
      <div className="space-y-2">
        <div className="grid gap-2 sm:grid-cols-[10rem_minmax(0,1fr)_auto]">
          <Select aria-label="Type" value={manualType} onChange={(e) => setManualType(e.target.value as EntityType)} options={manualTypes.map((t) => ({ value: t, label: typeLabel(t) }))} />
          <Input aria-label="Id, number or slug" placeholder="Id, number or slug" value={manualId} onChange={(e) => setManualId(e.target.value)} />
          <Button
            disabled={!manualId.trim()}
            onClick={() => {
              onPick({ type: manualType, id: manualId.trim(), title: `${typeLabel(manualType)} ${manualId.trim()}` });
              setManualId("");
            }}
          >
            Add
          </Button>
        </div>
        <button type="button" className="text-xs text-accent hover:underline" onClick={() => setManual(false)}>
          Search instead
        </button>
      </div>
    );
  }

  return (
    <div className="space-y-2">
      <div className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_10rem]">
        <div className="relative">
          <Search size={14} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted" aria-hidden />
          <Input aria-label="Search" className="pl-8" placeholder={placeholder} value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <Select aria-label="Only this type" value={type} onChange={(e) => setType(e.target.value)} placeholder="Any type" options={types.map((t) => ({ value: t, label: typeLabel(t) }))} />
      </div>
      {dq && (
        <div className="max-h-56 overflow-y-auto rounded-md border border-line">
          {isFetching && !data ? (
            <div className="p-3">
              <Spinner label="Searching…" />
            </div>
          ) : isError && error instanceof ApiError && error.status === 400 ? (
            // A search filter without a value or with an unknown value ("agent:", "type:nope"):
            // not a failure, so show the server's hint quietly.
            <p className="p-3 text-sm text-muted">{error.detail}</p>
          ) : isError ? (
            <p className="p-3 text-sm text-danger">Search failed. Try again.</p>
          ) : hits.length === 0 ? (
            <p className="p-3 text-sm text-muted">{manualTypes ? "Nothing found. Try other words, or enter an id by hand." : "Nothing found. Try other words."}</p>
          ) : (
            <ul>
              {hits.map((h) => (
                <li key={`${h.type}:${h.id}`}>
                  <button
                    type="button"
                    onClick={() => {
                      onPick({ type: h.type, id: h.id, title: h.title });
                      setQ("");
                    }}
                    className="flex w-full items-center gap-2 border-b border-line px-3 py-2 text-left text-sm last:border-0 hover:bg-subtle"
                  >
                    <span className="shrink-0 rounded bg-subtle px-1.5 text-meta uppercase text-muted">{typeLabel(h.type)}</span>
                    <span className="min-w-0 flex-1 truncate">{h.title}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {manualTypes && (
        <button type="button" className="text-xs text-accent hover:underline" onClick={() => setManual(true)}>
          Enter a type and id by hand
        </button>
      )}
    </div>
  );
}
