import { Bot, Check, Inbox, Plus, Radar, RotateCcw, Search, User, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useCanWrite, useProjectSlug } from "@/api/core";
import {
  PAPER_STATUS_LABELS,
  PAPER_STATUSES,
  parseTags,
  shortAuthors,
  useAcceptSuggestion,
  useRadarQueries,
  useRejectSuggestion,
  useReopenSuggestion,
  useSuggestions,
  type PaperStatus,
  type Suggestion,
  type SuggestionListParams,
} from "@/api/lit";
import { ActorBadge, Badge, Button, ButtonLink, EmptyState, ErrorBox, Input, Modal, PageHeader, Select, Spinner, Textarea, TimeAgo } from "@/components";
import { AddPaperModal, Clamp, LitNav, litPath, OutsideLink, ScoreBadge, useDebounced } from "./shared";

const PAGE = 30;

const STATUS_TABS: { value: NonNullable<SuggestionListParams["status"]>; label: string }[] = [
  { value: "pending", label: "Waiting" },
  { value: "accepted", label: "Accepted" },
  { value: "rejected", label: "Rejected" },
  { value: "all", label: "All" },
];

/** Suggestion queue: papers suggested by people, agents and the radar. Accept adds to the library. */
export default function SuggestionsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [params, setParams] = useSearchParams();
  const [limit, setLimit] = useState(PAGE);
  const [suggestOpen, setSuggestOpen] = useState(false);
  const [accepting, setAccepting] = useState<Suggestion | null>(null);
  const [rejecting, setRejecting] = useState<Suggestion | null>(null);

  const status = (params.get("status") ?? "pending") as NonNullable<SuggestionListParams["status"]>;
  const source = (params.get("source") ?? "") as SuggestionListParams["source"] | "";
  const radarQuery = params.get("radar_query_id") ?? "";
  const sort = (params.get("sort") ?? "score") as "score" | "new";
  const q = params.get("q") ?? "";
  const [text, setText] = useState(q);
  const debounced = useDebounced(text);

  const update = (key: string, value: string, dflt = "") => {
    const next = new URLSearchParams(params);
    if (value && value !== dflt) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
    setLimit(PAGE);
  };
  useEffect(() => {
    if (debounced !== q) update("q", debounced);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debounced]);

  const list = useSuggestions(slug, { status, source: source || undefined, radar_query_id: radarQuery || undefined, sort, q: q || undefined, limit });
  const queries = useRadarQueries(slug);
  const reopen = useReopenSuggestion(slug);
  const items = list.data?.items ?? [];
  const total = list.data?.total ?? 0;
  const filtered = !!(source || radarQuery || q);
  const radarName = queries.data?.items.find((r) => r.id === radarQuery)?.query;

  return (
    <div>
      <PageHeader
        title="Literature"
        description="Papers suggested by people, agents and the radar. Accept the good ones to add them to the library."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={15} />} onClick={() => setSuggestOpen(true)}>
              Suggest a paper
            </Button>
          )
        }
      />
      <LitNav slug={slug} />

      <div className="mb-3 flex flex-col gap-2 lg:flex-row lg:items-center">
        <div className="inline-flex shrink-0 overflow-hidden rounded-md border border-line bg-surface p-0.5" role="tablist" aria-label="Suggestion status">
          {STATUS_TABS.map((t) => (
            <button
              key={t.value}
              type="button"
              role="tab"
              aria-selected={status === t.value}
              onClick={() => update("status", t.value, "pending")}
              className={
                status === t.value ? "rounded bg-accent-soft px-3 py-1 text-sm font-medium text-accent" : "rounded px-3 py-1 text-sm text-muted hover:text-fg"
              }
            >
              {t.label}
            </button>
          ))}
        </div>
        <div className="relative min-w-0 flex-1">
          <Search size={15} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-muted" aria-hidden />
          <Input aria-label="Search suggestions" className="pl-9" placeholder="Search…" value={text} onChange={(e) => setText(e.target.value)} />
        </div>
        <div className="flex gap-2">
          <Select
            aria-label="Source"
            className="lg:w-36"
            value={source}
            onChange={(e) => update("source", e.target.value)}
            placeholder="Any source"
            options={[
              { value: "radar", label: "Radar" },
              { value: "user", label: "People" },
              { value: "agent", label: "Agents" },
            ]}
          />
          <Select
            aria-label="Sort"
            className="lg:w-36"
            value={sort}
            onChange={(e) => update("sort", e.target.value, "score")}
            options={[
              { value: "score", label: "Best match" },
              { value: "new", label: "Newest" },
            ]}
          />
        </div>
      </div>

      {radarQuery && (
        <div className="mb-3 flex flex-wrap items-center gap-2 text-sm text-muted">
          <Radar size={14} /> Only from radar query <span className="font-medium text-fg">“{radarName ?? "…"}”</span>
          <button type="button" className="inline-flex items-center gap-1 text-accent hover:underline" onClick={() => update("radar_query_id", "")}>
            <X size={13} /> show all
          </button>
        </div>
      )}

      {list.isLoading ? (
        <div className="flex justify-center py-16">
          <Spinner label="Loading suggestions…" />
        </div>
      ) : list.error ? (
        <ErrorBox error={list.error} />
      ) : items.length === 0 ? (
        <EmptyState
          icon={<Inbox />}
          title={filtered ? "Nothing matches" : status === "pending" ? "The queue is empty" : `No ${status === "all" ? "" : status} suggestions`}
          action={
            status === "pending" &&
            !filtered &&
            canWrite && (
              <div className="flex flex-wrap justify-center gap-2">
                <Button icon={<Plus size={15} />} onClick={() => setSuggestOpen(true)}>
                  Suggest a paper
                </Button>
                <ButtonLink to={litPath(slug, "/radar")} icon={<Radar size={15} />}>
                  Open the radar
                </ButtonLink>
              </div>
            )
          }
        >
          {status === "pending" && !filtered ? "New suggestions from people, agents and the radar show up here." : "Try another filter."}
        </EmptyState>
      ) : (
        <>
          <ul className="space-y-3">
            {items.map((s) => (
              <SuggestionCard
                key={s.id}
                slug={slug}
                s={s}
                canWrite={canWrite}
                onAccept={() => setAccepting(s)}
                onReject={() => setRejecting(s)}
                onReopen={() => reopen.mutate(s.id)}
                reopening={reopen.isPending && reopen.variables === s.id}
                onRadar={(id) => update("radar_query_id", id)}
              />
            ))}
          </ul>
          {items.length < total && (
            <div className="mt-4 flex justify-center">
              <Button loading={list.isFetching} onClick={() => setLimit((l) => l + PAGE)}>
                Show more ({total - items.length} left)
              </Button>
            </div>
          )}
        </>
      )}
      <ErrorBox error={reopen.error} className="mt-3" />

      <AcceptModal slug={slug} s={accepting} onClose={() => setAccepting(null)} />
      <RejectModal slug={slug} s={rejecting} onClose={() => setRejecting(null)} />
      <AddPaperModal slug={slug} open={suggestOpen} mode="suggest" onClose={() => setSuggestOpen(false)} />
    </div>
  );
}

function SourceBadge({ s, onRadar }: { s: Suggestion; onRadar: (id: string) => void }) {
  if (s.source === "radar")
    return (
      <button type="button" onClick={() => s.radar_query_id && onRadar(s.radar_query_id)} disabled={!s.radar_query_id} title="Show only this radar query">
        <Badge tone="violet" icon={<Radar size={12} />}>
          Radar{s.radar_query ? `: ${s.radar_query}` : ""}
        </Badge>
      </button>
    );
  return (
    <span className="inline-flex items-center gap-1.5 text-xs text-muted">
      <Badge tone={s.source === "agent" ? "info" : "neutral"} icon={s.source === "agent" ? <Bot size={12} /> : <User size={12} />}>
        {s.source === "agent" ? "Agent" : "Person"}
      </Badge>
      <ActorBadge actor={s.created_by} size="sm" />
    </span>
  );
}

function SuggestionCard({
  slug,
  s,
  canWrite,
  onAccept,
  onReject,
  onReopen,
  reopening,
  onRadar,
}: {
  slug: string;
  s: Suggestion;
  canWrite: boolean;
  onAccept: () => void;
  onReject: () => void;
  onReopen: () => void;
  reopening: boolean;
  onRadar: (id: string) => void;
}) {
  const meta = [shortAuthors(s.authors), s.venue, s.year].filter(Boolean);
  return (
    <li className="rounded-lg border border-line bg-surface p-4 shadow-xs">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <SourceBadge s={s} onRadar={onRadar} />
            <ScoreBadge score={s.score} />
            <span className="text-xs text-muted">
              <TimeAgo date={s.created_at} />
            </span>
          </div>
          <h3 className="mt-1.5 font-medium text-fg">{s.title}</h3>
          {meta.length > 0 && <p className="mt-0.5 text-sm text-muted">{meta.join(" · ")}</p>}
          {s.reason && <p className="mt-2 border-l-2 border-accent/40 pl-3 text-sm text-fg/80">{s.reason}</p>}
          {s.abstract && (
            <div className="mt-2">
              <Clamp text={s.abstract} lines={2} />
            </div>
          )}
          <div className="mt-2 text-sm">
            <OutsideLink fields={s} label="Open paper" />
          </div>
        </div>
        {s.status === "pending" && canWrite && (
          <div className="flex shrink-0 gap-2 sm:flex-col">
            <Button variant="primary" size="sm" icon={<Check size={14} />} onClick={onAccept}>
              Accept
            </Button>
            <Button size="sm" icon={<X size={14} />} onClick={onReject}>
              Reject
            </Button>
          </div>
        )}
      </div>
      {s.status !== "pending" && (
        <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-line pt-3 text-sm text-muted">
          <Badge tone={s.status === "accepted" ? "ok" : "danger"}>{s.status === "accepted" ? "Accepted" : "Rejected"}</Badge>
          {s.decided_by && <span>by {s.decided_by.name}</span>}
          {s.decided_at && <TimeAgo date={s.decided_at} />}
          {s.decision_note && <span className="text-fg/80">— {s.decision_note}</span>}
          {s.status === "accepted" && s.paper_id && (
            <Link to={litPath(slug, `/${s.paper_id}`)} className="text-accent hover:underline">
              Open in library
            </Link>
          )}
          {s.status === "rejected" && canWrite && (
            <Button size="sm" variant="ghost" icon={<RotateCcw size={13} />} loading={reopening} onClick={onReopen} className="ml-auto">
              Put back in queue
            </Button>
          )}
        </div>
      )}
    </li>
  );
}

function AcceptModal({ slug, s, onClose }: { slug: string; s: Suggestion | null; onClose: () => void }) {
  const accept = useAcceptSuggestion(slug);
  const [tags, setTags] = useState("");
  const [status, setStatus] = useState<PaperStatus>("to_read");
  const [why, setWhy] = useState("");
  useEffect(() => {
    if (s) {
      setTags("");
      setStatus("to_read");
      setWhy(s.reason && s.source !== "radar" ? s.reason : "");
      accept.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [s?.id]);
  const done = accept.data;
  const submit = () => s && accept.mutate({ id: s.id, tags: parseTags(tags), status, why });
  return (
    <Modal
      open={!!s}
      onClose={onClose}
      title={done ? "Added to the library" : "Accept suggestion"}
      footer={
        done ? (
          <>
            <Button variant="ghost" onClick={onClose}>
              Back to the queue
            </Button>
            <ButtonLink variant="primary" to={litPath(slug, `/${done.paper.id}`)} onClick={onClose}>
              Open paper
            </ButtonLink>
          </>
        ) : (
          <>
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button variant="primary" icon={<Check size={15} />} loading={accept.isPending} onClick={submit}>
              Accept
            </Button>
          </>
        )
      }
    >
      {done ? (
        <p className="text-sm text-muted">
          {done.created ? "The paper is now in the library." : "This paper was already in the library, so we linked the suggestion to it."}
        </p>
      ) : (
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
        >
          <p className="text-sm font-medium text-fg">{s?.title}</p>
          <div className="grid gap-3 sm:grid-cols-3">
            <Input wrapperClassName="sm:col-span-2" label="Tags" value={tags} onChange={(e) => setTags(e.target.value)} placeholder="snow, baseline" hint="Optional, separate with commas" />
            <Select label="Status" value={status} onChange={(e) => setStatus(e.target.value as PaperStatus)} options={PAPER_STATUSES.map((v) => ({ value: v, label: PAPER_STATUS_LABELS[v] }))} />
          </div>
          <Textarea label="Why it matters" rows={3} value={why} onChange={(e) => setWhy(e.target.value)} placeholder="Optional. Markdown works." />
          <ErrorBox error={accept.error} />
          <button type="submit" className="hidden" aria-hidden tabIndex={-1} />
        </form>
      )}
    </Modal>
  );
}

function RejectModal({ slug, s, onClose }: { slug: string; s: Suggestion | null; onClose: () => void }) {
  const reject = useRejectSuggestion(slug);
  const [reason, setReason] = useState("");
  useEffect(() => {
    if (s) {
      setReason("");
      reject.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [s?.id]);
  const submit = () => s && reject.mutate({ id: s.id, reason }, { onSuccess: onClose });
  return (
    <Modal
      open={!!s}
      onClose={onClose}
      title="Reject suggestion"
      size="sm"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="danger" loading={reject.isPending} onClick={submit}>
            Reject
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <p className="text-sm font-medium text-fg">{s?.title}</p>
        <Textarea label="Why not?" rows={3} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Optional. For example: off topic, too old, we have a better paper." hint="The radar will not suggest this paper again." />
        <ErrorBox error={reject.error} />
      </div>
    </Modal>
  );
}
