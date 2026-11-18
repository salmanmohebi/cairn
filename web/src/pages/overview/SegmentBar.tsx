import clsx from "clsx";

export type Segment = { key: string; label: string; value: number; className: string };

/**
 * A thin stacked bar (part-of-whole). Segments are separated by a 2px gap; each one shows its
 * label and count on hover. Always pair it with a legend that shows the numbers, so the meaning
 * does not depend on color.
 */
export function SegmentBar({ segments, label, className }: { segments: Segment[]; label: string; className?: string }) {
  const shown = segments.filter((s) => s.value > 0);
  const total = shown.reduce((n, s) => n + s.value, 0);
  const text = `${label}: ${shown.map((s) => `${s.value} ${s.label}`).join(", ") || "none"}`;
  return (
    <div role="img" aria-label={text} title={text} className={clsx("flex h-2 w-full gap-[2px] overflow-hidden rounded-full bg-subtle", className)}>
      {shown.map((s) => (
        <span key={s.key} title={`${s.value} ${s.label}`} className={clsx("h-full first:rounded-l-full last:rounded-r-full", s.className)} style={{ flexGrow: s.value, flexBasis: 0, minWidth: 4 }} />
      ))}
      {total === 0 && <span className="sr-only">none</span>}
    </div>
  );
}
