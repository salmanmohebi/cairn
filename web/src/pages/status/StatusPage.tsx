/**
 * Status (SPEC-V2 P.1, top sidebar row "Status"): one page with the current situation of the
 * project, without the history noise: a summary, the data in use now, the best run per group
 * against its baseline, the main results, the decisions in force, open questions, next steps and
 * papers. One source of truth: GET /status (the same data the deck and the agents get).
 *
 * Curation lives in the project folder as status.md (easy to edit by hand). Editors can, from
 * this page: write the summary and the text of each section, pin items (pinned items show first;
 * the automatic picks fold away), hide items from the automatic picks, pick the metric and its
 * direction, choose a baseline per group, save a dated copy as a doc, and make a presentation.
 */
import clsx from "clsx";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Camera,
  Database,
  Download,
  EyeOff,
  FileText,
  HelpCircle,
  ListTodo,
  MoreHorizontal,
  Pencil,
  Pin,
  PinOff,
  Play,
  Presentation,
  Scale,
  Send,
  Sparkles,
} from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router";
import { apiUrl } from "@/api/client";
import { useProjectSlug } from "@/api/core";
import { useRuns } from "@/api/log";
import {
  useHide,
  usePin,
  useStatusConfig,
  useStatusSnapshot,
  useStatusText,
  useStatusView,
  type ModelGroup,
  type ProjectStatus,
  type StatusItem,
  type StatusParams,
  type StatusSection,
  type StatusSectionKey,
} from "@/api/status";
import { Badge, Button, Card, ErrorBox, Markdown, Menu, Modal, PageHeader, PageSpinner, Select, StatusBadge, Textarea, formatDate, type MenuItem } from "@/components";
import { NewDeckModal } from "../presentations/PresentationsPage";

type Ctx = { slug: string; st: ProjectStatus; canEdit: boolean };

export default function StatusPage() {
  const slug = useProjectSlug();
  const navigate = useNavigate();
  const [params, setParams] = useState<StatusParams>({});
  const { data: st, isLoading, error } = useStatusView(slug, params);
  const [deck, setDeck] = useState(false);
  const snapshot = useStatusSnapshot(slug);
  const set = (p: Partial<StatusParams>) => setParams((x) => ({ ...x, ...p }));
  if (isLoading && !st) return <PageSpinner />;
  if (!st) return <ErrorBox error={error} />;
  const ctx: Ctx = { slug, st, canEdit: st.can_edit };
  const menu: MenuItem[] = [
    { label: "Download as Markdown", icon: <Download size={14} />, onClick: () => window.open(apiUrl(`/projects/${slug}/status/markdown`), "_blank", "noopener") },
    { label: "Open status.md", icon: <FileText size={14} />, to: `/p/${slug}/files/${st.file}` },
  ];
  if (st.can_edit) {
    menu.unshift({
      label: "Save a dated copy (as a doc)",
      icon: <Camera size={14} />,
      onClick: () => snapshot.mutate(undefined, { onSuccess: (r) => r.url && navigate(r.url) }),
    });
  }
  return (
    <div>
      <PageHeader
        title="Status"
        description="Where the project stands now: the data we use, the best runs, the main results and what is still open. Old and failed things are hidden; the full history is in the Log."
        actions={
          <>
            {st.can_edit && (
              <Button variant="primary" icon={<Presentation size={15} />} onClick={() => setDeck(true)}>
                Make presentation
              </Button>
            )}
            <Menu label="More actions" trigger={<MoreHorizontal size={16} />} items={menu} />
          </>
        }
      />
      <ErrorBox error={snapshot.error} />
      {st.problem && (
        <div className="mb-4 flex items-start gap-2 rounded-lg border border-warn/40 bg-warn-soft/40 px-4 py-3 text-sm text-fg">
          <AlertTriangle size={15} className="mt-0.5 shrink-0 text-warn" aria-hidden />
          <span>
            status.md has a problem, so this page shows the automatic picks only: {st.problem}{" "}
            <Link to={`/p/${slug}/files/${st.file}`} className="text-accent underline">
              Fix the file
            </Link>
          </span>
        </div>
      )}
      <Summary ctx={ctx} />
      <div className="space-y-6">
        <DataNow ctx={ctx} old={!!params.old} onOld={(v) => set({ old: v })} full={!!params.full} onFull={() => set({ full: true })} />
        <Models ctx={ctx} failed={!!params.failed} onFailed={(v) => set({ failed: v })} metric={params.metric} onMetric={(m) => set({ metric: m })} />
        <Results ctx={ctx} drafts={!!params.drafts} onDrafts={(v) => set({ drafts: v })} onFull={() => set({ full: true })} />
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <ListSection ctx={ctx} k="decisions" icon={<Scale size={15} />} title="Decisions in force" empty="No accepted decisions." all={`/p/${slug}/decisions`} onFull={() => set({ full: true })} render={(it) => <DecisionRow it={it} />} />
          <ListSection ctx={ctx} k="questions" icon={<HelpCircle size={15} />} title="Open questions" empty="No open discussions or issues." onFull={() => set({ full: true })} render={(it) => <QuestionRow it={it} />} />
          <ListSection ctx={ctx} k="next_steps" icon={<ListTodo size={15} />} title="Next steps" empty="No open tasks or planned ideas." all={`/p/${slug}/tasks`} onFull={() => set({ full: true })} render={(it) => <NextRow it={it} />} />
          <ListSection ctx={ctx} k="papers" icon={<Send size={15} />} title="Paper status" empty="No paper in progress." all={`/p/${slug}/submissions`} onFull={() => set({ full: true })} render={(it) => <PaperRow it={it} />} />
        </div>
      </div>
      <NewDeckModal slug={slug} open={deck} onClose={() => setDeck(false)} />
    </div>
  );
}

// ---------------------------------------------------------------- summary

function Summary({ ctx }: { ctx: Ctx }) {
  const { st, slug, canEdit } = ctx;
  const [editing, setEditing] = useState(false);
  const save = useStatusText(slug);
  const [text, setText] = useState("");
  const summary = st.summary?.trim() ?? "";
  const age = st.summary_updated ? Math.max(0, Math.round((Date.now() - new Date(st.summary_updated).getTime()) / 86_400_000)) : null;
  return (
    <section className="mb-6 rounded-lg border border-line bg-surface px-4 py-3" aria-label="Summary">
      {editing ? (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate({ section: "summary", text }, { onSuccess: () => setEditing(false) });
          }}
          className="space-y-2"
        >
          <Textarea label="Summary" hint="Two or three sentences: where the project stands now. Saved in status.md under ## Summary." rows={3} value={text} onChange={(e) => setText(e.target.value)} autoFocus maxLength={20000} />
          <ErrorBox error={save.error} />
          <div className="flex gap-2">
            <Button type="submit" size="sm" variant="primary" loading={save.isPending}>
              Save
            </Button>
            <Button type="button" size="sm" variant="ghost" onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <div className="flex items-start gap-3">
          <div className="min-w-0 flex-1">
            {summary ? (
              <Markdown projectSlug={slug} compact>
                {summary}
              </Markdown>
            ) : st.goal ? (
              <p className="text-sm text-fg">
                {st.goal} <span className="text-muted">(from the project description)</span>
              </p>
            ) : (
              <p className="text-sm text-muted">No summary yet. Write two or three sentences on where the project stands.</p>
            )}
            {summary && age !== null && (
              <p className={clsx("mt-1 inline-flex items-center gap-1 text-xs", st.stale ? "text-warn" : "text-muted")}>
                {st.stale && <AlertTriangle size={12} aria-hidden />}
                Written {age === 0 ? "today" : age === 1 ? "yesterday" : `${age} days ago`}
                {st.changes_since ? `, ${st.changes_since} ${st.changes_since === 1 ? "change" : "changes"} in the project since` : ""}
                {st.stale ? ". Time to update it?" : ""}
              </p>
            )}
          </div>
          {canEdit && (
            <Button
              size="sm"
              variant="ghost"
              icon={<Pencil size={13} />}
              onClick={() => {
                setText(summary);
                setEditing(true);
              }}
            >
              {summary ? "Edit" : "Write"}
            </Button>
          )}
        </div>
      )}
    </section>
  );
}

// ---------------------------------------------------------------- shared parts

function SectionCard({ ctx, k, icon, title, actions, children }: { ctx: Ctx; k: StatusSectionKey; icon: ReactNode; title: string; actions?: ReactNode; children: ReactNode }) {
  const sec = (ctx.st[k] as StatusSection | undefined) ?? undefined;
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
      <SectionText ctx={ctx} k={k} text={sec?.text ?? ""} />
      {children}
    </Card>
  );
}

/** The text under `## <Section>` in status.md, editable in place by editors. */
function SectionText({ ctx, k, text }: { ctx: Ctx; k: StatusSectionKey; text: string }) {
  const save = useStatusText(ctx.slug);
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState("");
  if (editing) {
    return (
      <form
        className="space-y-2 border-b border-line px-4 py-3"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate({ section: k, text: value }, { onSuccess: () => setEditing(false) });
        }}
      >
        <Textarea aria-label="Section text" rows={3} value={value} onChange={(e) => setValue(e.target.value)} autoFocus maxLength={20000} placeholder="A short note for this section (saved in status.md)" />
        <ErrorBox error={save.error} />
        <div className="flex gap-2">
          <Button type="submit" size="sm" variant="primary" loading={save.isPending}>
            Save
          </Button>
          <Button type="button" size="sm" variant="ghost" onClick={() => setEditing(false)}>
            Cancel
          </Button>
        </div>
      </form>
    );
  }
  if (!text.trim() && !ctx.canEdit) return null;
  if (!text.trim()) {
    return (
      <div className="flex justify-end px-4 pt-1">
        <button
          type="button"
          className="text-xs text-muted hover:text-fg"
          onClick={() => {
            setValue("");
            setEditing(true);
          }}
        >
          + Add a note
        </button>
      </div>
    );
  }
  return (
    <div className="group flex items-start gap-2 border-b border-line px-4 py-3">
      <div className="min-w-0 flex-1">
        <Markdown projectSlug={ctx.slug} compact>
          {text}
        </Markdown>
      </div>
      {ctx.canEdit && (
        <button
          type="button"
          className="rounded p-1 text-muted opacity-60 group-hover:opacity-100 hover:bg-subtle hover:text-fg"
          aria-label="Edit the note"
          onClick={() => {
            setValue(text);
            setEditing(true);
          }}
        >
          <Pencil size={13} />
        </button>
      )}
    </div>
  );
}

/** Pin / unpin and hide, for editors. */
function ItemActions({ ctx, it }: { ctx: Ctx; it: StatusItem }) {
  const pin = usePin(ctx.slug);
  const hide = useHide(ctx.slug);
  if (!ctx.canEdit) return null;
  const ref = `${it.type}:${it.id}`;
  return (
    <span className="inline-flex shrink-0 items-center">
      <button
        type="button"
        className="rounded p-1 text-muted hover:bg-subtle hover:text-fg disabled:opacity-50"
        onClick={() => pin.mutate({ ref, pinned: !it.pinned })}
        disabled={pin.isPending}
        title={it.pinned ? "Unpin from Status" : "Pin to Status: show it first"}
        aria-label={it.pinned ? `Unpin ${it.title}` : `Pin ${it.title}`}
        aria-pressed={it.pinned}
      >
        {it.pinned ? <PinOff size={13} /> : <Pin size={13} />}
      </button>
      {!it.pinned && (
        <button
          type="button"
          className="rounded p-1 text-muted hover:bg-subtle hover:text-fg disabled:opacity-50"
          onClick={() => hide.mutate({ ref, hidden: true })}
          disabled={hide.isPending}
          title="Hide from Status (never pick it automatically)"
          aria-label={`Hide ${it.title} from Status`}
        >
          <EyeOff size={13} />
        </button>
      )}
    </span>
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

function SeeAll({ to, label }: { to: string; label: string }) {
  return (
    <Link to={to} className="text-xs text-accent hover:underline">
      {label}
    </Link>
  );
}

/** "N more" under a section: more automatic picks, folded by pins, and hidden items. */
function SectionFooter({ ctx, k, sec, onFull }: { ctx: Ctx; k: StatusSectionKey; sec: StatusSection; onFull: () => void }) {
  const config = useStatusConfig(ctx.slug);
  const more = sec.more ?? 0;
  const hiddenN = sec.hidden_refs?.length ?? 0;
  if (!more && !hiddenN && !sec.auto_fill) return null;
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-line px-4 py-2 text-xs text-muted">
      {more > 0 && !sec.pinned && (
        <button type="button" className="text-accent hover:underline" onClick={onFull}>
          Show {more} more
        </button>
      )}
      {more > 0 && sec.pinned && (
        <span>
          {more} more picked automatically{" "}
          {ctx.canEdit && k !== "models" && (
            <button type="button" className="text-accent hover:underline" onClick={() => config.mutate({ section: k, auto_fill: true })} disabled={config.isPending}>
              Show them after the pins
            </button>
          )}
        </span>
      )}
      {sec.auto_fill && ctx.canEdit && (
        <button type="button" className="hover:text-fg" onClick={() => config.mutate({ section: k, auto_fill: false })} disabled={config.isPending}>
          Show only the pins
        </button>
      )}
      {hiddenN > 0 && (
        <Link to={`/p/${ctx.slug}/files/${ctx.st.file}`} className="hover:text-fg" title="Hidden items are listed under hide: in status.md">
          {hiddenN} hidden by hand
        </Link>
      )}
    </div>
  );
}

function Empty({ children }: { children: ReactNode }) {
  return <p className="px-4 py-4 text-sm text-muted">{children}</p>;
}

function PinMark({ it }: { it: StatusItem }) {
  return it.pinned ? <Pin size={12} className="shrink-0 self-center text-accent" aria-label="Pinned" /> : null;
}

// ---------------------------------------------------------------- data now

function DataNow({ ctx, old, onOld, full, onFull }: { ctx: Ctx; old: boolean; onOld: (v: boolean) => void; full: boolean; onFull: () => void }) {
  const sec = ctx.st.data;
  return (
    <SectionCard
      ctx={ctx}
      k="data"
      icon={<Database size={15} />}
      title="Data now"
      actions={
        <>
          <Toggle on={old} onChange={onOld}>
            Show old{sec.hidden && !old ? ` (${sec.hidden})` : ""}
          </Toggle>
          <SeeAll to={`/p/${ctx.slug}/datasets`} label="All data" />
        </>
      }
    >
      {sec.items.length === 0 ? (
        <Empty>No datasets {old ? "yet" : "in use"}. Add them under Data.</Empty>
      ) : (
        <ul className="divide-y divide-line">
          {sec.items.map((it) => {
            const e = it.extra as { role?: string; open_issues?: number; issues?: { title: string; url: string }[] };
            return (
              <li key={it.id} className={clsx("flex flex-wrap items-baseline gap-x-3 gap-y-1 px-4 py-2.5", it.pinned && "bg-accent-soft/30")}>
                <PinMark it={it} />
                <Link to={it.url} className="font-medium text-fg hover:text-accent">
                  {it.title}
                </Link>
                {e.role && <Badge tone="neutral">{e.role}</Badge>}
                {it.status && it.status !== "active" && <StatusBadge status={it.status} />}
                <span className="min-w-0 flex-1 truncate text-sm text-muted" title={plainLine(it.line)}>
                  {plainLine(it.line)}
                </span>
                {(e.open_issues ?? 0) > 0 && (
                  <Link to={e.issues?.[0]?.url ?? it.url} className="inline-flex items-center gap-1 rounded-full bg-warn-soft px-2 py-0.5 text-xs text-warn" title={(e.issues ?? []).map((x) => x.title).join("\n")}>
                    <AlertTriangle size={12} aria-hidden />
                    {e.open_issues === 1 ? "1 open issue" : `${e.open_issues} open issues`}
                  </Link>
                )}
                <ItemActions ctx={ctx} it={it} />
              </li>
            );
          })}
        </ul>
      )}
      {!full && <SectionFooter ctx={ctx} k="data" sec={sec} onFull={onFull} />}
    </SectionCard>
  );
}

// ---------------------------------------------------------------- models

function fmt(v: number | null | undefined): string {
  if (v === null || v === undefined) return "–";
  const a = Math.abs(v);
  return a !== 0 && (a < 0.001 || a >= 1e6) ? v.toExponential(2) : String(Math.round(v * 1000) / 1000);
}

type Goal = "min" | "max" | "zero";
const GOALS: Goal[] = ["min", "max", "zero"];
const GOAL_LABEL: Record<Goal, string> = { min: "lower is better", max: "higher is better", zero: "closest to 0 is better" };
const GOAL_ASK: Record<Goal, string> = { min: "Lower is better?", max: "Higher is better?", zero: "Closest to 0?" };

/** Warnings of a Status item (`extra.warnings`): open issues in its lineage, made before a fix,
 * needs a new check, not checked by a teammate. Shown as one chip; the full list is the tooltip. */
function Warnings({ it, className }: { it: StatusItem; className?: string }) {
  const warns = ((it.extra as { warnings?: unknown }).warnings ?? []) as unknown[];
  const list = Array.isArray(warns) ? warns.filter((w): w is string => typeof w === "string" && w.trim() !== "") : [];
  if (list.length === 0) return null;
  const text = list.length === 1 ? list[0] : `${list[0]} (+${list.length - 1} more)`;
  return (
    <span className={clsx("inline-flex max-w-full items-center gap-1 rounded-full bg-warn-soft px-2 py-0.5 text-xs text-warn", className)} title={list.join("\n")}>
      <AlertTriangle size={12} aria-hidden className="shrink-0" />
      <span className="truncate">{text}</span>
      <span className="sr-only">{list.length > 1 ? `Warnings: ${list.join(". ")}` : ""}</span>
    </span>
  );
}

function Models({ ctx, failed, onFailed, metric, onMetric }: { ctx: Ctx; failed: boolean; onFailed: (v: boolean) => void; metric?: string; onMetric: (m?: string) => void }) {
  const { st, canEdit, slug } = ctx;
  const m = st.models;
  const config = useStatusConfig(slug);
  const goal: Goal = m.goal === "max" || m.goal === "zero" ? m.goal : "min";
  const pickMetric = (v: string) => {
    if (canEdit) {
      onMetric(undefined);
      config.mutate({ metric: v });
    } else onMetric(v);
  };
  return (
    <SectionCard
      ctx={ctx}
      k="models"
      icon={<Play size={15} />}
      title="Models"
      actions={
        <>
          <Toggle on={failed} onChange={onFailed}>
            Show failed{m.hidden && !failed ? ` (${m.hidden})` : ""}
          </Toggle>
          <SeeAll to={`/p/${slug}/runs`} label="All runs" />
        </>
      }
    >
      {(m.metrics?.length ?? 0) > 0 && (
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-2 text-xs text-muted">
          <span>Best by</span>
          <Select aria-label="Metric for the best run" value={metric ?? m.metric ?? ""} onChange={(e) => pickMetric(e.target.value)} options={(m.metrics ?? []).map((k) => ({ value: k, label: k }))} wrapperClassName="w-48" className="h-7 text-xs" />
          <span className="inline-flex items-center gap-1">
            {goal === "min" ? <ArrowDown size={12} aria-hidden /> : goal === "max" ? <ArrowUp size={12} aria-hidden /> : <span aria-hidden>→0</span>}
            {GOAL_LABEL[goal]}
            {m.goal_guessed && <span title="Guessed from the name of the metric">(guessed)</span>}
          </span>
          {canEdit &&
            GOALS.filter((x) => x !== goal).map((x) => (
              <button key={x} type="button" className="text-accent hover:underline disabled:opacity-50" disabled={config.isPending} onClick={() => config.mutate({ goal: x })}>
                {GOAL_ASK[x]}
              </button>
            ))}
          {canEdit && m.metric_from_file && <span className="ml-auto">Saved in status.md</span>}
        </div>
      )}
      <ErrorBox error={config.error} />
      {m.pinned.length > 0 && (
        <ul className="divide-y divide-line border-b border-line bg-accent-soft/30">
          {m.pinned.map((it) => (
            <li key={it.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 px-4 py-2.5">
              <PinMark it={it} />
              <Link to={it.url} className="font-medium text-fg hover:text-accent">
                {it.title}
              </Link>
              {it.status && <StatusBadge status={it.status} />}
              <span className="min-w-0 flex-1 truncate text-sm text-muted">{it.line}</span>
              <Warnings it={it} />
              <ItemActions ctx={ctx} it={it} />
            </li>
          ))}
        </ul>
      )}
      {m.groups.length === 0 ? (
        <Empty>No runs yet. Register runs under Runs, or import them (Hydra, W&B).</Empty>
      ) : (
        <div className="divide-y divide-line">
          {m.groups.map((g) => (
            <GroupBlock key={g.group} ctx={ctx} g={g} />
          ))}
        </div>
      )}
      {(m.more ?? 0) > 0 && <p className="border-t border-line px-4 py-2 text-xs text-muted">{m.more} more groups with older runs. See all runs.</p>}
    </SectionCard>
  );
}

function GroupBlock({ ctx, g }: { ctx: Ctx; g: ModelGroup }) {
  const [choose, setChoose] = useState(false);
  const config = useStatusConfig(ctx.slug);
  const metric = g.metric ?? "";
  const arrow = g.goal === "max" ? "↑" : g.goal === "zero" ? "→0" : "↓";
  const val = (row: "best" | "baseline") => g.metrics.find((x) => x.name === metric)?.[row];
  const c = g.counts ?? {};
  const counts = [c.running ? `${c.running} running` : "", c.failed ? `${c.failed} failed` : ""].filter(Boolean).join(", ");
  const rows: { label: string; it: StatusItem; kind: "best" | "baseline" }[] = [];
  if (g.best) rows.push({ label: "best", it: g.best, kind: "best" });
  if (g.baseline) rows.push({ label: "baseline", it: g.baseline, kind: "baseline" });
  const others = g.metrics.filter((x) => x.name !== metric).slice(0, 3);
  return (
    <div className="px-4 py-3">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h4 className="text-sm font-semibold text-fg">{g.group === "(no group)" ? "Runs without a group" : `Group: ${g.group}`}</h4>
        <span className="text-xs text-muted">
          {g.runs === 1 ? "1 run" : `${g.runs} runs`}
          {counts && ` · ${counts}`}
          {g.last_activity && ` · last ${formatDate(g.last_activity)}`}
        </span>
        {g.delta_pct !== null && g.delta_pct !== undefined && (
          <Badge tone={g.better ? "ok" : "warn"} title={`Best vs baseline on ${metric}`}>
            {g.delta_pct > 0 ? "+" : ""}
            {g.delta_pct} % vs baseline
          </Badge>
        )}
        {ctx.canEdit && g.group !== "(no group)" && (
          <span className="ml-auto flex gap-2 text-xs">
            <button type="button" className="text-muted hover:text-fg" onClick={() => setChoose(true)}>
              Choose best / baseline
            </button>
          </span>
        )}
      </div>
      {!g.best ? (
        <p className="text-sm text-muted">These runs have no metrics yet.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-muted">
                <th className="py-1 pr-3 font-medium">Run</th>
                <th className="py-1 pr-3 font-medium">Status</th>
                <th className="py-1 pr-3 text-right font-medium text-fg">
                  {metric} {arrow}
                </th>
                {others.map((x) => (
                  <th key={x.name} className="hidden py-1 pr-3 text-right font-medium sm:table-cell">
                    {x.name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map(({ label, it, kind }) => (
                <tr key={kind} className="border-t border-line">
                  <td className="py-1.5 pr-3">
                    <Link to={it.url} className="font-medium text-fg hover:text-accent">
                      {it.title}
                    </Link>{" "}
                    <Badge tone={kind === "best" ? "ok" : "neutral"}>{label}</Badge> {kind === "best" && g.pinned && <Pin size={11} className="inline text-accent" aria-label="Picked by hand" />}
                    <Warnings it={it} className="mt-1 flex w-fit" />
                  </td>
                  <td className="py-1.5 pr-3">{it.status && <StatusBadge status={it.status} />}</td>
                  <td className="py-1.5 pr-3 text-right font-medium text-fg tabular-nums">{fmt(val(kind))}</td>
                  {others.map((x) => (
                    <td key={x.name} className="hidden py-1.5 pr-3 text-right text-muted tabular-nums sm:table-cell">
                      {fmt(x[kind])}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <ErrorBox error={config.error} />
      {choose && <ChooseRuns ctx={ctx} g={g} onClose={() => setChoose(false)} />}
    </div>
  );
}

function ChooseRuns({ ctx, g, onClose }: { ctx: Ctx; g: ModelGroup; onClose: () => void }) {
  const runs = useRuns(ctx.slug, { group: g.group, limit: 100 });
  const config = useStatusConfig(ctx.slug);
  const [best, setBest] = useState(g.pinned && g.best ? g.best.id : "");
  const [base, setBase] = useState(g.baseline_pinned && g.baseline ? g.baseline.id : "");
  const options = [{ value: "", label: "Automatic" }, ...(runs.data?.items ?? []).map((r) => ({ value: r.id, label: `${r.name} (${r.status})` }))];
  return (
    <Modal
      open
      onClose={onClose}
      title={`Best and baseline: ${g.group}`}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" loading={config.isPending} onClick={() => config.mutate({ group: g.group, best: best ? `run:${best}` : "", baseline: base ? `run:${base}` : "" }, { onSuccess: onClose })}>
            Save
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <p className="text-sm text-muted">Automatic: the best run has the best {g.metric ?? "metric"}; the baseline is a run with “baseline” in its name, else the first done run. Your choice is saved in status.md.</p>
        <Select label="Best run" value={best} onChange={(e) => setBest(e.target.value)} options={options} />
        <Select label="Baseline" value={base} onChange={(e) => setBase(e.target.value)} options={options} />
        <ErrorBox error={config.error ?? runs.error} />
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------- results

function Results({ ctx, drafts, onDrafts, onFull }: { ctx: Ctx; drafts: boolean; onDrafts: (v: boolean) => void; onFull: () => void }) {
  const sec = ctx.st.results;
  return (
    <SectionCard
      ctx={ctx}
      k="results"
      icon={<Sparkles size={15} />}
      title="Main results"
      actions={
        <>
          <Toggle on={drafts} onChange={onDrafts}>
            Show drafts{sec.hidden && !drafts ? ` (${sec.hidden})` : ""}
          </Toggle>
          <SeeAll to={`/p/${ctx.slug}/results`} label="All results" />
        </>
      }
    >
      {sec.items.length === 0 ? (
        <Empty>{drafts ? "No results yet." : "No checked results yet. Results with the status checked or published show here."}</Empty>
      ) : (
        <ul className="grid gap-px bg-line sm:grid-cols-2">
          {sec.items.map((it, i) => (
            <ResultTile key={it.id} ctx={ctx} it={it} wide={i === sec.items.length - 1 && sec.items.length % 2 === 1} />
          ))}
        </ul>
      )}
      <SectionFooter ctx={ctx} k="results" sec={sec} onFull={onFull} />
    </SectionCard>
  );
}

/** One line of text from Markdown: no **, `, $ or link syntax (for short lines in lists). */
function plainLine(s: string): string {
  return s
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/\[\[([^\]|]+\|)?([^\]]+)\]\]/g, "$2")
    .replace(/\*\*|__|`/g, "")
    .replace(/\$+([^$]*)\$+/g, "$1")
    .replace(/\\([a-zA-Z]+)/g, "$1");
}

function ResultTile({ ctx, it, wide }: { ctx: Ctx; it: StatusItem; wide?: boolean }) {
  const e = it.extra as { figure?: { url: string; caption: string }; evidence?: { type: string; id: string; title: string; url: string }[] };
  return (
    <li className={clsx("flex gap-3 bg-surface p-4", it.pinned && "bg-accent-soft/20", wide && "sm:col-span-2")}>
      {e.figure && <img src={e.figure.url} alt={e.figure.caption || it.title} className="h-16 w-20 shrink-0 rounded border border-line object-cover" loading="lazy" />}
      <div className="min-w-0 flex-1">
        <div className="flex items-start gap-1">
          <PinMark it={it} />
          <Link to={it.url} className="line-clamp-2 min-w-0 flex-1 text-sm font-medium text-fg hover:text-accent">
            {it.title}
          </Link>
          <ItemActions ctx={ctx} it={it} />
        </div>
        {it.line && <p className="mt-0.5 line-clamp-2 text-xs text-muted">{plainLine(it.line)}</p>}
        <div className="mt-1 flex flex-wrap items-center gap-1.5">
          {it.status && <StatusBadge status={it.status} />}
          <Warnings it={it} />
          {(e.evidence ?? []).slice(0, 3).map((x) => (
            <Link key={`${x.type}:${x.id}`} to={x.url} className="max-w-40 truncate rounded bg-subtle px-1.5 text-xs text-muted hover:text-fg" title={x.title}>
              {x.title}
            </Link>
          ))}
        </div>
      </div>
    </li>
  );
}

// ---------------------------------------------------------------- lists

function ListSection({ ctx, k, icon, title, empty, all, onFull, render }: { ctx: Ctx; k: "decisions" | "questions" | "next_steps" | "papers"; icon: ReactNode; title: string; empty: string; all?: string; onFull: () => void; render: (it: StatusItem) => ReactNode }) {
  const sec = ctx.st[k];
  return (
    <SectionCard ctx={ctx} k={k} icon={icon} title={title} actions={all ? <SeeAll to={all} label="All" /> : undefined}>
      {sec.items.length === 0 ? (
        <Empty>{empty}</Empty>
      ) : (
        <ul className="divide-y divide-line">
          {sec.items.map((it) => (
            <li key={`${it.type}:${it.id}`} className={clsx("flex items-baseline gap-2 px-4 py-2", it.pinned && "bg-accent-soft/30")}>
              <PinMark it={it} />
              <div className="min-w-0 flex-1">{render(it)}</div>
              <ItemActions ctx={ctx} it={it} />
            </li>
          ))}
        </ul>
      )}
      <SectionFooter ctx={ctx} k={k} sec={sec} onFull={onFull} />
    </SectionCard>
  );
}

function TitleLink({ it, className }: { it: StatusItem; className?: string }) {
  return (
    <Link to={it.url} className={clsx("min-w-0 truncate text-sm text-fg hover:text-accent", className)}>
      {it.title}
    </Link>
  );
}

function DecisionRow({ it }: { it: StatusItem }) {
  const d = (it.extra as { decided_on?: string | null }).decided_on;
  return (
    <div className="flex items-baseline gap-2">
      <TitleLink it={it} className="flex-1" />
      {d && <span className="shrink-0 text-xs text-muted">{formatDate(d)}</span>}
    </div>
  );
}

function QuestionRow({ it }: { it: StatusItem }) {
  const sev = (it.extra as { severity?: string }).severity;
  return (
    <div className="flex items-baseline gap-2">
      {it.type === "issue" ? <Badge tone={sev === "critical" || sev === "high" ? "danger" : "warn"}>issue</Badge> : <Badge tone="info">discussion</Badge>}
      <TitleLink it={it} className="flex-1" />
    </div>
  );
}

function NextRow({ it }: { it: StatusItem }) {
  const e = it.extra as { due?: string | null; priority?: string; assignee?: string | null; kind?: string };
  return (
    <div className="flex items-baseline gap-2">
      {e.kind === "idea" ? <Badge tone="violet">planned idea</Badge> : it.status && <StatusBadge status={it.status} />}
      <TitleLink it={it} className="flex-1" />
      {(e.priority === "high" || e.priority === "urgent") && <Badge tone="warn">{e.priority}</Badge>}
      {e.assignee && <span className="hidden shrink-0 text-xs text-muted sm:inline">{e.assignee}</span>}
      {e.due && <span className="shrink-0 text-xs text-muted">due {formatDate(e.due)}</span>}
    </div>
  );
}

function PaperRow({ it }: { it: StatusItem }) {
  const e = it.extra as { deadline?: string | null; days_left?: number | null };
  return (
    <div>
      <div className="flex items-baseline gap-2">
        <FileText size={13} className="shrink-0 text-muted" aria-hidden />
        <TitleLink it={it} className="flex-1 font-medium" />
      </div>
      <p className="mt-0.5 pl-5 text-xs text-muted">
        {[it.line, e.deadline && `deadline ${formatDate(e.deadline)}${e.days_left !== null && e.days_left !== undefined && e.days_left >= 0 ? ` (${e.days_left} days left)` : ""}`].filter(Boolean).join(" · ")}
      </p>
    </div>
  );
}

