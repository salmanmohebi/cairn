/**
 * Status (SPEC-V2 P.1, sidebar row "Status"): one page with the current situation of the project,
 * without the history: the data in use now, the best run per group, the main results, the
 * decisions in force, open questions, next steps and paper status. Items are picked
 * automatically from the current data (active datasets, checked results, accepted decisions...).
 *
 * Curation (GET /status, POST /status/pins): editors can pin datasets, runs, results and
 * decisions. Pinned items show first, and the automatic picks of that section fold away. The pins
 * and the text of each section live in the project folder as status.md (easy to edit by hand).
 * "Make presentation" turns the page into a draft Marp deck (Docs › Presentations).
 */
import clsx from "clsx";
import { AlertTriangle, Database, FileText, HelpCircle, ListTodo, Pin, PinOff, Play, Presentation, Scale, Send, Sparkles } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { useProjectSlug } from "@/api/core";
import { useDatasets, useIssues, type Dataset } from "@/api/data";
import { CLOSED_SUBMISSION_STATUSES, SUBMISSION_STATUS_LABELS, useSubmissions } from "@/api/extras";
import { useResults, useRuns, type Result, type Run } from "@/api/log";
import { useThreads } from "@/api/talk";
import { useDecisions, useTasks, type Task } from "@/api/tasks";
import { usePin, useStatus, type ProjectStatus, type StatusItem } from "@/api/status";
import { Badge, ButtonLink, Button, Card, Markdown, PageHeader, Select, Spinner, StatusBadge, formatDate } from "@/components";
import { NewDeckModal } from "./PresentationsPage";

/** What the sections need from GET /status: the pins, the text from status.md, and edit rights. */
type Curation = { slug: string; status: ProjectStatus | undefined; canEdit: boolean; pinnedRefs: Set<string> };

function useCuration(slug: string): Curation {
  const { data } = useStatus(slug);
  const pinnedRefs = useMemo(() => {
    const out = new Set<string>();
    if (data) for (const it of [...data.data.items, ...data.results.items, ...data.decisions.items, ...data.models.pinned]) if (it.pinned) out.add(`${it.type}:${it.id}`);
    return out;
  }, [data]);
  return { slug, status: data, canEdit: !!data?.can_edit, pinnedRefs };
}

export default function StatusPage() {
  const slug = useProjectSlug();
  const cur = useCuration(slug);
  const [deck, setDeck] = useState(false);
  const st = cur.status;
  return (
    <div>
      <PageHeader
        title="Status"
        description="Where the project stands now: the data we use, the best runs, the main results and what is still open. Old and failed things are hidden; the full history is in the Log."
        actions={
          cur.canEdit && (
            <>
              <Button variant="primary" icon={<Presentation size={15} />} onClick={() => setDeck(true)}>
                Make presentation
              </Button>
              <ButtonLink to={`/p/${slug}/files/${st?.file ?? "status.md"}`} icon={<FileText size={15} />} title="Pins and the text of each section live in this file">
                Edit status.md
              </ButtonLink>
            </>
          )
        }
      />
      {st?.goal && <p className="mb-6 max-w-3xl rounded-lg border border-line bg-surface px-4 py-3 text-sm text-fg">{st.goal}</p>}
      <div className="space-y-6">
        <DataNow cur={cur} />
        <Models cur={cur} />
        <MainResults cur={cur} />
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <DecisionsInForce cur={cur} />
          <OpenQuestions slug={slug} text={st?.questions.text} />
          <NextSteps slug={slug} text={st?.next_steps.text} />
          <PaperStatus slug={slug} text={st?.papers.text} />
        </div>
      </div>
      <NewDeckModal slug={slug} open={deck} onClose={() => setDeck(false)} />
    </div>
  );
}

// ---------------------------------------------------------------- helpers

function Section({ icon, title, actions, text, slug, children }: { icon: ReactNode; title: string; actions?: ReactNode; text?: string; slug?: string; children: ReactNode }) {
  return (
    <Card
      flush
      title={
        <span className="inline-flex items-center gap-2">
          <span className="text-muted">{icon}</span>
          {title}
        </span>
      }
      actions={actions}
    >
      {text?.trim() && (
        <div className="border-b border-line px-4 py-3">
          <Markdown projectSlug={slug} compact>
            {text}
          </Markdown>
        </div>
      )}
      {children}
    </Card>
  );
}

/** Pin or unpin an item on the Status page (editors). */
function PinButton({ cur, type, id }: { cur: Curation; type: string; id: string }) {
  const pin = usePin(cur.slug);
  if (!cur.canEdit) return null;
  const on = cur.pinnedRefs.has(`${type}:${id}`);
  return (
    <button
      type="button"
      className="inline-flex shrink-0 items-center rounded p-1 text-muted hover:bg-subtle hover:text-fg disabled:opacity-50"
      onClick={() => pin.mutate({ ref: `${type}:${id}`, pinned: !on })}
      disabled={pin.isPending}
      title={on ? "Unpin from Status" : "Pin to Status: show it first"}
      aria-label={on ? "Unpin from Status" : "Pin to Status"}
      aria-pressed={on}
    >
      {on ? <PinOff size={13} /> : <Pin size={13} />}
    </button>
  );
}

/** The items pinned by hand (status.md), shown before the automatic picks. */
function PinnedList({ cur, items }: { cur: Curation; items: StatusItem[] }) {
  if (items.length === 0) return null;
  return (
    <ul className="divide-y divide-line border-b border-line bg-accent-soft/30">
      {items.map((it) => (
        <li key={`${it.type}:${it.id}`} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 px-4 py-2.5">
          <Pin size={12} className="shrink-0 self-center text-accent" aria-label="Pinned" />
          <Link to={it.url} className="font-medium text-fg hover:text-accent">
            {it.title}
          </Link>
          {it.status && <StatusBadge status={it.status} />}
          <span className="min-w-0 flex-1 truncate text-sm text-muted" title={it.line}>
            {it.line}
          </span>
          <PinButton cur={cur} type={it.type} id={it.id} />
        </li>
      ))}
    </ul>
  );
}

/** When a section has pins, its automatic picks fold away behind this toggle. */
function AutoPicks({ pinned, children }: { pinned: boolean; children: ReactNode }) {
  const [show, setShow] = useState(false);
  if (!pinned) return <>{children}</>;
  return (
    <>
      <button type="button" className="w-full px-4 py-2 text-left text-xs text-muted hover:text-fg" onClick={() => setShow((v) => !v)} aria-expanded={show}>
        {show ? "Hide the automatic picks" : "Show the automatic picks too"}
      </button>
      {show && children}
    </>
  );
}

function Toggle({ on, onChange, children }: { on: boolean; onChange: (v: boolean) => void; children: ReactNode }) {
  return (
    <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-muted">
      <input type="checkbox" className="accent-accent" checked={on} onChange={(e) => onChange(e.target.checked)} />
      {children}
    </label>
  );
}

function Empty({ children }: { children: ReactNode }) {
  return <p className="px-4 py-4 text-sm text-muted">{children}</p>;
}

function Loading() {
  return (
    <div className="p-4">
      <Spinner size={14} label="Loading" />
    </div>
  );
}

function SeeAll({ to, label }: { to: string; label: string }) {
  return (
    <Link to={to} className="text-xs text-accent hover:underline">
      {label}
    </Link>
  );
}

// ---------------------------------------------------------------- data now

function coverage(ds: Dataset): string {
  const t = ds.card?.temporal_coverage;
  const parts: string[] = [];
  const res = [ds.card?.resolution?.spatial, ds.card?.resolution?.temporal].filter(Boolean).join(", ");
  if (res) parts.push(res);
  if (t?.start || t?.end) parts.push(`${t.start ?? "…"} to ${t.end ?? "…"}`);
  else if (t?.description) parts.push(t.description);
  if (ds.card?.spatial_coverage?.description) parts.push(ds.card.spatial_coverage.description);
  return parts.join(" · ");
}

function DataNow({ cur }: { cur: Curation }) {
  const slug = cur.slug;
  const sec = cur.status?.data;
  const pins = sec?.pinned ? sec.items : [];
  const [old, setOld] = useState(false);
  const { data, isLoading } = useDatasets(slug, { status: old ? "active,legacy,deprecated" : "active", limit: 200 });
  const items = data?.items ?? [];
  return (
    <Section icon={<Database size={15} />} title="Data now" text={sec?.text} slug={slug} actions={<Toggle on={old} onChange={setOld}>Show old</Toggle>}>
      <PinnedList cur={cur} items={pins} />
      <AutoPicks pinned={pins.length > 0}>
        {isLoading ? (
          <Loading />
        ) : items.length === 0 ? (
          <Empty>No datasets {old ? "yet" : "in use"}. Add them under Data.</Empty>
        ) : (
          <ul className="divide-y divide-line">
            {items.map((ds) => {
              const where = coverage(ds);
              return (
                <li key={ds.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 px-4 py-2.5">
                  <Link to={`/p/${slug}/datasets/${ds.id}`} className="font-medium text-fg hover:text-accent">
                    {ds.name}
                  </Link>
                  <Badge tone="neutral">{ds.role}</Badge>
                  {ds.status !== "active" && <StatusBadge status={ds.status} />}
                  <span className="min-w-0 flex-1 truncate text-sm text-muted" title={ds.card?.summary || ds.description}>
                    {[ds.card?.summary || firstLine(ds.description), where].filter(Boolean).join(" · ")}
                  </span>
                  <span className="text-xs text-muted">{ds.pointer_count === 1 ? "1 place" : `${ds.pointer_count} places`}</span>
                  {ds.open_issue_count > 0 && (
                    <Link to={`/p/${slug}/datasets/${ds.id}?tab=issues`} className="inline-flex items-center gap-1 rounded-full bg-warn-soft px-2 py-0.5 text-xs text-warn">
                      <AlertTriangle size={12} aria-hidden />
                      {ds.open_issue_count === 1 ? "1 open issue" : `${ds.open_issue_count} open issues`}
                    </Link>
                  )}
                  <PinButton cur={cur} type="dataset" id={ds.id} />
                </li>
              );
            })}
          </ul>
        )}
      </AutoPicks>
    </Section>
  );
}

function firstLine(md: string): string {
  return (md ?? "").split("\n").map((l) => l.replace(/^#+\s*/, "").trim()).find(Boolean) ?? "";
}

// ---------------------------------------------------------------- models

const LOWER_IS_BETTER = /loss|err|rmse|mae|mse|bias|mape|crps|nll|perplex|time|latency|dist/i;

function numericMetrics(run: Run): Record<string, number> {
  const out: Record<string, number> = {};
  for (const [k, v] of Object.entries(run.metrics ?? {})) if (typeof v === "number" && Number.isFinite(v)) out[k] = v;
  return out;
}

function fmt(v: number | undefined): string {
  if (v === undefined) return "–";
  const a = Math.abs(v);
  return a !== 0 && (a < 0.001 || a >= 1e6) ? v.toExponential(2) : String(Math.round(v * 1000) / 1000);
}

function Models({ cur }: { cur: Curation }) {
  const slug = cur.slug;
  const sec = cur.status?.models;
  const pins = sec?.pinned ?? [];
  const [all, setAll] = useState(false);
  const { data, isLoading } = useRuns(slug, { status: all ? undefined : "done,running,planned", limit: 200 });
  const groups = useMemo(() => {
    const by = new Map<string, Run[]>();
    for (const r of data?.items ?? []) {
      const g = r.group || "";
      by.set(g, [...(by.get(g) ?? []), r]);
    }
    return [...by.entries()].sort(([a], [b]) => (a === "" ? 1 : b === "" ? -1 : a.localeCompare(b)));
  }, [data]);
  return (
    <Section icon={<Play size={15} />} title="Models" text={sec?.text} slug={slug} actions={<Toggle on={all} onChange={setAll}>Show failed</Toggle>}>
      <PinnedList cur={cur} items={pins} />
      {isLoading ? (
        <Loading />
      ) : groups.length === 0 ? (
        <Empty>No runs yet. Register runs under Runs, or import them (Hydra, W&B).</Empty>
      ) : (
        <div className="divide-y divide-line">
          {groups.map(([group, runs]) => (
            <RunGroup key={group || "-"} cur={cur} group={group} runs={runs} />
          ))}
        </div>
      )}
    </Section>
  );
}

function RunGroup({ cur, group, runs }: { cur: Curation; group: string; runs: Run[] }) {
  const slug = cur.slug;
  const keys = useMemo(() => {
    const count = new Map<string, number>();
    for (const r of runs) for (const k of Object.keys(numericMetrics(r))) count.set(k, (count.get(k) ?? 0) + 1);
    return [...count.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([k]) => k);
  }, [runs]);
  const preferred = keys.find((k) => /^(val|valid|test|eval)/i.test(k)) ?? keys[0] ?? "";
  const [metric, setMetric] = useState(preferred);
  const m = keys.includes(metric) ? metric : preferred;
  const lower = LOWER_IS_BETTER.test(m);
  const scored = runs.filter((r) => numericMetrics(r)[m] !== undefined);
  const best = scored.length ? scored.reduce((a, b) => ((numericMetrics(b)[m] < numericMetrics(a)[m]) === lower ? b : a)) : undefined;
  const byAge = [...runs].sort((a, b) => (a.started_at ?? a.created_at).localeCompare(b.started_at ?? b.created_at));
  const baseline = runs.find((r) => /baseline/i.test(r.name)) ?? byAge.find((r) => numericMetrics(r)[m] !== undefined);
  const shown = [best, baseline].filter((r, i, arr): r is Run => !!r && arr.indexOf(r) === i);
  const cols = [m, ...keys.filter((k) => k !== m)].filter(Boolean).slice(0, 4);
  return (
    <div className="px-4 py-3">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h4 className="text-sm font-semibold text-fg">{group ? `Group: ${group}` : "Runs without a group"}</h4>
        <span className="text-xs text-muted">{runs.length === 1 ? "1 run" : `${runs.length} runs`}</span>
        {keys.length > 1 && (
          <Select
            aria-label={`Best by (group ${group || "none"})`}
            value={m}
            onChange={(e) => setMetric(e.target.value)}
            options={keys.map((k) => ({ value: k, label: `Best by ${k} (${LOWER_IS_BETTER.test(k) ? "lower" : "higher"} is better)` }))}
            wrapperClassName="ml-auto"
            className="h-7 text-xs"
          />
        )}
      </div>
      {!m ? (
        <p className="text-sm text-muted">These runs have no metrics yet.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-muted">
                <th className="py-1 pr-3 font-medium">Run</th>
                <th className="py-1 pr-3 font-medium">Status</th>
                {cols.map((k) => (
                  <th key={k} className={clsx("py-1 pr-3 text-right font-medium", k === m && "text-fg")}>
                    {k}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => {
                const vals = numericMetrics(r);
                return (
                  <tr key={r.id} className="border-t border-line">
                    <td className="py-1.5 pr-3">
                      <Link to={`/p/${slug}/runs/${r.id}`} className="font-medium text-fg hover:text-accent">
                        {r.name}
                      </Link>{" "}
                      {r === best && <Badge tone="ok">best</Badge>} {r === baseline && <Badge tone="neutral">baseline</Badge>} <PinButton cur={cur} type="run" id={r.id} />
                    </td>
                    <td className="py-1.5 pr-3">
                      <StatusBadge status={r.status} />
                    </td>
                    {cols.map((k) => (
                      <td key={k} className={clsx("py-1.5 pr-3 text-right tabular-nums", k === m ? "font-medium text-fg" : "text-muted")}>
                        {fmt(vals[k])}
                      </td>
                    ))}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- results

function MainResults({ cur }: { cur: Curation }) {
  const slug = cur.slug;
  const sec = cur.status?.results;
  const pins = sec?.pinned ? sec.items : [];
  const [drafts, setDrafts] = useState(false);
  const { data, isLoading } = useResults(slug, { status: drafts ? "draft,checked,published" : "checked,published", limit: 12 });
  const items = data?.items ?? [];
  return (
    <Section
      icon={<Sparkles size={15} />}
      title="Main results"
      text={sec?.text}
      slug={slug}
      actions={
        <>
          <Toggle on={drafts} onChange={setDrafts}>Show drafts</Toggle>
          <SeeAll to={`/p/${slug}/results`} label="All" />
        </>
      }
    >
      <PinnedList cur={cur} items={pins} />
      <AutoPicks pinned={pins.length > 0}>
        {isLoading ? (
          <Loading />
        ) : items.length === 0 ? (
          <Empty>{drafts ? "No results yet." : "No checked results yet. Results with the status checked or published show here."}</Empty>
        ) : (
          <ul className="grid gap-px bg-line sm:grid-cols-2">
            {items.map((r) => (
              <ResultTile key={r.id} cur={cur} r={r} />
            ))}
          </ul>
        )}
      </AutoPicks>
    </Section>
  );
}

function ResultTile({ cur, r }: { cur: Curation; r: Result }) {
  const slug = cur.slug;
  const img = r.figures.find((f) => f.content_type.startsWith("image/"));
  return (
    <li className="flex gap-3 bg-surface p-4">
      {img && <img src={img.url} alt={img.caption || r.title} className="h-16 w-20 shrink-0 rounded border border-line object-cover" loading="lazy" />}
      <div className="min-w-0 flex-1">
        <div className="flex items-start gap-1">
          <Link to={`/p/${slug}/results/${r.id}`} className="line-clamp-2 min-w-0 flex-1 text-sm font-medium text-fg hover:text-accent">
            {r.title}
          </Link>
          <PinButton cur={cur} type="finding" id={r.id} />
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-1.5">
          <StatusBadge status={r.status} />
          {r.evidence.slice(0, 3).map((e) => (
            <Link key={e.link_id} to={e.url} className="max-w-40 truncate rounded bg-subtle px-1.5 text-xs text-muted hover:text-fg" title={e.title}>
              {e.title}
            </Link>
          ))}
          {r.evidence.length > 3 && <span className="text-xs text-muted">+{r.evidence.length - 3}</span>}
        </div>
      </div>
    </li>
  );
}

// ---------------------------------------------------------------- decisions, questions, tasks, papers

function DecisionsInForce({ cur }: { cur: Curation }) {
  const slug = cur.slug;
  const sec = cur.status?.decisions;
  const pins = sec?.pinned ? sec.items : [];
  const { data, isLoading } = useDecisions(slug, { status: "accepted", sort: "-number", limit: 50 });
  const items = (data?.items ?? []).filter((d) => !d.superseded_by_id).slice(0, 8);
  return (
    <Section icon={<Scale size={15} />} title="Decisions in force" text={sec?.text} slug={slug} actions={<SeeAll to={`/p/${slug}/decisions`} label="All" />}>
      <PinnedList cur={cur} items={pins} />
      <AutoPicks pinned={pins.length > 0}>
        {isLoading ? (
          <Loading />
        ) : items.length === 0 ? (
          <Empty>No accepted decisions.</Empty>
        ) : (
          <ul className="divide-y divide-line">
            {items.map((d) => (
              <li key={d.id} className="flex items-baseline gap-2 px-4 py-2">
                <span className="shrink-0 text-xs text-muted tabular-nums">#{d.number}</span>
                <Link to={`/p/${slug}/decisions/${d.number}`} className="min-w-0 flex-1 truncate text-sm text-fg hover:text-accent">
                  {d.title}
                </Link>
                {d.decided_on && <span className="shrink-0 text-xs text-muted">{formatDate(d.decided_on)}</span>}
                <PinButton cur={cur} type="decision" id={d.id} />
              </li>
            ))}
          </ul>
        )}
      </AutoPicks>
    </Section>
  );
}

function OpenQuestions({ slug, text }: { slug: string; text?: string }) {
  const threads = useThreads(slug, { status: "open", limit: 5 });
  const issues = useIssues(slug, { status: "active", limit: 5 });
  const t = threads.data?.items ?? [];
  const i = issues.data?.items ?? [];
  return (
    <Section icon={<HelpCircle size={15} />} title="Open questions" text={text} slug={slug}>
      {threads.isLoading || issues.isLoading ? (
        <Loading />
      ) : t.length + i.length === 0 ? (
        <Empty>No open discussions or issues.</Empty>
      ) : (
        <ul className="divide-y divide-line">
          {t.map((th) => (
            <li key={th.id} className="flex items-baseline gap-2 px-4 py-2">
              <Badge tone="info">discussion</Badge>
              <Link to={`/p/${slug}/discussions/${th.number}`} className="min-w-0 flex-1 truncate text-sm text-fg hover:text-accent">
                {th.title}
              </Link>
            </li>
          ))}
          {i.map((is) => (
            <li key={is.id} className="flex items-baseline gap-2 px-4 py-2">
              <Badge tone={is.severity === "critical" || is.severity === "high" ? "danger" : "warn"}>issue #{is.number}</Badge>
              <Link to={`/p/${slug}/issues/${is.number}`} className="min-w-0 flex-1 truncate text-sm text-fg hover:text-accent">
                {is.title}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}

const PRIORITY_RANK = { high: 0, normal: 1, low: 2 } as const;
const STATUS_RANK: Record<string, number> = { doing: 0, review: 1, todo: 2 };

function NextSteps({ slug, text }: { slug: string; text?: string }) {
  const { data, isLoading } = useTasks(slug, { status: "doing,review,todo", limit: 100 });
  const items = [...(data?.items ?? [])]
    .sort((a: Task, b: Task) => (STATUS_RANK[a.status] ?? 9) - (STATUS_RANK[b.status] ?? 9) || PRIORITY_RANK[a.priority] - PRIORITY_RANK[b.priority] || a.position - b.position)
    .slice(0, 8);
  return (
    <Section icon={<ListTodo size={15} />} title="Next steps" text={text} slug={slug} actions={<SeeAll to={`/p/${slug}/tasks`} label="Board" />}>
      {isLoading ? (
        <Loading />
      ) : items.length === 0 ? (
        <Empty>No open tasks.</Empty>
      ) : (
        <ul className="divide-y divide-line">
          {items.map((t) => (
            <li key={t.id} className="flex items-baseline gap-2 px-4 py-2">
              <StatusBadge status={t.status} />
              <Link to={`/p/${slug}/tasks/${t.number}`} className="min-w-0 flex-1 truncate text-sm text-fg hover:text-accent">
                {t.title}
              </Link>
              {t.priority === "high" && <Badge tone="warn">high</Badge>}
              {t.due_date && <span className="shrink-0 text-xs text-muted">due {formatDate(t.due_date)}</span>}
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}

function PaperStatus({ slug, text }: { slug: string; text?: string }) {
  const { data, isLoading } = useSubmissions(slug);
  const items = (data?.items ?? []).filter((s) => !CLOSED_SUBMISSION_STATUSES.includes(s.status));
  return (
    <Section icon={<Send size={15} />} title="Paper status" text={text} slug={slug} actions={<SeeAll to={`/p/${slug}/submissions`} label="All" />}>
      {isLoading ? (
        <Loading />
      ) : items.length === 0 ? (
        <Empty>No paper in progress.</Empty>
      ) : (
        <ul className="divide-y divide-line">
          {items.map((s) => (
            <li key={s.id} className="px-4 py-2">
              <div className="flex items-baseline gap-2">
                <FileText size={13} className="shrink-0 text-muted" aria-hidden />
                <Link to={`/p/${slug}/submissions/${s.id}`} className="min-w-0 flex-1 truncate text-sm font-medium text-fg hover:text-accent">
                  {s.title}
                </Link>
                <Badge tone="info">{SUBMISSION_STATUS_LABELS[s.status] ?? s.status}</Badge>
              </div>
              <p className="mt-0.5 pl-5 text-xs text-muted">
                {[s.venue, s.deadline && `deadline ${formatDate(s.deadline)}${s.days_left !== null && s.days_left >= 0 ? ` (${s.days_left} days left)` : ""}`, s.progress.total > 0 && `${s.progress.addressed} of ${s.progress.total} review points answered`]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}
