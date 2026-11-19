/**
 * Level 1 of the story: the path of stages (module M).
 * Horizontal on wide screens, vertical on phones. Arrow keys move between stages.
 * StoryStrip is the compact version for the Overview page.
 */
import clsx from "clsx";
import { ArrowRight, Check, MapPin } from "lucide-react";
import { useRef, type KeyboardEvent } from "react";
import { Link } from "react-router";
import { STAGE_STATUS_LABEL, countsLine, type Story, type StoryStage } from "@/api/story";
import { formatDate } from "@/components";

/** "Sep 2026 – Oct 2026", "12 Oct 2026", or "" */
export function dateRange(start: string | null | undefined, end: string | null | undefined, pattern = "d MMM yyyy"): string {
  const a = formatDate(start, pattern);
  const b = formatDate(end, pattern);
  if (!a && !b) return "";
  if (!a || !b || a === b) return a || b;
  return `${a} – ${b}`;
}

/** Short range for small places: "Sep – Oct 2026" style ("MMM yyyy"). */
export function monthRange(start: string | null | undefined, end: string | null | undefined): string {
  return dateRange(start, end, "MMM yyyy");
}

export function stageLabel(stage: string): string {
  return stage.charAt(0).toUpperCase() + stage.slice(1);
}

function StageDot({ stage, size = "md" }: { stage: StoryStage; size?: "sm" | "md" }) {
  const box = size === "sm" ? "h-4 w-4" : "h-9 w-9";
  if (stage.status === "done")
    return (
      <span className={clsx("relative z-10 flex shrink-0 items-center justify-center rounded-full bg-accent text-accent-fg", box)} aria-hidden>
        <Check size={size === "sm" ? 10 : 16} strokeWidth={2.5} />
      </span>
    );
  if (stage.status === "active")
    return (
      <span className={clsx("relative z-10 flex shrink-0 items-center justify-center rounded-full border-2 border-accent bg-surface", box)} aria-hidden>
        <span className={clsx("rounded-full bg-accent", size === "sm" ? "h-1.5 w-1.5" : "h-3 w-3", stage.here && "animate-pulse")} />
      </span>
    );
  return <span className={clsx("relative z-10 block shrink-0 rounded-full border-2 border-dashed border-line-strong bg-surface", box)} aria-hidden />;
}

/**
 * The path. `selected` = the stage shown below (level 2); `onSelect(stage)` zooms in.
 */
export function StoryPath({ story, selected, onSelect }: { story: Story; selected: string | null; onSelect: (stage: string) => void }) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const stages = story.stages;
  const focusAt = (i: number) => refs.current[(i + stages.length) % stages.length]?.focus();
  const onKey = (e: KeyboardEvent<HTMLButtonElement>, i: number) => {
    if (e.key === "ArrowRight" || e.key === "ArrowDown") {
      e.preventDefault();
      focusAt(i + 1);
    } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
      e.preventDefault();
      focusAt(i - 1);
    } else if (e.key === "Home") {
      e.preventDefault();
      focusAt(0);
    } else if (e.key === "End") {
      e.preventDefault();
      focusAt(stages.length - 1);
    }
  };
  // roving focus: the selected stage (or "here", or the first) is the one Tab lands on
  const tabStop = Math.max(0, stages.findIndex((s) => s.stage === (selected ?? story.here ?? stages[0]?.stage)));

  return (
    <nav aria-label="Story path">
      <ol className="flex flex-col md:flex-row md:items-stretch">
        {stages.map((s, i) => {
          const last = i === stages.length - 1;
          const isSel = selected === s.stage;
          const doneToNext = s.status === "done";
          return (
            <li key={s.stage} className="relative flex min-w-0 md:flex-1 md:flex-col md:items-stretch">
              {/* connector to the next stage */}
              {!last && (
                <span
                  aria-hidden
                  className={clsx(
                    "absolute z-0",
                    "top-11 bottom-0 left-[17px] w-0.5 md:top-[17px] md:bottom-auto md:left-1/2 md:h-0.5 md:w-full",
                    doneToNext ? "bg-accent" : "bg-line",
                  )}
                />
              )}
              <button
                ref={(el) => {
                  refs.current[i] = el;
                }}
                type="button"
                tabIndex={i === tabStop ? 0 : -1}
                aria-current={isSel ? "step" : undefined}
                aria-label={`${stageLabel(s.stage)}: ${STAGE_STATUS_LABEL[s.status]}${s.here ? ", you are here" : ""}. ${s.abstract}`}
                onClick={() => onSelect(s.stage)}
                onKeyDown={(e) => onKey(e, i)}
                className={clsx(
                  "group relative flex w-full gap-3 rounded-lg p-1 pb-5 text-left outline-offset-0 transition-colors md:flex-col md:items-center md:gap-2 md:px-1.5 md:pb-2 md:text-center",
                  isSel ? "bg-accent-soft/70" : "hover:bg-subtle/80",
                )}
              >
                <span className="relative flex flex-col items-center">
                  {s.here && (
                    <span className="absolute -top-0.5 left-11 z-20 hidden items-center gap-0.5 rounded-full bg-accent px-1.5 py-0.5 text-meta font-semibold whitespace-nowrap text-accent-fg shadow-sm md:-top-6 md:left-1/2 md:flex md:-translate-x-1/2">
                      <MapPin size={10} aria-hidden /> You are here
                    </span>
                  )}
                  <StageDot stage={s} />
                </span>
                <span className="min-w-0 flex-1 pt-0.5 md:w-full md:pt-0">
                  <span className="flex flex-wrap items-center gap-x-2 gap-y-0.5 md:justify-center">
                    <span className={clsx("text-sm font-semibold", s.status === "not_started" ? "text-muted" : "text-fg")}>{stageLabel(s.stage)}</span>
                    {s.here && (
                      <span className="inline-flex items-center gap-0.5 rounded-full bg-accent px-1.5 py-0.5 text-meta font-semibold text-accent-fg md:hidden">
                        <MapPin size={10} aria-hidden /> You are here
                      </span>
                    )}
                    {s.status !== "not_started" && <span className="text-meta text-muted md:hidden">{STAGE_STATUS_LABEL[s.status]}</span>}
                  </span>
                  <span className={clsx("mt-0.5 block text-xs leading-snug md:line-clamp-3", s.status === "not_started" ? "text-muted" : "text-muted group-hover:text-fg")}>{s.abstract}</span>
                  {(s.start_date || s.end_date) && <span className="mt-1 block text-meta text-muted tabular-nums">{monthRange(s.start_date, s.end_date)}</span>}
                  {(s.chapters > 0 || s.unsorted > 0) && (
                    <span className="mt-1 block text-meta text-muted">
                      {s.chapters > 0 && `${s.chapters} ${s.chapters === 1 ? "chapter" : "chapters"}`}
                      {s.chapters > 0 && s.unsorted > 0 && " · "}
                      {s.unsorted > 0 && `${s.unsorted} not in a chapter`}
                    </span>
                  )}
                </span>
              </button>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

/** Small path for phones once a stage is chosen: one segment per stage, tap to switch. */
export function MiniPath({ story, selected, onSelect }: { story: Story; selected: string | null; onSelect: (stage: string) => void }) {
  return (
    <nav aria-label="Story path">
      <ol className="flex gap-1">
        {story.stages.map((s) => {
          const isSel = s.stage === selected;
          return (
            <li key={s.stage} className="min-w-0 flex-1">
              <button
                type="button"
                onClick={() => onSelect(s.stage)}
                aria-current={isSel ? "step" : undefined}
                aria-label={`${stageLabel(s.stage)}: ${STAGE_STATUS_LABEL[s.status]}${s.here ? ", you are here" : ""}`}
                className="block w-full rounded py-1"
              >
                <span
                  className={clsx(
                    "block h-1.5 rounded-full",
                    s.status === "done" && "bg-accent",
                    s.status === "active" && "bg-accent/45",
                    s.status === "not_started" && "bg-line",
                    isSel && "ring-2 ring-accent ring-offset-1 ring-offset-surface",
                  )}
                />
                <span className={clsx("mt-1 block truncate text-center text-meta", isSel ? "font-semibold text-fg" : s.here ? "font-medium text-accent" : "text-muted")}>
                  {s.stage}
                </span>
              </button>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

/** Compact story strip: one segment per stage and the current stage's abstract. `openLink`
 * shows "Open the story" (off on Story › Numbers, where the Path tab is right above). */
export function StoryStrip({ story, base, openLink = true }: { story: Story; base: string; openLink?: boolean }) {
  const here = story.stages.find((s) => s.here) ?? null;
  return (
    <div className="rounded-lg border border-line bg-surface px-4 py-3 shadow-xs">
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-sm font-semibold text-fg">{openLink ? "Story" : "Where we are"}</h3>
        {openLink && (
          <Link to={`${base}/story${here ? `?stage=${here.stage}` : ""}`} className="inline-flex items-center gap-1 text-xs text-accent hover:underline">
            Open the story <ArrowRight size={12} aria-hidden />
          </Link>
        )}
      </div>
      <ol className="mt-3 flex gap-1" aria-label="Stages">
        {story.stages.map((s) => (
          <li key={s.stage} className="min-w-0 flex-1">
            <Link
              to={`${base}/story?stage=${s.stage}`}
              title={`${stageLabel(s.stage)} · ${STAGE_STATUS_LABEL[s.status]} — ${s.abstract}`}
              aria-label={`${stageLabel(s.stage)}: ${STAGE_STATUS_LABEL[s.status]}${s.here ? ", you are here" : ""}`}
              className="group block rounded focus-visible:outline-offset-1"
            >
              <span
                className={clsx(
                  "block h-1.5 rounded-full transition-opacity group-hover:opacity-80",
                  s.status === "done" && "bg-accent",
                  s.status === "active" && "bg-accent/45",
                  s.status === "not_started" && "bg-line",
                  s.here && "ring-2 ring-accent ring-offset-1 ring-offset-surface",
                )}
              />
              <span className={clsx("mt-1 block truncate text-center text-xs", s.here ? "font-semibold text-accent" : s.status === "not_started" ? "text-muted italic" : "text-muted")}>
                {s.stage}
              </span>
            </Link>
          </li>
        ))}
      </ol>
      <p className="mt-2 flex min-w-0 items-start gap-1.5 text-sm text-fg">
        {here ? (
          <>
            <MapPin size={14} className="mt-0.5 shrink-0 text-accent" aria-hidden />
            <span className="min-w-0">
              <span className="font-medium">{stageLabel(here.stage)}:</span> <span className="text-muted">{here.abstract}</span>
            </span>
          </>
        ) : (
          <span className="text-muted">Nothing logged yet. The story fills itself as steps, results and decisions come in.</span>
        )}
      </p>
      {story.counts.total > 0 && (
        <p className="mt-1 text-xs text-muted">
          {story.chapters > 0 ? `${story.chapters} ${story.chapters === 1 ? "chapter" : "chapters"} · ` : ""}
          {countsLine(story.counts, 3)}
        </p>
      )}
    </div>
  );
}
