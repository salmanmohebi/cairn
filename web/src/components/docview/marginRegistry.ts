/**
 * Which targets have a DocumentView with margin comments on screen now. CommentsPanel (the list
 * under entity pages) uses it to leave out comments on the text, which the margin already shows.
 */
import { useSyncExternalStore } from "react";

const counts = new Map<string, number>();
const listeners = new Set<() => void>();

export const marginKey = (slug: string, type: string, id: string) => `${slug}\u0000${type}\u0000${id}`;

export function registerMargin(key: string): () => void {
  counts.set(key, (counts.get(key) ?? 0) + 1);
  listeners.forEach((l) => l());
  return () => {
    const n = (counts.get(key) ?? 1) - 1;
    if (n <= 0) counts.delete(key);
    else counts.set(key, n);
    listeners.forEach((l) => l());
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
