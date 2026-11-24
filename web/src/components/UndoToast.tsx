/**
 * Undo toasts (P6): act at once, then offer "Undo" for a few seconds. One shared host per page
 * (mounted by the layouts), one shared hook for every page.
 *
 * How to use it (optimistic UI + a compensating action):
 *
 *   const undoToast = useUndoToast();
 *   const prev = task.status;
 *   await move.mutateAsync({ status: "done" });          // 1. do it now (no "Are you sure?")
 *   undoToast({
 *     message: "Task moved to Done",
 *     undo: () => move.mutateAsync({ status: prev }),     // 2. undo = the opposite write
 *   });
 *
 * - `undo` is a compensating action: a normal API write that puts the old value back (so the
 *   project log keeps both events: the history stays honest).
 * - `undoToast` can also be called outside React: `showUndoToast({...})`.
 * - A new toast replaces the old one. The toast stays 6 s (longer while the pointer or focus is
 *   on it). Cmd/Ctrl+Z (outside text fields) also undoes the newest toast.
 * - Without `undo` it is a plain short message ("Link copied").
 * - When the undo fails, the toast says so and keeps the error text.
 */
import clsx from "clsx";
import { X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { isTyping } from "./collapse";

export type UndoToastOptions = {
  /** what just happened, short: "Task moved to Done", "Comment resolved" */
  message: string;
  /** the compensating action; omit for a plain message */
  undo?: () => unknown | Promise<unknown>;
  /** called after a successful undo (e.g. to refetch a list) */
  onUndone?: () => void;
  /** milliseconds before the toast goes away (default 6000) */
  timeout?: number;
};

const EVENT = "cairn:undo-toast";
const DEFAULT_TIMEOUT = 6000;

/** Show an undo toast from anywhere (also outside React components). */
export function showUndoToast(options: UndoToastOptions): void {
  window.dispatchEvent(new CustomEvent<UndoToastOptions>(EVENT, { detail: options }));
}

/** The shared hook: `const undoToast = useUndoToast(); undoToast({ message, undo })`. */
export function useUndoToast(): (options: UndoToastOptions) => void {
  return useCallback((options: UndoToastOptions) => showUndoToast(options), []);
}

type State = UndoToastOptions & { id: number; phase: "shown" | "undoing" | "undone" | "failed"; error?: string };

/** Mounted once in each layout. Renders at most one toast, bottom left, in a polite live region. */
export function UndoToastHost() {
  const [toast, setToast] = useState<State | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const paused = useRef(false);
  const counter = useRef(0);

  const clear = useCallback(() => {
    window.clearTimeout(timer.current);
    setToast(null);
  }, []);
  const arm = useCallback(
    (ms: number) => {
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => {
        if (!paused.current) setToast(null);
        else arm(1500);
      }, ms);
    },
    [],
  );

  useEffect(() => {
    const onShow = (e: Event) => {
      const detail = (e as CustomEvent<UndoToastOptions>).detail;
      if (!detail?.message) return;
      counter.current += 1;
      setToast({ ...detail, id: counter.current, phase: "shown" });
      arm(detail.timeout ?? DEFAULT_TIMEOUT);
    };
    window.addEventListener(EVENT, onShow);
    return () => {
      window.removeEventListener(EVENT, onShow);
      window.clearTimeout(timer.current);
    };
  }, [arm]);

  const doUndo = useCallback(async () => {
    const t = toast;
    if (!t?.undo || t.phase !== "shown") return;
    setToast({ ...t, phase: "undoing" });
    try {
      await t.undo();
      t.onUndone?.();
      setToast((cur) => (cur?.id === t.id ? { ...t, phase: "undone" } : cur));
      arm(2500);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setToast((cur) => (cur?.id === t.id ? { ...t, phase: "failed", error: msg } : cur));
      arm(8000);
    }
  }, [toast, arm]);

  // Cmd/Ctrl+Z outside text fields undoes the newest toast
  useEffect(() => {
    if (!toast?.undo || toast.phase !== "shown") return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() !== "z" || !(e.metaKey || e.ctrlKey) || e.shiftKey || e.altKey || isTyping(e)) return;
      e.preventDefault();
      void doUndo();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toast, doUndo]);

  const text = !toast
    ? ""
    : toast.phase === "undone"
      ? "Undone."
      : toast.phase === "failed"
        ? `Could not undo${toast.error ? `: ${toast.error}` : "."}`
        : toast.message;

  return (
    <div aria-live="polite" role="status" className="pointer-events-none fixed inset-x-0 bottom-0 z-[70] flex justify-center p-4 sm:justify-start">
      {toast && (
        <div
          key={toast.id}
          data-testid="undo-toast"
          onMouseEnter={() => (paused.current = true)}
          onMouseLeave={() => (paused.current = false)}
          onFocus={() => (paused.current = true)}
          onBlur={() => (paused.current = false)}
          className={clsx(
            "pointer-events-auto flex max-w-[min(28rem,calc(100vw-2rem))] items-center gap-3 rounded-card border border-line-strong bg-fg py-2 pr-2 pl-4 text-sm text-bg shadow-lg",
          )}
        >
          <span className="min-w-0 flex-1 break-words">{text}</span>
          {toast.undo && toast.phase === "shown" && (
            <button
              type="button"
              onClick={() => void doUndo()}
              className="shrink-0 rounded-control px-2 py-1 font-semibold text-bg underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
              title="Undo (Cmd+Z)"
            >
              Undo
            </button>
          )}
          {toast.phase === "undoing" && <span className="shrink-0 text-meta">Undoing…</span>}
          <button
            type="button"
            onClick={clear}
            aria-label="Close"
            className="shrink-0 rounded-control p-1 text-bg hover:bg-bg/15 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent"
          >
            <X size={14} aria-hidden />
          </button>
        </div>
      )}
    </div>
  );
}
