/**
 * Which targets have a DocumentView with margin comments on screen now. CommentsPanel (the list
 * under entity pages) uses it to leave out comments on the text, which the margin already shows.
 *
 * Lite mode ("notes in the margin") also needs to know:
 * - which Markdown fields of a target are on screen (`registerField`), so the view that lists the
 *   page notes can also list notes on a field that no view shows (nothing disappears);
 * - whether a view lists the page notes (`registerPageNotes`), so EntityPageShell shows its own
 *   notes list only when no document view does.
 */
import { useMemo, useSyncExternalStore } from "react";

const counts = new Map<string, number>();
const fields = new Map<string, Map<string, number>>();
const pageNotes = new Map<string, number>();
const listeners = new Set<() => void>();

export const marginKey = (slug: string, type: string, id: string) => `${slug}\u0000${type}\u0000${id}`;

/** The field name a view without an explicit `field` registers: the entity's main field. */
export const MAIN_FIELD = "__main__";

function bump(map: Map<string, number>, key: string, by: number) {
  const n = (map.get(key) ?? 0) + by;
  if (n <= 0) map.delete(key);
  else map.set(key, n);
}

function changed() {
  fieldSnapshots.clear();
  listeners.forEach((l) => l());
}

export function registerMargin(key: string): () => void {
  bump(counts, key, 1);
  changed();
  return () => {
    bump(counts, key, -1);
    changed();
  };
}

/** A view of `key` shows the Markdown field `field` (MAIN_FIELD for the main one). */
export function registerField(key: string, field: string): () => void {
  const m = fields.get(key) ?? new Map<string, number>();
  fields.set(key, m);
  bump(m, field, 1);
  changed();
  return () => {
    bump(m, field, -1);
    if (m.size === 0) fields.delete(key);
    changed();
  };
}

/** A view of `key` lists the notes on the whole page. */
export function registerPageNotes(key: string): () => void {
  bump(pageNotes, key, 1);
  changed();
  return () => {
    bump(pageNotes, key, -1);
    changed();
  };
}

function subscribe(l: () => void) {
  listeners.add(l);
  return () => listeners.delete(l);
}

export function useHasMargin(key: string): boolean {
  return useSyncExternalStore(
    subscribe,
    () => counts.has(key),
    () => false,
  );
}

export function useHasPageNotes(key: string): boolean {
  return useSyncExternalStore(
    subscribe,
    () => pageNotes.has(key),
    () => false,
  );
}

// a stable string per key, so useSyncExternalStore sees no change between renders
const fieldSnapshots = new Map<string, string>();
function fieldSnapshot(key: string): string {
  let s = fieldSnapshots.get(key);
  if (s === undefined) {
    s = [...(fields.get(key)?.keys() ?? [])].sort().join(",");
    fieldSnapshots.set(key, s);
  }
  return s;
}

/** The Markdown fields of `key` that a view on screen shows (MAIN_FIELD for the main one). */
export function useShownFields(key: string): ReadonlySet<string> {
  const snap = useSyncExternalStore(
    subscribe,
    () => fieldSnapshot(key),
    () => "",
  );
  return useMemo(() => new Set(snap ? snap.split(",") : []), [snap]);
}
