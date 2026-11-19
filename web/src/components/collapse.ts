import { useCallback, useEffect, useState } from "react";

/** Storage keys of the collapsible parts (SPEC-V2 U.1). */
export const COLLAPSE_KEYS = {
  nav: "cairn-nav-collapsed",
  homeSide: "cairn-home-side-collapsed",
  entitySide: "cairn-entity-side-collapsed",
  docMargin: "cairn-doc-margin-collapsed",
} as const;

const EVENT = "cairn-collapse";

function read(key: string, fallback: boolean): boolean {
  try {
    const v = localStorage.getItem(key);
    return v === null ? fallback : v === "1";
  } catch {
    return fallback;
  }
}

function write(key: string, value: boolean) {
  try {
    localStorage.setItem(key, value ? "1" : "0");
  } catch {
    /* storage may be blocked: the state then lasts for this page only */
  }
}

/**
 * A collapsed/open flag remembered per browser (localStorage, wrapped in try/catch). Every
 * component that uses the same key stays in sync (e.g. the sidebar and the `[` shortcut).
 */
export function useCollapsed(key: string, fallback = false): [boolean, (v: boolean | ((old: boolean) => boolean)) => void] {
  const [value, setValue] = useState(() => read(key, fallback));
  useEffect(() => {
    const onChange = (e: Event) => {
      const d = (e as CustomEvent<{ key: string; value: boolean }>).detail;
      if (d?.key === key) setValue(d.value);
    };
    window.addEventListener(EVENT, onChange);
    return () => window.removeEventListener(EVENT, onChange);
  }, [key]);
  const set = useCallback(
    (v: boolean | ((old: boolean) => boolean)) => {
      const next = typeof v === "function" ? v(read(key, fallback)) : v;
      write(key, next);
      setValue(next);
      window.dispatchEvent(new CustomEvent(EVENT, { detail: { key, value: next } }));
    },
    [key, fallback],
  );
  return [value, set];
}

/** True when the key press is typed into a field (inputs, text areas, editors). */
export function isTyping(e: KeyboardEvent): boolean {
  const el = e.target as HTMLElement | null;
  if (!el) return false;
  const tag = el.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || el.isContentEditable || !!el.closest?.("[contenteditable=true], .cm-editor");
}
