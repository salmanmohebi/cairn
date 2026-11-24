/** List rows shared by Experiments and its "All …" lists: a result, a step. */
import clsx from "clsx";
import { FileText, Terminal } from "lucide-react";
import { Link } from "react-router";
import type { Result, Step } from "@/api/log";
import { ActorBadge, IssueBadge, TimeAgo } from "@/components";
import { TrustChip } from "@/components/TrustChip";
import { LiteRow, QuietStatus } from "@/layout/LiteParts";
import { OUTCOME_WORD, type TrustResult } from "../log/resultTrust";
import { formatDuration, sourceNote } from "../log/shared";

/** One result: a small figure, the claim, who and when; status and open issues on the right. */
export function ResultRow({ slug, r }: { slug: string; r: Result }) {
  const img = r.figures.find((f) => f.content_type.startsWith("image/"));
  const retracted = r.status === "retracted";
  const outcome = (r as TrustResult).outcome;
  return (
    <li className="group relative flex items-start gap-3 py-3 hover:bg-subtle/50 sm:px-2">
      <div className="flex h-12 w-16 shrink-0 items-center justify-center overflow-hidden rounded-control bg-subtle">
        {img ? <img src={img.url} alt="" loading="lazy" className="h-full w-full object-cover" /> : <FileText size={16} className="text-muted" aria-hidden />}
      </div>
      <div className="min-w-0 flex-1">
        <Link
          to={`/p/${slug}/results/${r.id}`}
          className={clsx("line-clamp-2 font-medium after:absolute after:inset-0 after:content-[''] group-hover:text-accent", retracted ? "text-muted line-through" : "text-fg")}
        >
          {r.title}
        </Link>
        <p className="mt-1 flex flex-wrap items-center gap-x-2 text-meta text-muted">
          <ActorBadge actor={r.created_by} size="sm" showAvatar={false} />
          <span aria-hidden>·</span>
          <TimeAgo date={r.created_at} />
          {r.status === "draft" && (
            <>
              <span aria-hidden>·</span>
              <span>Draft</span>
            </>
          )}
          {outcome && outcome !== "positive" && (
            <>
              <span aria-hidden>·</span>
              <span className="text-fg">{OUTCOME_WORD[outcome]}</span>
            </>
          )}
        </p>
      </div>
      <div className="relative z-10 flex max-w-[45%] shrink-0 flex-col items-end gap-1 pt-0.5">
        <TrustChip trust={(r as TrustResult).trust} short />
        <IssueBadge hits={r.open_issues} />
      </div>
    </li>
  );
}

/** "17 Nov 2026" for a YYYY-MM-DD day (no time zone shift). */
export function formatDay(day: string): string {
  const [y, m, d] = day.split("-").map(Number);
  if (!y || !m || !d) return day;
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
}

/** When the work was done: the day it was done (done_on) when set, else the time it started. */
function When({ step }: { step: Step }) {
  if (step.done_on) return <span className="whitespace-nowrap">{formatDay(step.done_on)}</span>;
  return <TimeAgo date={step.started_at ?? step.created_at} />;
}

/** One step as a list row: title, why (or the command), who, when, how long; status on the right. */
export function StepRow({ slug, step }: { slug: string; step: Step }) {
  return (
    <LiteRow
      to={`/p/${slug}/steps/${step.id}`}
      title={step.title}
      sub={
        step.why ||
        (step.command ? (
          <span className="inline-flex max-w-full items-center gap-1.5 font-mono text-xs">
            <Terminal size={11} className="shrink-0" aria-hidden />
            <span className="truncate">{step.command}</span>
          </span>
        ) : undefined)
      }
      meta={
        <>
          <ActorBadge actor={step.created_by} size="sm" showAvatar={false} />
          {sourceNote(step.source) && <span>{sourceNote(step.source)}</span>}
          <span aria-hidden>·</span>
          <When step={step} />
          {step.duration_s !== null && (
            <>
              <span aria-hidden>·</span>
              <span>{formatDuration(step.duration_s)}</span>
            </>
          )}
          {step.run && (
            <>
              <span aria-hidden>·</span>
              <span className="min-w-0 truncate">run {step.run.title}</span>
            </>
          )}
          {step.exit_code !== null && step.exit_code !== 0 && (
            <>
              <span aria-hidden>·</span>
              <span className="text-danger">exit {step.exit_code}</span>
            </>
          )}
        </>
      }
      right={<QuietStatus status={step.status} />}
    />
  );
}

