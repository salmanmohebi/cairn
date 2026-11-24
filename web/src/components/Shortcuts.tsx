/**
 * Keyboard shortcuts (P5), the same on every page of a project. Mounted once by the layouts.
 *
 *   G then H / I / T / M / D / A / E / O   go to Home, Ideas, Tasks, Meetings, Decisions, Data,
 *                                          Experiments, Docs (the letter is `key` in layout/nav.ts)
 *   C          create: the form for the page you are on ("New task" on Tasks), else the "+ New" menu
 *   E          edit the item (the button with data-shortcut="edit", else the "Edit" button)
 *   L          log a step
 *   /  Cmd+K   search (components/CommandPalette.tsx)
 *   J / K      next / previous row in a list (rows carry data-row, see layout/LiteParts.tsx)
 *   Cmd+Enter  save the form you are typing in
 *   Esc        close a dialog or menu; in a text field: leave the field
 *   Cmd+Z      undo the last action while its undo toast shows (components/UndoToast.tsx)
 *   [          collapse the sidebar (layout/ProjectLayout.tsx)
 *   ?          this cheat sheet
 *
 * Keys are skipped while you type (inputs, text areas, editors), while a dialog is open (except
 * Esc and Cmd+Enter) and with Ctrl/Alt/Cmd (except the listed ones).
 *
 * A page can add its own key: give the button `data-shortcut="<name>"` (only "edit" is used now).
 */
import clsx from "clsx";
import { useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router";
import { NAV } from "@/layout/nav";
import { openLogStep } from "@/layout/logStep";
import { openNewItem, type NewItemKind } from "@/layout/newItem";
import { isTyping } from "./collapse";
import { Modal } from "./Modal";

export const OPEN_SHORTCUTS_EVENT = "cairn:open-shortcuts";

/** Open the cheat sheet from anywhere (the account menu does). */
export function openShortcuts(): void {
  window.dispatchEvent(new CustomEvent(OPEN_SHORTCUTS_EVENT));
}

const isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);
export const MOD = isMac ? "⌘" : "Ctrl";

/** The "C" key: which create form fits the page you are on (path after /p/<slug>/). */
const CREATE_FOR: [string, NewItemKind][] = [
  ["ideas", "idea"],
  ["discussions", "question"],
  ["tasks", "task"],
  ["meetings", "meeting"],
  ["decisions", "decision"],
  ["issues", "issue"],
  ["datasets", "dataset"],
  ["locations", "dataset"],
  ["experiments", "result"],
  ["results", "result"],
  ["runs", "result"],
  ["steps", "result"],
  ["docs", "doc"],
  ["files", "doc"],
];

export function createKindFor(rel: string): NewItemKind | null {
  const first = rel.split("/")[0] ?? "";
  return CREATE_FOR.find(([p]) => p === first)?.[1] ?? null;
}

function dialogOpen(): boolean {
  return !!document.querySelector("[role=dialog][aria-modal=true]");
}

function visible(el: HTMLElement): boolean {
  return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
}

/** The rows of the list on screen (J/K). */
function listRows(): HTMLElement[] {
  const main = document.getElementById("main") ?? document.querySelector("main");
  if (!main) return [];
  const marked = [...main.querySelectorAll<HTMLElement>("[data-row]")].filter(visible);
  if (marked.length) return marked;
  return [...main.querySelectorAll<HTMLElement>("ul > li")].filter((li) => visible(li) && li.querySelector("a[href]"));
}

function focusRow(step: 1 | -1) {
  const rows = listRows();
  if (!rows.length) return;
  const active = document.activeElement as HTMLElement | null;
  const at = rows.findIndex((r) => r === active || (active && r.contains(active)));
  const next = at < 0 ? (step === 1 ? 0 : rows.length - 1) : Math.min(rows.length - 1, Math.max(0, at + step));
  const row = rows[next];
  const target = row.matches("a[href], button") ? row : (row.querySelector<HTMLElement>("a[href], button") ?? row);
  if (target === row && !row.hasAttribute("tabindex")) row.tabIndex = -1;
  target.focus();
  target.scrollIntoView({ block: "nearest" });
}

function clickEdit(): boolean {
  const main = document.querySelector("main");
  if (!main) return false;
  const marked = main.querySelector<HTMLElement>('[data-shortcut="edit"]');
  if (marked && visible(marked)) {
    marked.click();
    return true;
  }
  const btn = [...main.querySelectorAll<HTMLElement>("button, a[href]")].find((b) => visible(b) && b.textContent?.trim() === "Edit" && !(b as HTMLButtonElement).disabled);
  if (btn) {
    btn.click();
    return true;
  }
  return false;
}

function openNewMenu() {
  const trigger = document.querySelector<HTMLButtonElement>('header button[aria-haspopup="menu"][aria-label="New"]');
  trigger?.click();
}

/** Mounted once per layout. The project keys (G …, C, E, L) work only inside a project. */
export function ShortcutsHost() {
  const { slug } = useParams();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [pendingG, setPendingG] = useState(false);
  const gTimer = useRef<number | undefined>(undefined);

  useEffect(() => {
    const onOpen = () => setOpen(true);
    window.addEventListener(OPEN_SHORTCUTS_EVENT, onOpen);
    return () => window.removeEventListener(OPEN_SHORTCUTS_EVENT, onOpen);
  }, []);

  useEffect(() => {
    const stopG = () => {
      window.clearTimeout(gTimer.current);
      setPendingG(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented) return;
      // Cmd/Ctrl+Enter: save the form you are typing in
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
        const el = document.activeElement as HTMLElement | null;
        const form = el?.closest("form");
        if (form) {
          e.preventDefault();
          form.requestSubmit();
        }
        return;
      }
      // Esc in a text field outside a dialog: leave the field, so the keys work again
      if (e.key === "Escape" && isTyping(e) && !dialogOpen()) {
        (document.activeElement as HTMLElement | null)?.blur();
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey || isTyping(e) || dialogOpen()) return;
      const key = e.key.toLowerCase();
      const base = slug ? `/p/${slug}` : null;

      if (pendingG) {
        stopG();
        const row = base ? NAV.find((it) => it.key === key) : undefined;
        if (row && base) {
          e.preventDefault();
          navigate(row.path ? `${base}/${row.path}` : base);
        }
        return;
      }
      if (e.key === "?") {
        e.preventDefault();
        setOpen(true);
        return;
      }
      if (e.shiftKey) return;
      if (key === "g" && base) {
        e.preventDefault();
        setPendingG(true);
        window.clearTimeout(gTimer.current);
        gTimer.current = window.setTimeout(() => setPendingG(false), 1500);
        return;
      }
      if (key === "j" || key === "k") {
        e.preventDefault();
        focusRow(key === "j" ? 1 : -1);
        return;
      }
      if (!base) return;
      if (key === "c") {
        e.preventDefault();
        const rel = window.location.pathname.slice(base.length).replace(/^\/+/, "");
        const kind = createKindFor(rel);
        if (kind) openNewItem(kind);
        else openNewMenu();
        return;
      }
      if (key === "e") {
        if (clickEdit()) e.preventDefault();
        return;
      }
      if (key === "l") {
        e.preventDefault();
        openLogStep();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.clearTimeout(gTimer.current);
    };
  }, [slug, navigate, pendingG]);

  return (
    <>
      {pendingG && (
        <div aria-hidden className="pointer-events-none fixed right-4 bottom-4 z-[70] rounded-control border border-line bg-surface px-2 py-1 text-meta text-muted shadow-md">
          <Kbd>G</Kbd> then a letter…
        </div>
      )}
      <ShortcutSheet open={open} onClose={() => setOpen(false)} inProject={!!slug} />
    </>
  );
}

/** A key cap. */
export function Kbd({ children, className }: { children: React.ReactNode; className?: string }) {
  return <kbd className={clsx("inline-flex min-w-5 items-center justify-center rounded border border-line bg-subtle px-1 font-sans text-meta text-muted", className)}>{children}</kbd>;
}

/** The keys of one shortcut as caps: "G H" -> [G][H]. */
export function Keys({ keys }: { keys: string }) {
  return (
    <span className="inline-flex items-center gap-1">
      {keys.split(" ").map((k, i) => (
        <Kbd key={i}>{k}</Kbd>
      ))}
    </span>
  );
}

type Line = [keys: string, what: string];

/** The one-screen cheat sheet ("?"). */
export function ShortcutSheet({ open, onClose, inProject }: { open: boolean; onClose: () => void; inProject: boolean }) {
  const go: Line[] = NAV.filter((it) => it.key).map((it) => [`G ${it.key!.toUpperCase()}`, it.label]);
  const act: Line[] = [
    ["C", "Create (on a list: a new item of that list)"],
    ["E", "Edit this item"],
    ["L", "Log a step"],
    ["/", "Search"],
    [`${MOD} K`, "Search and jump"],
    ["?", "These shortcuts"],
  ];
  const lists: Line[] = [
    ["J", "Next row"],
    ["K", "Previous row"],
    ["Enter", "Open the row"],
    ["[", "Collapse the sidebar"],
  ];
  const forms: Line[] = [
    [`${MOD} Enter`, "Save"],
    ["Esc", "Close, or leave the text field"],
    [`${MOD} Z`, "Undo (while the undo message shows)"],
  ];
  return (
    <Modal open={open} onClose={onClose} title="Keyboard shortcuts" size="lg">
      <div className="grid gap-x-8 gap-y-5 sm:grid-cols-2">
        {inProject && <Group title="Go to" lines={go} />}
        <div className="space-y-5">
          {inProject && <Group title="Actions" lines={act} />}
          {!inProject && <Group title="Actions" lines={act.filter(([k]) => !["C", "E", "L"].includes(k))} />}
          <Group title="Lists" lines={lists} />
          <Group title="Forms" lines={forms} />
        </div>
      </div>
      <p className="mt-5 text-meta text-muted">Keys do nothing while you type in a field.</p>
    </Modal>
  );
}

function Group({ title, lines }: { title: string; lines: Line[] }) {
  return (
    <section>
      <h3 className="mb-1.5 text-sm font-semibold text-muted">{title}</h3>
      <dl className="space-y-1">
        {lines.map(([keys, what]) => (
          <div key={keys} className="flex items-center justify-between gap-4 text-sm">
            <dt className="text-fg">{what}</dt>
            <dd className="shrink-0">
              <Keys keys={keys} />
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
