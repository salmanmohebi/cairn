import clsx from "clsx";
import { CircleAlert, Clock, Pause, Pencil, Play, Plus, Radar, Trash2 } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import {
  RADAR_SOURCES,
  useCreateRadar,
  useDeleteRadar,
  useRadarQueries,
  useRadarStatus,
  useRunRadar,
  useUpdateRadar,
  type RadarQuery,
  type RadarRun,
  type RadarSource,
} from "@/api/lit";
import { Badge, Button, Card, EmptyState, ErrorBox, Input, Modal, PageHeader, Select, Spinner, TimeAgo } from "@/components";
import { LitNav, litPath } from "./shared";

const INTERVALS = [
  { value: "1", label: "Every day" },
  { value: "3", label: "Every 3 days" },
  { value: "7", label: "Every week" },
  { value: "14", label: "Every 2 weeks" },
  { value: "30", label: "Every month" },
];

const intervalLabel = (d: number) => INTERVALS.find((i) => i.value === String(d))?.label ?? `Every ${d} days`;
const sourceLabel = (s: string) => RADAR_SOURCES.find((x) => x.value === s)?.label ?? s;

type Draft = { query: string; sources: RadarSource[]; interval_days: string };
const emptyDraft: Draft = { query: "", sources: ["arxiv", "openalex"], interval_days: "7" };

/** Literature radar: saved searches that bring new papers into the suggestion queue. */
export default function RadarPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const queries = useRadarQueries(slug);
  const status = useRadarStatus(slug);
  const [editing, setEditing] = useState<RadarQuery | null>(null);
  const items = queries.data?.items ?? [];

  return (
    <div>
      <PageHeader title="Literature" description="The radar runs saved searches on arXiv and OpenAlex. New papers go to the suggestion queue; papers you already have or rejected are skipped." />
      <LitNav slug={slug} />

      {status.data && !status.data.scheduler_enabled && (
        <div className="mb-4 flex gap-2.5 rounded-md border border-warn/30 bg-warn-soft px-3 py-2.5 text-sm text-warn">
          <CircleAlert size={16} className="mt-0.5 shrink-0" aria-hidden />
          <p>
            Automatic runs are off on this server, so queries only run when you press <strong>Run now</strong>. An admin can turn them on with{" "}
            <code className="rounded bg-surface/60 px-1">CAIRN_RADAR_ENABLED=true</code>.
          </p>
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="min-w-0 space-y-3">
          {queries.isLoading ? (
            <div className="flex justify-center py-16">
              <Spinner label="Loading radar…" />
            </div>
          ) : queries.error ? (
            <ErrorBox error={queries.error} />
          ) : items.length === 0 ? (
            <EmptyState icon={<Radar />} title="No radar queries yet">
              {canWrite ? "Add a search like “snow cover downscaling” and the radar will look for new papers." : "Nobody has set up a radar query in this project yet."}
            </EmptyState>
          ) : (
            items.map((rq) => <RadarCard key={rq.id} slug={slug} rq={rq} canWrite={canWrite} onEdit={() => setEditing(rq)} />)
          )}
        </div>
        {canWrite && (
          <aside className="order-first lg:order-none">
            <NewQueryCard slug={slug} />
          </aside>
        )}
      </div>
      <EditModal slug={slug} rq={editing} onClose={() => setEditing(null)} />
    </div>
  );
}

function SourcesPicker({ value, onChange }: { value: RadarSource[]; onChange: (v: RadarSource[]) => void }) {
  return (
    <fieldset className="flex flex-col gap-1.5">
      <legend className="mb-1.5 text-sm font-medium text-fg">Sources</legend>
      <div className="flex flex-wrap gap-3">
        {RADAR_SOURCES.map((s) => (
          <label key={s.value} className="inline-flex items-center gap-2 text-sm text-fg">
            <input
              type="checkbox"
              className="h-4 w-4 accent-[var(--color-accent)]"
              checked={value.includes(s.value)}
              onChange={(e) => onChange(e.target.checked ? [...value, s.value] : value.filter((x) => x !== s.value))}
            />
            {s.label}
          </label>
        ))}
      </div>
      {value.length === 0 && <p className="text-xs text-danger">Pick at least one source.</p>}
    </fieldset>
  );
}

function NewQueryCard({ slug }: { slug: string }) {
  const create = useCreateRadar(slug);
  const [draft, setDraft] = useState<Draft>(emptyDraft);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (draft.query.trim().length < 2 || draft.sources.length === 0) return;
    create.mutate({ query: draft.query.trim(), sources: draft.sources, interval_days: Number(draft.interval_days) }, { onSuccess: () => setDraft(emptyDraft) });
  };
  return (
    <Card title="New radar query">
      <form onSubmit={submit} className="space-y-3">
        <Input
          label="Search for"
          value={draft.query}
          onChange={(e) => setDraft({ ...draft, query: e.target.value })}
          placeholder='snow cover "diffusion model"'
          hint='All words must match. Use "quotes" for a phrase.'
        />
        <SourcesPicker value={draft.sources} onChange={(sources) => setDraft({ ...draft, sources })} />
        <Select label="How often" value={draft.interval_days} onChange={(e) => setDraft({ ...draft, interval_days: e.target.value })} options={INTERVALS} />
        <ErrorBox error={create.error} />
        <Button type="submit" variant="primary" icon={<Plus size={15} />} loading={create.isPending} disabled={draft.query.trim().length < 2 || draft.sources.length === 0} className="w-full">
          Add query
        </Button>
      </form>
    </Card>
  );
}

function RadarCard({ slug, rq, canWrite, onEdit }: { slug: string; rq: RadarQuery; canWrite: boolean; onEdit: () => void }) {
  const run = useRunRadar(slug);
  const update = useUpdateRadar(slug);
  const del = useDeleteRadar(slug);
  const [lastRun, setLastRun] = useState<RadarRun | null>(null);
  const last = rq.last_result ?? {};
  const errors = lastRun?.errors ?? last.errors ?? [];

  return (
    <div className={clsx("rounded-lg border border-line bg-surface p-4 shadow-xs", !rq.active && "opacity-75")}>
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <Radar size={16} className="text-accent" aria-hidden />
            <h3 className="font-medium break-words text-fg">{rq.query}</h3>
            {!rq.active && <Badge>Paused</Badge>}
          </div>
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs text-muted">
            {rq.sources.map((s) => (
              <Badge key={s} tone="info">
                {sourceLabel(s)}
              </Badge>
            ))}
            <span className="inline-flex items-center gap-1">
              <Clock size={12} aria-hidden /> {intervalLabel(rq.interval_days)}
            </span>
          </div>
        </div>
        {canWrite && (
          <div className="flex shrink-0 flex-wrap gap-2">
            <Button size="sm" variant="primary" icon={<Play size={13} />} loading={run.isPending} onClick={() => run.mutate(rq.id, { onSuccess: setLastRun })}>
              Run now
            </Button>
            <Button size="sm" icon={rq.active ? <Pause size={13} /> : <Play size={13} />} loading={update.isPending} onClick={() => update.mutate({ id: rq.id, active: !rq.active })}>
              {rq.active ? "Pause" : "Resume"}
            </Button>
            <Button size="sm" variant="ghost" icon={<Pencil size={13} />} onClick={onEdit} aria-label="Edit query" />
            <Button
              size="sm"
              variant="ghost"
              icon={<Trash2 size={13} />}
              aria-label="Delete query"
              loading={del.isPending}
              onClick={() => window.confirm(`Delete the radar query “${rq.query}”? Its suggestions stay in the queue.`) && del.mutate(rq.id)}
            />
          </div>
        )}
      </div>

      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1 border-t border-line pt-3 text-sm sm:grid-cols-4">
        <div>
          <dt className="text-xs text-muted">Last run</dt>
          <dd>{rq.last_run_at ? <TimeAgo date={rq.last_run_at} /> : <span className="text-muted">Never</span>}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted">Next run</dt>
          <dd>{rq.next_run_at ? <TimeAgo date={rq.next_run_at} /> : <span className="text-muted">—</span>}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted">Waiting</dt>
          <dd>
            {rq.pending_count > 0 ? (
              <Link className="font-medium text-accent hover:underline" to={litPath(slug, `/suggestions?radar_query_id=${rq.id}`)}>
                {rq.pending_count} to review
              </Link>
            ) : (
              <span className="text-muted">0</span>
            )}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-muted">Found in total</dt>
          <dd>{rq.found_count}</dd>
        </div>
      </dl>

      {lastRun && (
        <p className="mt-3 rounded-md bg-subtle px-3 py-2 text-sm text-fg">
          {lastRun.added > 0 ? (
            <>
              Found <strong>{lastRun.added}</strong> new {lastRun.added === 1 ? "paper" : "papers"}.{" "}
              <Link className="text-accent hover:underline" to={litPath(slug, `/suggestions?radar_query_id=${rq.id}`)}>
                Review them
              </Link>
            </>
          ) : (
            "No new papers this time."
          )}
          {lastRun.duplicates > 0 && <span className="text-muted"> Skipped {lastRun.duplicates} we already know.</span>}
          {lastRun.not_relevant > 0 && <span className="text-muted"> Left out {lastRun.not_relevant} with none of the words in the title or abstract.</span>}
        </p>
      )}
      {errors.length > 0 && (
        <div className="mt-3 rounded-md border border-warn/30 bg-warn-soft px-3 py-2 text-sm text-warn">
          <p className="font-medium">Some sources did not answer:</p>
          <ul className="mt-1 list-disc pl-5">
            {errors.map((e, i) => (
              <li key={i}>{e}</li>
            ))}
          </ul>
        </div>
      )}
      <ErrorBox error={run.error || update.error || del.error} className="mt-3" />
    </div>
  );
}

function EditModal({ slug, rq, onClose }: { slug: string; rq: RadarQuery | null; onClose: () => void }) {
  const update = useUpdateRadar(slug);
  const [draft, setDraft] = useState<Draft>(emptyDraft);
  useEffect(() => {
    if (rq) {
      setDraft({ query: rq.query, sources: rq.sources, interval_days: String(rq.interval_days) });
      update.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rq?.id]);
  const valid = draft.query.trim().length >= 2 && draft.sources.length > 0;
  const submit = () =>
    rq && valid && update.mutate({ id: rq.id, query: draft.query.trim(), sources: draft.sources, interval_days: Number(draft.interval_days) }, { onSuccess: onClose });
  const intervalOptions = INTERVALS.some((i) => i.value === draft.interval_days) ? INTERVALS : [...INTERVALS, { value: draft.interval_days, label: `Every ${draft.interval_days} days` }];
  return (
    <Modal
      open={!!rq}
      onClose={onClose}
      title="Edit radar query"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={update.isPending} disabled={!valid} onClick={submit}>
            Save
          </Button>
        </>
      }
    >
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <Input label="Search for" value={draft.query} onChange={(e) => setDraft({ ...draft, query: e.target.value })} />
        <SourcesPicker value={draft.sources} onChange={(sources) => setDraft({ ...draft, sources })} />
        <Select label="How often" value={draft.interval_days} onChange={(e) => setDraft({ ...draft, interval_days: e.target.value })} options={intervalOptions} />
        <ErrorBox error={update.error} />
        <button type="submit" className="hidden" aria-hidden tabIndex={-1} />
      </form>
    </Modal>
  );
}
