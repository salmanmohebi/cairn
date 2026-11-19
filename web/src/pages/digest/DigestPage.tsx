/** "This week" (module O2): a digest of what happened in the project in a date range, made from
 * the project log. Share the link, copy it as Markdown, or save it as a doc. */
import clsx from "clsx";
import {
  Bot,
  CalendarClock,
  ChevronLeft,
  ChevronRight,
  CircleAlert,
  CircleCheck,
  ClipboardCopy,
  FilePlus2,
  Footprints,
  Lightbulb,
  Mail,
  Scale,
  Send,
  Sparkles,
  User,
} from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { errorMessage } from "@/api/client";
import { useCanWrite, useProject, useProjectSlug } from "@/api/core";
import {
  fetchDigestMarkdown,
  useDigest,
  useDigestSubscription,
  useSaveDigest,
  useSetDigestSubscription,
  type Deadline,
  type Digest,
  type DigestItem,
  type PersonActivity,
  type StageSteps,
} from "@/api/extras";
import { Button, Card, EmptyState, ErrorBox, Input, PageHeader, Spinner, StageBadge, StatusBadge, TimeAgo, formatDate } from "@/components";

// ---------------------------------------------------------------- dates (YYYY-MM-DD, local day)

function todayIso(): string {
  const d = new Date();
  return new Date(d.getTime() - d.getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
}
function addDays(iso: string, n: number): string {
  return new Date(Date.parse(`${iso}T00:00:00Z`) + n * 86_400_000).toISOString().slice(0, 10);
}
function daysBetween(a: string, b: string): number {
  return Math.round((Date.parse(`${b}T00:00:00Z`) - Date.parse(`${a}T00:00:00Z`)) / 86_400_000);
}
function weekday(iso: string): number {
  return (new Date(`${iso}T00:00:00Z`).getUTCDay() + 6) % 7; // Monday = 0
}
function nice(iso: string, withYear = false): string {
  return formatDate(`${iso}T00:00:00`, withYear ? "d MMM yyyy" : "d MMM");
}

type Preset = { id: string; label: string; range: () => { since: string; until: string } };
const PRESETS: Preset[] = [
  { id: "7", label: "Last 7 days", range: () => ({ since: addDays(todayIso(), -6), until: todayIso() }) },
  {
    id: "lastweek",
    label: "Last week",
    range: () => {
      const monday = addDays(todayIso(), -weekday(todayIso()) - 7);
      return { since: monday, until: addDays(monday, 6) };
    },
  },
  { id: "30", label: "Last 30 days", range: () => ({ since: addDays(todayIso(), -29), until: todayIso() }) },
];

// ---------------------------------------------------------------- page

export default function DigestPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const { data: project } = useProject(slug);
  const [params, setParams] = useSearchParams();
  const until = params.get("until") || todayIso();
  const since = params.get("since") || addDays(until, -6);
  const range = { since, until };
  const { data, isLoading, error, isFetching } = useDigest(slug, range);
  const save = useSaveDigest(slug);
  const navigate = useNavigate();
  const [note, setNote] = useState("");

  const setRange = (r: { since: string; until: string }) => {
    const next = new URLSearchParams(params);
    next.set("since", r.since);
    next.set("until", r.until);
    setParams(next, { replace: true });
  };
  const span = daysBetween(since, until) + 1;
  const shift = (dir: -1 | 1) => setRange({ since: addDays(since, dir * span), until: addDays(until, dir * span) });
  const isDefault = !params.get("since") && !params.get("until");
  const activePreset = isDefault ? "7" : PRESETS.find((p) => {
    const r = p.range();
    return r.since === since && r.until === until;
  })?.id;

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(await fetchDigestMarkdown(slug, range));
      setNote("Copied as Markdown.");
    } catch (e) {
      setNote(errorMessage(e));
    }
    setTimeout(() => setNote(""), 3000);
  };

  // the range itself, always with its dates: "Last 7 days" spans two calendar weeks, "Last week" is Monday to Sunday
  const preset = PRESETS.find((p) => {
    const r = p.range();
    return r.since === since && r.until === until;
  });
  const title = preset ? `${preset.label} · ${nice(since)} – ${nice(until, true)}` : `${nice(since)} – ${nice(until, true)}`;

  return (
    <div>
      <PageHeader
        title="This week"
        description="What happened in the project: new results, decisions, issues, ideas and steps, and who did what. Made from the project log."
        actions={
          data &&
          !data.empty && (
            <>
              <Button icon={<ClipboardCopy size={15} />} onClick={copy}>
                Copy as Markdown
              </Button>
              {canWrite && (
                <Button
                  variant="primary"
                  icon={<FilePlus2 size={15} />}
                  loading={save.isPending}
                  onClick={() => save.mutate(range, { onSuccess: (doc) => navigate(doc.url) })}
                >
                  Save as doc
                </Button>
              )}
            </>
          )
        }
      />
      {note && (
        <p role="status" className="mb-3 text-sm text-ok">
          {note}
        </p>
      )}
      <ErrorBox error={save.error} className="mb-3" />

      <div className="mb-5 flex flex-col gap-3 rounded-lg border border-line bg-surface p-3 shadow-xs lg:flex-row lg:items-center">
        <div className="flex items-center gap-1">
          <button type="button" aria-label="Earlier" onClick={() => shift(-1)} className="inline-flex h-8 w-8 items-center justify-center rounded-md text-muted hover:bg-subtle hover:text-fg">
            <ChevronLeft size={16} />
          </button>
          <span className="min-w-36 text-center text-sm font-medium text-fg">{title}</span>
          <button
            type="button"
            aria-label="Later"
            onClick={() => shift(1)}
            disabled={until >= todayIso()}
            className="inline-flex h-8 w-8 items-center justify-center rounded-md text-muted hover:bg-subtle hover:text-fg disabled:opacity-40"
          >
            <ChevronRight size={16} />
          </button>
          {isFetching && !isLoading && <Spinner size={14} className="ml-1" />}
        </div>
        <div className="flex flex-wrap gap-1.5" role="group" aria-label="Period">
          {PRESETS.map((p) => (
            <button
              key={p.id}
              type="button"
              aria-pressed={activePreset === p.id}
              onClick={() => setRange(p.range())}
              className={clsx(
                "rounded-full border px-3 py-1 text-xs font-medium transition-colors",
                activePreset === p.id ? "border-transparent bg-accent text-accent-fg" : "border-line text-muted hover:text-fg",
              )}
            >
              {p.label}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-2 lg:ml-auto">
          <Input type="date" aria-label="From" value={since} max={until} onChange={(e) => e.target.value && setRange({ since: e.target.value, until })} className="h-8 w-36 text-xs" />
          <span className="text-xs text-muted">to</span>
          <Input type="date" aria-label="To" value={until} min={since} onChange={(e) => e.target.value && setRange({ since, until: e.target.value })} className="h-8 w-36 text-xs" />
        </div>
      </div>

      {error ? (
        <ErrorBox error={error} />
      ) : isLoading || !data ? (
        <div className="flex justify-center py-16">
          <Spinner label="Reading the project log" />
        </div>
      ) : (
        <DigestBody slug={slug} d={data} memberRole={project?.my_role ?? null} />
      )}
    </div>
  );
}

function DigestBody({ slug, d, memberRole }: { slug: string; d: Digest; memberRole: string | null }) {
  const c = d.counts;
  if (d.empty) {
    return (
      <div className="space-y-5">
        <EmptyState icon={<Sparkles />} title="Nothing happened in this period">
          No results, steps, ideas or changes were logged between {nice(d.since)} and {nice(d.until, true)}. Try a longer period.
        </EmptyState>
        {d.deadlines.length > 0 && <DeadlinesCard deadlines={d.deadlines} />}
        {memberRole && <EmailCard slug={slug} />}
      </div>
    );
  }
  const stats: { label: string; value: number; icon: ReactNode; tone: string }[] = [
    { label: c.results === 1 ? "new result" : "new results", value: c.results, icon: <Sparkles size={16} />, tone: "text-accent" },
    { label: c.decisions === 1 ? "decision" : "decisions", value: c.decisions, icon: <Scale size={16} />, tone: "text-violet" },
    { label: "issues opened", value: c.issues_opened, icon: <CircleAlert size={16} />, tone: "text-warn" },
    { label: "issues closed", value: c.issues_fixed, icon: <CircleCheck size={16} />, tone: "text-ok" },
    { label: c.ideas === 1 ? "new idea" : "new ideas", value: c.ideas, icon: <Lightbulb size={16} />, tone: "text-info" },
    { label: c.steps === 1 ? "step" : "steps", value: c.steps, icon: <Footprints size={16} />, tone: "text-muted" },
  ];
  return (
    <div className="space-y-6">
      <section className="rounded-lg border border-line bg-surface p-4 shadow-xs">
        <p className="text-base text-fg">{d.summary}</p>
        <dl className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
          {stats.map((s) => (
            <div key={s.label} className="rounded-md bg-subtle/60 px-3 py-2">
              <dt className={clsx("flex items-center gap-1.5 text-xs", s.tone)}>
                {s.icon}
                <span className="text-muted">{s.label}</span>
              </dt>
              <dd className={clsx("mt-0.5 text-2xl font-semibold tabular-nums", s.value ? "text-fg" : "text-muted")}>{s.value}</dd>
            </div>
          ))}
        </dl>
      </section>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="min-w-0 space-y-5">
          <ItemsCard title="New results" icon={<Sparkles size={15} />} items={d.results} empty="No new results." />
          <ItemsCard title="Decisions" icon={<Scale size={15} />} items={d.decisions} empty="No decisions." showStatus />
          <div className="grid gap-5 md:grid-cols-2">
            <ItemsCard title="Issues opened" icon={<CircleAlert size={15} />} items={d.issues_opened} empty="No new issues." showStatus />
            <ItemsCard title="Issues fixed or closed" icon={<CircleCheck size={15} />} items={d.issues_fixed} empty="No issues closed." showStatus />
          </div>
          <ItemsCard title="New ideas" icon={<Lightbulb size={15} />} items={d.ideas} empty="No new ideas." />
          {d.submissions.length > 0 && <ItemsCard title="Submissions" icon={<Send size={15} />} items={d.submissions} empty="" showStatus />}
        </div>
        <aside className="min-w-0 space-y-5">
          <PeopleCard people={d.people} />
          <StepsCard stages={d.steps_by_stage} total={c.steps} />
          <DeadlinesCard deadlines={d.deadlines} />
          {memberRole && <EmailCard slug={slug} />}
        </aside>
      </div>
    </div>
  );
}

function ItemsCard({ title, icon, items, empty, showStatus }: { title: string; icon: ReactNode; items: DigestItem[]; empty: string; showStatus?: boolean }) {
  return (
    <Card
      flush
      title={
        <span className="inline-flex items-center gap-1.5">
          <span className="text-muted">{icon}</span>
          {title}
          {items.length > 0 && <span className="rounded-full bg-subtle px-1.5 text-xs font-normal text-muted">{items.length}</span>}
        </span>
      }
    >
      {items.length === 0 ? (
        <p className="px-4 py-3 text-sm text-muted">{empty}</p>
      ) : (
        <ul className="divide-y divide-line">
          {items.map((it) => (
            <li key={`${it.type}:${it.id}`} className="px-4 py-2.5 text-sm">
              <div className="flex items-start gap-2">
                <Link to={it.url} className="min-w-0 flex-1 font-medium break-words text-fg hover:text-accent hover:underline">
                  {it.title}
                </Link>
                {showStatus && it.status && <StatusBadge status={it.status} className="shrink-0" />}
              </div>
              <p className="mt-0.5 inline-flex items-center gap-1 text-xs text-muted">
                {it.actor.agent ? <Bot size={12} aria-hidden /> : null}
                {it.by}
                {it.ts && (
                  <>
                    {" · "}
                    <TimeAgo date={it.ts} />
                  </>
                )}
              </p>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function PeopleCard({ people }: { people: PersonActivity[] }) {
  const max = Math.max(1, ...people.map((p) => p.total));
  return (
    <Card title="Who did what">
      {people.length === 0 ? (
        <p className="text-sm text-muted">Nobody yet.</p>
      ) : (
        <ul className="space-y-3">
          {people.map((p) => (
            <li key={p.name}>
              <div className="flex items-center gap-2 text-sm">
                {p.is_agent ? <Bot size={14} className="shrink-0 text-violet" aria-label="agent" /> : <User size={14} className="shrink-0 text-muted" aria-label="person" />}
                <span className="min-w-0 flex-1 truncate font-medium text-fg">{p.name}</span>
                <span className="text-xs text-muted tabular-nums">{p.total}</span>
              </div>
              <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-subtle">
                <span className={clsx("block h-full rounded-full", p.is_agent ? "bg-violet/70" : "bg-accent/70")} style={{ width: `${(100 * p.total) / max}%` }} />
              </div>
              <p className="mt-1 text-xs text-muted">{p.summary}</p>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function StepsCard({ stages, total }: { stages: StageSteps[]; total: number }) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <Card title={`Steps by stage${total ? ` (${total})` : ""}`}>
      {stages.length === 0 ? (
        <p className="text-sm text-muted">No steps logged.</p>
      ) : (
        <ul className="space-y-2">
          {stages.map((s) => (
            <li key={s.stage}>
              <button type="button" className="flex w-full items-center gap-2 text-left text-sm" aria-expanded={open === s.stage} onClick={() => setOpen(open === s.stage ? null : s.stage)}>
                <StageBadge stage={s.stage} />
                <span className="flex-1 text-fg">
                  {s.count} {s.count === 1 ? "step" : "steps"}
                </span>
                {s.failed > 0 && <span className="text-xs text-danger">{s.failed} failed</span>}
                <ChevronRight size={14} className={clsx("text-muted transition-transform", open === s.stage && "rotate-90")} aria-hidden />
              </button>
              {open === s.stage && (
                <ul className="mt-1 ml-2 space-y-1 border-l border-line pl-3">
                  {s.steps.map((it) => (
                    <li key={it.id} className="text-xs">
                      <Link to={it.url} className="text-fg hover:text-accent hover:underline">
                        {it.title}
                      </Link>
                      <span className="text-muted"> · {it.by}</span>
                    </li>
                  ))}
                  {s.count > s.steps.length && <li className="text-xs text-muted">and {s.count - s.steps.length} more</li>}
                </ul>
              )}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function DeadlinesCard({ deadlines }: { deadlines: Deadline[] }) {
  return (
    <Card
      title={
        <span className="inline-flex items-center gap-1.5">
          <CalendarClock size={15} className="text-muted" /> Upcoming deadlines
        </span>
      }
    >
      {deadlines.length === 0 ? (
        <p className="text-sm text-muted">Nothing due in the next two weeks.</p>
      ) : (
        <ul className="space-y-2">
          {deadlines.map((dl) => {
            const late = dl.days_left < 0;
            const when = dl.days_left === 0 ? "today" : dl.days_left === 1 ? "tomorrow" : late ? `${-dl.days_left} days late` : `in ${dl.days_left} days`;
            return (
              <li key={`${dl.type}:${dl.id}`} className="text-sm">
                <Link to={dl.url} className="font-medium text-fg hover:text-accent hover:underline">
                  {dl.type === "submission" && <Send size={12} className="mr-1 inline text-muted" aria-label="submission" />}
                  {dl.title}
                </Link>
                <p className={clsx("text-xs", late ? "text-danger" : dl.days_left <= 3 ? "font-medium text-warn" : "text-muted")}>
                  {nice(dl.date)} · {when}
                  {dl.who && ` · ${dl.who}`}
                </p>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

function EmailCard({ slug }: { slug: string }) {
  const { data, isLoading } = useDigestSubscription(slug);
  const set = useSetDigestSubscription(slug);
  if (isLoading || !data) return null;
  return (
    <Card
      title={
        <span className="inline-flex items-center gap-1.5">
          <Mail size={15} className="text-muted" /> Weekly e-mail
        </span>
      }
    >
      {data.email_enabled ? (
        <label className="flex items-start gap-2 text-sm text-fg">
          <input type="checkbox" className="mt-0.5 accent-[var(--color-accent)]" checked={data.subscribed} disabled={set.isPending} onChange={(e) => set.mutate(e.target.checked)} />
          <span>
            E-mail me this digest every Monday.
            <span className="block text-xs text-muted">Only when something happened.</span>
          </span>
        </label>
      ) : (
        <p className="text-sm text-muted">E-mail is not set up on this server. An admin can turn it on with the CAIRN_SMTP_* settings.</p>
      )}
      <ErrorBox error={set.error} className="mt-2" />
    </Card>
  );
}
