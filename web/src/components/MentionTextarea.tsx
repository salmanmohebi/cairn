/**
 * Textarea with @mention autocomplete of project members (module J owns this file).
 * Props: all <textarea> props (plus label/hint/error of Textarea) and projectSlug.
 * Type "@" and a few letters; pick a member with the arrow keys and Enter/Tab, or click.
 * The backend (cairn.notify) turns "@Full Name" into a notification for that member.
 */
import clsx from "clsx";
import { forwardRef, useCallback, useId, useLayoutEffect, useMemo, useRef, useState, type ChangeEvent, type KeyboardEvent } from "react";
import { useMembers, type Member } from "@/api/core";
import { Avatar } from "./ActorBadge";
import { Textarea, type TextareaProps } from "./Textarea";

export type MentionTextareaProps = TextareaProps & { projectSlug: string };

type Query = { start: number; end: number; text: string };

/** The "@abc" being typed just before the caret, if any. */
function queryAt(value: string, caret: number): Query | null {
  const before = value.slice(0, caret);
  const at = before.lastIndexOf("@");
  if (at < 0) return null;
  const prev = at === 0 ? " " : before[at - 1];
  if (!/[\s(\[{>,;]/.test(prev)) return null;
  const text = before.slice(at + 1);
  if (text.length > 40 || /[\n@]/.test(text) || (text.match(/ /g)?.length ?? 0) > 1) return null;
  return { start: at, end: caret, text };
}

function rank(m: Member, q: string): number {
  const name = m.user.name.toLowerCase();
  const email = m.email.toLowerCase();
  if (!q) return 1;
  if (name.startsWith(q)) return 0;
  if (name.split(/\s+/).some((w) => w.startsWith(q))) return 1;
  if (email.startsWith(q)) return 2;
  if (name.includes(q) || email.includes(q)) return 3;
  return -1;
}

export const MentionTextarea = forwardRef<HTMLTextAreaElement, MentionTextareaProps>(function MentionTextarea(
  { projectSlug, onChange, onKeyDown, onBlur, onFocus, onSelect, wrapperClassName, ...rest },
  ref,
) {
  const inner = useRef<HTMLTextAreaElement | null>(null);
  const [active, setActive] = useState(false);
  const [query, setQuery] = useState<Query | null>(null);
  const [index, setIndex] = useState(0);
  const pendingCaret = useRef<{ value: string; caret: number } | null>(null);
  const { data: members } = useMembers(active ? projectSlug : undefined);

  const setRefs = useCallback(
    (el: HTMLTextAreaElement | null) => {
      inner.current = el;
      if (typeof ref === "function") ref(el);
      else if (ref) ref.current = el;
    },
    [ref],
  );

  const matches = useMemo(() => {
    if (!query || !members) return [];
    const q = query.text.toLowerCase().trim();
    return members
      .map((m) => [m, rank(m, q)] as const)
      .filter(([, r]) => r >= 0)
      .sort((a, b) => a[1] - b[1] || a[0].user.name.localeCompare(b[0].user.name))
      .slice(0, 6)
      .map(([m]) => m);
  }, [query, members]);

  const refresh = (el: HTMLTextAreaElement) => {
    const q = queryAt(el.value, el.selectionStart ?? el.value.length);
    setQuery(q);
    setIndex(0);
  };

  const pick = (m: Member) => {
    const el = inner.current;
    if (!el || !query) return;
    const insert = `@${m.user.name} `;
    const next = el.value.slice(0, query.start) + insert + el.value.slice(query.end);
    // set the value the React way, so the parent's onChange runs
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set;
    setter?.call(el, next);
    // Put the caret after the mention at once (setting the value moves it to the end). Not in a
    // later frame: keys typed before that frame would land at the end and then the caret would
    // jump back, garbling the text ("@Bob can you" saved as "@Bob you can").
    const caret = query.start + insert.length;
    el.focus();
    el.setSelectionRange(caret, caret);
    pendingCaret.current = { value: next, caret };
    el.dispatchEvent(new Event("input", { bubbles: true }));
    setQuery(null);
  };

  // After the parent re-rendered with the new value, keep the caret after the mention (runs
  // before the browser handles the next key).
  useLayoutEffect(() => {
    const p = pendingCaret.current;
    const el = inner.current;
    if (!p || !el) return;
    pendingCaret.current = null;
    if (el.value === p.value && el.selectionStart !== p.caret) el.setSelectionRange(p.caret, p.caret);
  });

  const open = !!query && matches.length > 0;
  const listId = "mentions" + useId().replace(/[^a-zA-Z0-9]/g, "");

  const handleKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (open) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setIndex((i) => (i + 1) % matches.length);
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        setIndex((i) => (i - 1 + matches.length) % matches.length);
        return;
      }
      if ((e.key === "Enter" && !e.metaKey && !e.ctrlKey) || e.key === "Tab") {
        e.preventDefault();
        pick(matches[Math.min(index, matches.length - 1)]);
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        setQuery(null);
        return;
      }
    }
    onKeyDown?.(e);
  };

  return (
    <div className={clsx("relative", wrapperClassName)}>
      <Textarea
        ref={setRefs}
        {...rest}
        // a textarea cannot be a combobox (ARIA in HTML), so no aria-expanded: the list is announced
        // through aria-controls + aria-activedescendant while it is open (A13)
        aria-autocomplete="list"
        aria-controls={open ? listId : undefined}
        aria-activedescendant={open ? `${listId}-${Math.min(index, matches.length - 1)}` : undefined}
        onFocus={(e) => {
          setActive(true);
          onFocus?.(e);
        }}
        onChange={(e: ChangeEvent<HTMLTextAreaElement>) => {
          refresh(e.currentTarget);
          onChange?.(e);
        }}
        onSelect={(e) => {
          refresh(e.currentTarget);
          onSelect?.(e);
        }}
        onKeyDown={handleKey}
        onBlur={(e) => {
          setTimeout(() => setQuery(null), 150);
          onBlur?.(e);
        }}
      />
      {open && (
        <ul id={listId} role="listbox" aria-label="Mention a member" className="absolute left-0 z-40 mt-1 w-full max-w-xs overflow-hidden rounded-lg border border-line bg-surface p-1 shadow-lg">
          {matches.map((m, i) => (
            <li
              key={m.user.id}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={i === index}
              onMouseDown={(e) => {
                e.preventDefault();
                pick(m);
              }}
              onMouseEnter={() => setIndex(i)}
              className={clsx("flex w-full cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-left text-sm", i === index ? "bg-subtle text-fg" : "text-fg")}
            >
              <Avatar name={m.user.name} size={20} />
              <span className="min-w-0 flex-1 truncate font-medium">{m.user.name}</span>
              <span className="hidden truncate text-xs text-muted sm:inline">{m.email}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
});
