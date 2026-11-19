/**
 * Keyboard focus for dialogs (PLAN A13): keep Tab / Shift+Tab inside the open dialog, close it with
 * Escape (from anywhere on the page, not only from inside), move focus into it when it opens and
 * give focus back to where it was when it closes. Used by Modal, the command palette and the
 * comment sheet of the document view.
 *
 * Dialogs can stack (a confirm dialog over a form, the palette over a modal): only the top one
 * reacts to keys.
 */
import { useEffect, useRef, type RefObject } from "react";

const FOCUSABLE = [
  "a[href]",
  "area[href]",
  "button:not([disabled])",
  "input:not([disabled]):not([type=hidden])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  "iframe",
  "[contenteditable=true]",
  "[tabindex]:not([tabindex='-1'])",
].join(",");
/** fields a person types into: the first one gets the focus when a dialog opens */
const FIELDS = "input:not([disabled]):not([type=hidden]):not([type=checkbox]):not([type=radio]), textarea:not([disabled]), select:not([disabled]), [contenteditable=true]";

const stack: HTMLElement[] = [];

function visible(el: HTMLElement): boolean {
  return el.getClientRects().length > 0 && getComputedStyle(el).visibility !== "hidden";
}

/** Focusable elements inside `root`, in Tab order (elements with tabindex > 0 are not reordered). */
export function focusables(root: HTMLElement): HTMLElement[] {
  return [...root.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((el) => !el.closest("[inert]") && visible(el));
}

/**
 * Where the focus goes when a dialog opens: an element with `autofocus` / `data-autofocus`, else
 * the first field in `body` (not the close button in the header), else the first focusable
 * element in `body`, else anything focusable in the dialog, else the dialog itself.
 */
export function initialFocusTarget(root: HTMLElement, body?: HTMLElement | null): HTMLElement {
  const scope = body ?? root;
  const marked = root.querySelector<HTMLElement>("[autofocus], [data-autofocus]");
  if (marked && visible(marked)) return marked;
  const field = [...scope.querySelectorAll<HTMLElement>(FIELDS)].find(visible);
  if (field) return field;
  return focusables(scope)[0] ?? focusables(root)[0] ?? root;
}

export type FocusTrapOptions = {
  /** called on Escape when this dialog is the top one; leave out to ignore Escape */
  onEscape?: () => void;
  /** the part that holds the content: the first field there gets the focus (default: the dialog) */
  bodyRef?: RefObject<HTMLElement | null>;
  /** give focus back to the element that had it before (default true) */
  restoreFocus?: boolean;
};

/** Trap the keyboard focus in `ref` while `active` is true. */
export function useFocusTrap(ref: RefObject<HTMLElement | null>, active: boolean, options: FocusTrapOptions = {}) {
  const opts = useRef(options);
  opts.current = options;
  // Remember the focused element while rendering the open dialog: by the time effects run, React
  // has already moved the focus to an `autoFocus` field inside the dialog.
  const before = useRef<HTMLElement | null>(null);
  const wasActive = useRef(false);
  if (active && !wasActive.current && typeof document !== "undefined") {
    before.current = document.activeElement instanceof HTMLElement && document.activeElement !== document.body ? document.activeElement : null;
  }
  wasActive.current = active;
  useEffect(() => {
    const root = ref.current;
    if (!active || !root) return;
    const opener = before.current;
    stack.push(root);
    // React has already run `autoFocus` inside the dialog; keep it in that case
    if (!root.contains(document.activeElement)) {
      const target = initialFocusTarget(root, opts.current.bodyRef?.current);
      if (target === root && !root.hasAttribute("tabindex")) root.setAttribute("tabindex", "-1");
      target.focus({ preventScroll: true });
    }
    const onKey = (e: KeyboardEvent) => {
      if (stack[stack.length - 1] !== root) return;
      if (e.key === "Escape") {
        if (e.defaultPrevented || !opts.current.onEscape) return; // a menu or editor inside handled it
        e.preventDefault();
        e.stopPropagation();
        opts.current.onEscape();
      } else if (e.key === "Tab") {
        const items = focusables(root);
        if (!items.length) {
          e.preventDefault();
          root.focus();
          return;
        }
        const first = items[0];
        const last = items[items.length - 1];
        const current = document.activeElement as HTMLElement | null;
        const inside = !!current && root.contains(current);
        if (e.shiftKey && (!inside || current === first || current === root)) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && (!inside || current === last)) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      const i = stack.lastIndexOf(root);
      if (i >= 0) stack.splice(i, 1);
      if ((opts.current.restoreFocus ?? true) && opener && document.contains(opener)) opener.focus({ preventScroll: true });
    };
  }, [active, ref]);
}
