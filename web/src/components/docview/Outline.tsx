/**
 * The left outline of a document: its headings (h1-h4), sticky, with the current one marked.
 */
import clsx from "clsx";
import { ListTree } from "lucide-react";
import { useEffect, useState } from "react";
import { headingText } from "./anchors";
import { scrollBehavior } from "../motion";

export type OutlineItem = { id: string; text: string; level: number };

/** Headings with an id inside `root` (rehype-slug gives them ids). */
export function readOutline(root: HTMLElement | null): OutlineItem[] {
  if (!root) return [];
  return Array.from(root.querySelectorAll<HTMLElement>("h1[id], h2[id], h3[id], h4[id]")).map((h) => ({
    id: h.id,
    text: headingText(h),
    level: Number(h.tagName[1]),
  }));
}

export function Outline({ items, className }: { items: OutlineItem[]; className?: string }) {
  const [current, setCurrent] = useState<string | null>(null);

  useEffect(() => {
    if (!items.length) return;
    const onScroll = () => {
      let cur: string | null = null;
      for (const it of items) {
        const el = document.getElementById(it.id);
        if (!el) continue;
        if (el.getBoundingClientRect().top <= 110) cur = it.id;
        else break;
      }
      setCurrent(cur ?? items[0].id);
    };
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, [items]);

  if (items.length < 2) return null;
  const minLevel = Math.min(...items.map((i) => i.level));
  return (
    <nav aria-label="Outline" className={clsx("docview-noprint text-sm", className)}>
      <p className="mb-2 flex items-center gap-1.5 text-xs font-semibold tracking-wide text-muted uppercase">
        <ListTree size={13} aria-hidden /> Outline
      </p>
      <ul className="space-y-0.5 border-l border-line">
        {items.map((it) => (
          <li key={it.id}>
            <a
              href={`#${it.id}`}
              onClick={(e) => {
                e.preventDefault();
                const el = document.getElementById(it.id);
                el?.scrollIntoView({ behavior: scrollBehavior(), block: "start" });
                history.replaceState(history.state, "", `#${it.id}`);
                setCurrent(it.id);
              }}
              aria-current={current === it.id ? "location" : undefined}
              className={clsx(
                "-ml-px block truncate border-l-2 py-0.5 pr-1 leading-snug",
                current === it.id ? "border-accent font-medium text-fg" : "border-transparent text-muted hover:text-fg",
              )}
              style={{ paddingLeft: `${0.6 + (it.level - minLevel) * 0.75}rem` }}
              title={it.text}
            >
              {it.text}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
