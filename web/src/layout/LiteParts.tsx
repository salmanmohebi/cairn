/**
 * Small building blocks of the Cairn Lite list pages (layout/lite.ts): a calm section with a
 * heading, and lists with thin dividers instead of boxes. One look for Home, Ideas, Data,
 * Experiments, Docs, Meetings and Decisions in Lite.
 */
import clsx from "clsx";
import { ChevronRight, Search } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { ApiError } from "@/api/client";
import { Dot } from "@/components/Badge";
import { useLite } from "./lite";
import { liteStatusLabel, statusLabel, statusTone } from "@/components/StatusBadge";

/** A section of a Lite page: a heading (h2), an optional count and link on the right. */
export function LiteSection({
  title,
  count,
  link,
  action,
  children,
  className,
  id,
}: {
  title: ReactNode;
  count?: number;
  /** a quiet link at the right of the heading ("All issues") */
  link?: { to: string; label: string };
  /** a small button at the right of the heading */
  action?: ReactNode;
  children: ReactNode;
  className?: string;
  id?: string;
}) {
  return (
    <section className={clsx("mt-10 first:mt-0", className)} aria-labelledby={id}>
      <div className="mb-2 flex items-baseline justify-between gap-3">
        <h2 id={id} className="text-section text-fg">
          {title}
          {count !== undefined && <span className="ml-2 text-sm font-normal text-muted">{count}</span>}
        </h2>
        <div className="flex shrink-0 items-center gap-3">
          {action}
          {link && <LiteLink to={link.to}>{link.label}</LiteLink>}
        </div>
      </div>
      {children}
    </section>
  );
}

/** A quiet text link with a small chevron ("All runs ›"). */
export function LiteLink({ to, children, className }: { to: string; children: ReactNode; className?: string }) {
  return (
    <Link to={to} className={clsx("inline-flex items-center gap-0.5 text-sm text-muted hover:text-accent", className)}>
      {children}
      <ChevronRight size={14} aria-hidden />
    </Link>
  );
}

/** A list with thin lines between the rows (no box around it). */
export function LiteList({ children, className }: { children: ReactNode; className?: string }) {
  return <ul className={clsx("divide-y divide-line border-y border-line", className)}>{children}</ul>;
}

/**
 * One row: a title link (the whole row is clickable), an optional line below, and things on the
 * right (a status badge). `leading`: a small icon or date at the left.
 */
export function LiteRow({
  to,
  title,
  sub,
  meta,
  right,
  leading,
  dim,
}: {
  to: string;
  title: ReactNode;
  /** one line of text under the title (clamped) */
  sub?: ReactNode;
  /** small meta text (author, date) */
  meta?: ReactNode;
  right?: ReactNode;
  leading?: ReactNode;
  /** a closed or old item: muted title */
  dim?: boolean;
}) {
  return (
    <li className="group relative flex items-start gap-3 py-3 hover:bg-subtle/50 sm:px-2">
      {leading && <div className="mt-0.5 shrink-0">{leading}</div>}
      <div className="min-w-0 flex-1">
        <Link to={to} className={clsx("font-medium break-words after:absolute after:inset-0 after:content-[''] group-hover:text-accent", dim ? "text-muted" : "text-fg")}>
          {title}
        </Link>
        {sub && <p className="mt-0.5 line-clamp-1 text-sm text-muted">{sub}</p>}
        {meta && <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-meta text-muted">{meta}</div>}
      </div>
      {right && <div className="relative z-10 flex shrink-0 items-center gap-2 pt-0.5">{right}</div>}
    </li>
  );
}

/** A short empty line inside a section ("No open issues."). */
export function LiteEmpty({ children }: { children: ReactNode }) {
  return <p className="border-y border-line py-4 text-sm text-muted">{children}</p>;
}

/** Plain text of a short Markdown snippet (for one-line previews). */
export function plainText(md: string | null | undefined): string {
  return (md ?? "")
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/\[\[([^\]|]+)\|([^\]]+)\]\]/g, "$2")
    .replace(/\[\[(?:[a-z_]+:)?([^\]]+)\]\]/g, "$1")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/[#>*_`~]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

/** A small segmented filter ("All / Ideas / Questions"): buttons with aria-pressed. */
export function Segmented<T extends string>({ label, value, options, onChange }: { label: string; value: T; options: { value: T; label: string }[]; onChange: (v: T) => void }) {
  return (
    <div role="group" aria-label={label} className="inline-flex shrink-0 rounded-control bg-subtle p-0.5">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={value === o.value}
          onClick={() => onChange(o.value)}
          className={clsx(
            "h-7 rounded-[5px] px-3 text-sm transition-colors",
            value === o.value ? "bg-surface font-medium text-fg shadow-xs" : "text-muted hover:text-fg",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** A quiet search box. `onChange` runs 250 ms after typing stops. */
export function LiteSearch({ value, onChange, placeholder, className }: { value: string; onChange: (v: string) => void; placeholder: string; className?: string }) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  useEffect(() => {
    if (text === value) return;
    const t = setTimeout(() => onChange(text.trim()), 250);
    return () => clearTimeout(t);
    // only the typed text starts the timer
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text]);
  return (
    <div className={clsx("relative min-w-0", className)}>
      <Search size={15} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-muted" aria-hidden />
      <input
        type="search"
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder={placeholder}
        aria-label={placeholder}
        className="h-8 w-full rounded-control border border-line bg-surface pr-2 pl-8 text-sm text-fg placeholder:text-muted focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20"
      />
    </div>
  );
}

/** A status as a colored dot and a muted word, without a chip border (calm lists in Lite). */
export function QuietStatus({ status, className }: { status: string | null | undefined; className?: string }) {
  // human words in Lite; Full keeps the stored words (pages like Experiments show in both modes)
  const [lite] = useLite();
  if (!status) return null;
  return (
    <span className={clsx("inline-flex items-center gap-1.5 text-meta whitespace-nowrap text-muted", className)}>
      <Dot tone={statusTone(status)} />
      {lite ? liteStatusLabel(status) : statusLabel(status)}
    </span>
  );
}

/** True when a list answered 403 or 404: the part is not shared with this guest, so a Lite page
 * leaves that section out instead of showing an error. */
export function notShared(e: unknown): boolean {
  return e instanceof ApiError && (e.status === 403 || e.status === 404);
}
