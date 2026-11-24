/**
 * "Doing now" on Home: people and agents and what they work on right now (open steps, running
 * runs, agents active in the last 30 minutes, tasks in Doing with someone on them). One row:
 * who (agent for person) - what - since when. Hidden when nothing is going on.
 * Data: home-summary.doing_now (GET /projects/{slug}/doing has the same; MCP doing_now).
 */
import { Activity, CircleDot, FlaskConical, ListChecks, type LucideIcon } from "lucide-react";
import { Link } from "react-router";
import { ActorBadge, DotBadge, TimeAgo, type BadgeTone } from "@/components";
import { LiteSection } from "@/layout/LiteParts";
import type { AgentStateKey, DoingNow as DoingNowData, DoingRow } from "./homeSummary";

const ICONS: Record<DoingRow["kind"], { icon: LucideIcon; label: string }> = {
  step: { icon: CircleDot, label: "Step" },
  run: { icon: FlaskConical, label: "Run" },
  task: { icon: ListChecks, label: "Task" },
  session: { icon: Activity, label: "Agent" },
};

const STATE: Record<AgentStateKey, { tone: BadgeTone; label: string }> = {
  working: { tone: "info", label: "Agent working" },
  waiting: { tone: "warn", label: "Waiting for you" },
  done: { tone: "ok", label: "Agent done" },
  failed: { tone: "danger", label: "Agent failed" },
};

/** The small state of a task an agent works on (also for the Tasks page). */
export function AgentStateChip({ state, title }: { state: AgentStateKey; title?: string }) {
  const s = STATE[state];
  return (
    <DotBadge tone={s.tone} title={title}>
      {s.label}
    </DotBadge>
  );
}

/** The chip of a Doing now row: the agent state of a task, or "Lost?" for a run with no sign of
 * life for 48 h (computed, never written to the record). */
function RowState({ state }: { state: DoingRow["state"] }) {
  if (!state) return null;
  if (state === "lost")
    return (
      <DotBadge tone="warn" title="No sign of life for 48 hours">
        Lost?
      </DotBadge>
    );
  return <AgentStateChip state={state} />;
}

export function DoingNowSection({ data }: { data: DoingNowData | undefined }) {
  if (!data || data.items.length === 0) return null;
  const more = data.total - data.items.length;
  return (
    <LiteSection id="doing-now" title="Doing now">
      <ul className="divide-y divide-line border-y border-line">
        {data.items.map((r) => {
          const k = ICONS[r.kind];
          return (
            <li key={`${r.kind}:${r.id}`} data-row className="group relative flex items-start gap-3 py-2 hover:bg-subtle/50 sm:items-center sm:px-2">
              <k.icon size={15} className="mt-0.5 shrink-0 text-muted sm:mt-0" aria-label={k.label} />
              <div className="flex min-w-0 flex-1 flex-col gap-x-2 sm:flex-row sm:items-center">
                <ActorBadge actor={r.who} size="sm" className="shrink-0 text-meta text-muted" />
                <span className="hidden text-muted sm:inline" aria-hidden>
                  ·
                </span>
                <Link to={r.url} className="min-w-0 truncate text-sm text-fg after:absolute after:inset-0 after:content-[''] group-hover:text-accent">
                  {r.what}
                </Link>
                {r.state && (
                  <span className="mt-1 sm:hidden">
                    <RowState state={r.state} />
                  </span>
                )}
              </div>
              <div className="relative flex shrink-0 items-center gap-2 text-meta text-muted">
                {r.state && (
                  <span className="hidden sm:inline-flex">
                    <RowState state={r.state} />
                  </span>
                )}
                {r.since && <TimeAgo date={r.since} />}
              </div>
            </li>
          );
        })}
      </ul>
      {more > 0 && <p className="mt-1.5 text-meta text-muted">and {more} more</p>}
    </LiteSection>
  );
}
