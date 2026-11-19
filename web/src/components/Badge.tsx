import clsx from "clsx";
import type { ReactNode } from "react";

/**
 * Badges (B2, docs/DESIGN.md). One API:
 * - StatusBadge (./StatusBadge): a dot in the meaning color + the word. Use for status values.
 * - StageBadge (./StageBadge): a neutral chip with a small colored dot.
 * - Tag: a neutral chip for tags and labels people choose.
 * - TypeLabel: neutral small caps for "what kind of thing" (Result, Dataset, …).
 * - Badge: a filled chip in a tone. Keep it for counts and rare highlights; at most two colored
 *   badges per card.
 */
export type BadgeTone = "neutral" | "accent" | "ok" | "warn" | "danger" | "info" | "violet";

const tones: Record<BadgeTone, string> = {
  neutral: "bg-subtle text-muted border-line",
  accent: "bg-accent-soft text-accent border-transparent",
  ok: "bg-ok-soft text-ok border-transparent",
  warn: "bg-warn-soft text-warn border-transparent",
  danger: "bg-danger-soft text-danger border-transparent",
  info: "bg-info-soft text-info border-transparent",
  violet: "bg-violet-soft text-violet border-transparent",
};

/** Dot colors per tone (the meaning colors; neutral is the strong line color). */
export const dotTones: Record<BadgeTone, string> = {
  neutral: "bg-line-strong",
  accent: "bg-accent",
  ok: "bg-ok",
  warn: "bg-warn",
  danger: "bg-danger",
  info: "bg-info",
  violet: "bg-violet",
};

const chip = "inline-flex items-center gap-1 rounded-control border px-2 py-0.5 text-meta font-medium whitespace-nowrap";

export function Badge({ tone = "neutral", icon, className, children, title }: { tone?: BadgeTone; icon?: ReactNode; className?: string; children: ReactNode; title?: string }) {
  return (
    <span title={title} className={clsx(chip, tones[tone], className)}>
      {icon}
      {children}
    </span>
  );
}

/** A 6 px round dot in a tone (decoration: hidden from screen readers; the word next to it says it). */
export function Dot({ tone = "neutral", className }: { tone?: BadgeTone; className?: string }) {
  return <span aria-hidden className={clsx("inline-block size-1.5 shrink-0 rounded-full", dotTones[tone], className)} />;
}

/** Neutral chip with a colored dot and a word: the base of StatusBadge and StageBadge. */
export function DotBadge({ tone = "neutral", className, children, title }: { tone?: BadgeTone; className?: string; children: ReactNode; title?: string }) {
  return (
    <span title={title} className={clsx(chip, "gap-1.5 border-line bg-surface text-fg", className)}>
      <Dot tone={tone} />
      {children}
    </span>
  );
}

/** A neutral tag (labels people choose: tags, kinds, roles). */
export function Tag({ className, children, title, icon }: { className?: string; children: ReactNode; title?: string; icon?: ReactNode }) {
  return (
    <span title={title} className={clsx(chip, "border-line bg-subtle text-muted", className)}>
      {icon}
      {children}
    </span>
  );
}

/** "What kind of thing": neutral 12 px small caps, e.g. RESULT, DATASET. */
export function TypeLabel({ className, children }: { className?: string; children: ReactNode }) {
  return <span className={clsx("text-meta font-medium tracking-wide text-muted uppercase", className)}>{children}</span>;
}
