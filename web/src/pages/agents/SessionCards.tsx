/**
 * Agent work sessions on the project's Agents page (D6): one card per sitting of an agent,
 * "claude-code (for Sara), Tue 14:02–15:30: 3 steps, 1 run, 1 result, 2 file edits", the
 * wrap-up note, the items it made or changed, the combined diff, and "Mark reviewed" (with Undo).
 * `?session=<id>` opens and scrolls to that card (the link from "part of session ...").
 */
import clsx from "clsx";
import { Check, ChevronDown, ChevronRight, FileDiff } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { errorMessage } from "@/api/client";
import { useCanWrite } from "@/api/core";
import { Button, ErrorBox, Markdown, Spinner, formatDate, typeLabel } from "@/components";
import { Dot } from "@/components/Badge";
import { useUndoToast } from "@/components/UndoToast";
import { LiteEmpty, LiteSection, Segmented } from "@/layout/LiteParts";
import { AgentIcon } from "./shared";
import { sessionWhen, useAgentSession, useAgentSessions, useReviewSession, useSessionCheck, useSessionDiff, type AgentSession } from "./sessions";

export function SessionsSection({ slug }: { slug: string }) {
  const [filter, setFilter] = useState<"todo" | "all">("todo");
  const [params] = useSearchParams();
  const focus = params.get("session");
  const list = useAgentSessions(slug, { unreviewed: filter === "todo" && !focus, limit: 30 });
  const items = list.data?.items ?? [];
  const opened = focus && !items.some((s) => s.id === focus) ? focus : null;
  return (
    <LiteSection
      title="Work sessions"
      count={list.data?.total}
      action={
        <Segmented
          label="Which sessions"
          value={filter}
          onChange={setFilter}
          options={[
            { value: "todo", label: "To review" },
            { value: "all", label: "All" },
          ]}
        />
      }
    >
      <p className="mb-3 text-sm text-muted">What each agent did in one sitting. Open one to see the items and the file changes, then mark it reviewed.</p>
      {list.isLoading && <Spinner label="Loading sessions…" />}
      <ErrorBox error={list.error} />
      {opened && <FocusedSession slug={slug} id={opened} />}
      {list.data && items.length === 0 && !opened && (
        <LiteEmpty>{filter === "todo" ? "Nothing to review. Every agent session is reviewed." : "No agent sessions yet. They appear when an agent writes here."}</LiteEmpty>
      )}
      {items.length > 0 && (
        <ul className="divide-y divide-line border-y border-line">
          {items.map((s) => (
            <SessionCard key={s.id} slug={slug} session={s} initiallyOpen={s.id === focus} />
          ))}
        </ul>
      )}
    </LiteSection>
  );
}

/** A session opened by link that is not in the current list (e.g. already reviewed). */
function FocusedSession({ slug, id }: { slug: string; id: string }) {
  const one = useAgentSession(slug, id);
  if (one.isLoading) return <Spinner label="Loading the session…" />;
  if (!one.data) return <ErrorBox error={one.error} />;
  return (
    <ul className="mb-4 border-y border-line">
      <SessionCard slug={slug} session={one.data} initiallyOpen />
    </ul>
  );
}

export function SessionCard({ slug, session: s, initiallyOpen = false }: { slug: string; session: AgentSession; initiallyOpen?: boolean }) {
  const [open, setOpen] = useState(initiallyOpen);
  const ref = useRef<HTMLLIElement>(null);
  const canWrite = useCanWrite(slug);
  const review = useReviewSession(slug);
  const undoToast = useUndoToast();
  useEffect(() => {
    if (initiallyOpen) ref.current?.scrollIntoView({ block: "center" });
  }, [initiallyOpen]);
  const markReviewed = async () => {
    try {
      await review.mutateAsync({ id: s.id, on: true });
      undoToast({ message: `Session of ${s.who} marked reviewed`, undo: () => review.mutateAsync({ id: s.id, on: false }) });
    } catch (e) {
      undoToast({ message: `Could not mark it reviewed: ${errorMessage(e)}` });
    }
  };
  const action = s.reviewed_at ? (
    <span className="inline-flex items-center gap-1.5 text-meta text-muted" title={formatDate(s.reviewed_at, "PPpp")}>
      <Check size={14} aria-hidden className="text-ok" />
      Reviewed by {s.reviewed_by?.name ?? "someone"}
    </span>
  ) : canWrite ? (
    <Button size="sm" onClick={markReviewed} disabled={review.isPending}>
      Mark reviewed
    </Button>
  ) : null;
  const detailsId = `session-${s.id}`;
  return (
    <li ref={ref} data-row id={`s-${s.id}`} className="py-4 sm:px-2">
      <div className="flex items-start gap-3">
        <AgentIcon size={28} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <button
              type="button"
              onClick={() => setOpen((o) => !o)}
              aria-expanded={open}
              aria-controls={detailsId}
              className="inline-flex min-w-0 items-center gap-1 text-left font-medium text-fg hover:text-accent"
            >
              {open ? <ChevronDown size={15} aria-hidden className="shrink-0 text-muted" /> : <ChevronRight size={15} aria-hidden className="shrink-0 text-muted" />}
              <span className="break-words">{s.who}</span>
            </button>
            <span className="text-sm text-muted">{sessionWhen(s)}</span>
            {s.active && (
              <span className="inline-flex items-center gap-1.5 text-meta text-muted">
                <Dot tone="info" /> Working now
              </span>
            )}
          </div>
          <p className="mt-0.5 text-sm text-fg">{s.counts_text}</p>
          {s.note ? (
            <div className="mt-2 border-l-2 border-line pl-3 text-sm text-muted">
              {s.note_auto && <p className="text-meta font-medium text-warn">Automatic note</p>}
              <Markdown projectSlug={slug} compact>
                {s.note}
              </Markdown>
              <WrapUpLists fields={s.wrap_up} />
            </div>
          ) : (
            !s.active && <p className="mt-1 text-meta text-muted">No wrap-up note.</p>
          )}
          {action && <div className="mt-2 sm:hidden">{action}</div>}
        </div>
        {action && <div className="hidden shrink-0 pt-0.5 sm:block">{action}</div>}
      </div>
      {open && (
        <div id={detailsId} className="mt-3 sm:ml-10">
          <SessionDetails slug={slug} id={s.id} />
        </div>
      )}
    </li>
  );
}

/** The structured wrap-up: what the next session should do, what is open, what to check. */
function WrapUpLists({ fields }: { fields: AgentSession["wrap_up"] }) {
  if (!fields) return null;
  const rows: [string, string[] | undefined][] = [
    ["Next", fields.next],
    ["Open", fields.open],
    ["Check", fields.check],
  ];
  const shown = rows.filter(([, v]) => v && v.length);
  if (!shown.length && !fields.for_agent) return null;
  return (
    <dl className="mt-1.5 space-y-0.5 text-meta">
      {shown.map(([label, items]) => (
        <div key={label} className="flex gap-2">
          <dt className="w-12 shrink-0 font-medium">{label}</dt>
          <dd className="min-w-0 break-words text-fg">{items!.join(" · ")}</dd>
        </div>
      ))}
      {fields.for_agent && (
        <div className="flex gap-2">
          <dt className="w-12 shrink-0 font-medium">For</dt>
          <dd className="text-fg">{fields.for_agent}</dd>
        </div>
      )}
    </dl>
  );
}

/** "Left open": what the session leaves open (running steps, stale runs, results without evidence ...). */
function LeftOpen({ slug, id }: { slug: string; id: string }) {
  const check = useSessionCheck(slug, id, true);
  const items = (check.data?.items ?? []).filter((x) => x.kind !== "no_wrap_up");
  if (!items.length) return null;
  return (
    <div>
      <p className="text-meta font-medium text-muted">Left open</p>
      <ul className="mt-1 space-y-1">
        {items.map((x) => (
          <li key={`${x.kind}:${x.ref}`} className="flex min-w-0 items-baseline gap-2 text-sm">
            <Dot tone={x.blocking ? "warn" : "neutral"} />
            <span className="min-w-0 break-words text-fg">{x.why}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function SessionDetails({ slug, id }: { slug: string; id: string }) {
  const one = useAgentSession(slug, id);
  const [showDiff, setShowDiff] = useState(false);
  if (one.isLoading) return <Spinner label="Loading…" />;
  if (!one.data) return <ErrorBox error={one.error} />;
  const items = one.data.items;
  const fileEdits = one.data.counts.file_edits;
  return (
    <div className="space-y-3">
      <LeftOpen slug={slug} id={id} />
      {items.length === 0 ? (
        <p className="text-sm text-muted">No items.</p>
      ) : (
        <ul className="space-y-1.5">
          {items.map((it) => (
            <li key={`${it.type}:${it.id}`} className="flex min-w-0 items-baseline gap-2 text-sm">
              <span className="w-16 shrink-0 text-meta font-medium text-muted">{typeLabel(it.type)}</span>
              <Link to={it.url} className="min-w-0 truncate text-fg underline decoration-line underline-offset-2 hover:text-accent" title={it.title}>
                {it.title}
              </Link>
              <span className="shrink-0 text-meta text-muted">{it.did.join(", ")}</span>
            </li>
          ))}
        </ul>
      )}
      {fileEdits > 0 && (
        <div>
          <button type="button" onClick={() => setShowDiff((v) => !v)} aria-expanded={showDiff} className="inline-flex items-center gap-1.5 text-sm text-muted hover:text-fg">
            <FileDiff size={14} aria-hidden />
            {showDiff ? "Hide the file changes" : "Show the file changes"}
          </button>
          {showDiff && <SessionDiffView slug={slug} id={id} />}
        </div>
      )}
    </div>
  );
}

function SessionDiffView({ slug, id }: { slug: string; id: string }) {
  const diff = useSessionDiff(slug, id, true);
  if (diff.isLoading) return <Spinner className="mt-2" label="Loading the changes…" />;
  if (!diff.data) return <ErrorBox error={diff.error} />;
  const d = diff.data;
  if (!d.available) return <p className="mt-2 text-sm text-muted">The file history is not available on this server (git is off).</p>;
  if (!d.files.length) return <p className="mt-2 text-sm text-muted">No file changes found in the history.</p>;
  return (
    <div className="mt-2 space-y-2">
      <ul className="text-sm">
        {d.files.map((f) => (
          <li key={f.path} className="flex items-baseline gap-2">
            <code className="min-w-0 truncate font-mono text-meta text-fg">{f.path}</code>
            <span className="shrink-0 text-meta text-ok">+{f.added}</span>
            <span className="shrink-0 text-meta text-danger">−{f.removed}</span>
          </li>
        ))}
      </ul>
      <pre tabIndex={0} role="region" aria-label="Combined file changes" className="max-h-96 overflow-auto rounded-control border border-line bg-subtle p-2 font-mono text-meta leading-5">
        {d.patch.split("\n").map((line, i) => (
          <div
            key={i}
            className={clsx(
              "whitespace-pre",
              line.startsWith("+") && !line.startsWith("+++") && "bg-ok-soft text-fg",
              line.startsWith("-") && !line.startsWith("---") && "bg-danger-soft text-fg",
              line.startsWith("@@") && "text-info",
              (line.startsWith("diff ") || line.startsWith("+++") || line.startsWith("---")) && "font-semibold text-muted",
            )}
          >
            {line || " "}
          </div>
        ))}
      </pre>
      {d.truncated && <p className="text-meta text-muted">The changes are long; only the first part is shown. See History in All files for the rest.</p>}
    </div>
  );
}
