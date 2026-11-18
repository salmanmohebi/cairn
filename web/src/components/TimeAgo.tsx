import { format, formatDistanceToNowStrict } from "date-fns";

/** "3 min ago", with the exact date and time on hover. */
export function TimeAgo({ date, className }: { date: string | Date | null | undefined; className?: string }) {
  if (!date) return null;
  const d = typeof date === "string" ? new Date(date) : date;
  if (Number.isNaN(d.getTime())) return null;
  const diff = Date.now() - d.getTime();
  const text = Math.abs(diff) < 45_000 ? "just now" : `${formatDistanceToNowStrict(d)} ${diff >= 0 ? "ago" : "from now"}`;
  return (
    <time dateTime={d.toISOString()} title={format(d, "PPpp")} className={className ?? "text-muted"}>
      {text}
    </time>
  );
}

export function formatDate(date: string | Date | null | undefined, pattern = "d MMM yyyy"): string {
  if (!date) return "";
  const d = typeof date === "string" ? new Date(date) : date;
  return Number.isNaN(d.getTime()) ? "" : format(d, pattern);
}
