/**
 * The List view of Connections. It is also what screen readers get.
 * - Nearby: the links of the item grouped by meaning ("Made from", "Evidence for"), as before,
 *   with the stance on evidence rows. Editors can remove a link.
 * - For and against: evidence by stance (For / Against / Informs), then the other links.
 * - How we got here: one stacked row per item, nearest first (title; then type, status, "Needs a
 *   new check: <cause>", owner, last change and the path from the focus). Rows never scroll
 *   sideways, at any width.
 * - What depends on this: the same rows grouped by type, the results, decisions and docs first;
 *   runs and steps (the work in between) are folded ("Show 15 runs").
 */
import clsx from "clsx";
import { ChevronRight, Trash } from "lucide-react";
import { useState, type ReactNode } from "react";
import { Link } from "react-router";
import type { ConnEdge, ConnNode, Connections } from "@/api/connections";
import { useLinks, useRemoveLink, type LinkItem, type Rel } from "@/api/core";
import { typeLabel } from "../EntityLink";
import { StatusBadge } from "../StatusBadge";
import { TimeAgo } from "../TimeAgo";
import { agentName, causeText, deadWord, FAMILY_VAR, isUnconfirmedAgent, RECHECK, typeIcon } from "./family";
import { flatNodes, pathsFromFocus, stanceGroups } from "./prepare";
import { StanceMenu } from "./StanceMenu";

/** How a link reads from this entity's side. */
export const OUT_LABEL: Record<Rel, string> = {
  derived_from: "Made from",
  produced_by: "Produced by",
  affects: "Affects",
  fixes: "Fixes",
  mentions: "Mentions",
  evidence: "Evidence",
  relates: "Related",
  part_of: "Part of",
  tracks: "Tracks",
};
const IN_LABEL: Record<Rel, string> = {
  derived_from: "Used by",
  produced_by: "Produced",
  affects: "Affected by",
  fixes: "Fixed by",
  mentions: "Mentioned in",
  evidence: "Evidence for",
  relates: "Related",
  part_of: "Contains",
  tracks: "Tracked by",
};

export type LinkIdOf = (e: ConnEdge) => string | null;

/** A ring as words, with the cause inline (not only on hover): "Needs a new check: open data
 * issue #1 on “Satellite snow maps”", "failed", "retracted". */
export function RingNote({ node, hideCause }: { node: ConnNode; hideCause?: boolean }) {
  if (node.ring === "dead") return <span className="text-meta text-muted">{deadWord(node)}</span>;
  if (node.ring !== "suspect") return null;
  const cause = hideCause ? null : causeText(node);
  return (
    <span className="text-meta text-fg">
      <span className="font-medium text-warn">
        <span aria-hidden>! </span>
        {RECHECK}
      </span>
      {cause && <span className="text-muted">: {cause}</span>}
    </span>
  );
}

/** "checked" / "not checked" for results and runs (the ring in words). */
function TrustWord({ node }: { node: ConnNode }) {
  if (node.ring === "checked") return <span className="text-meta text-ok">checked</span>;
  if (node.ring === "draft" && (node.type === "finding" || node.type === "run")) return <span className="text-meta text-muted">not checked</span>;
  return null;
}

function TypeChip({ type, family }: { type: string; family?: ConnNode["family"] }) {
  const Icon = typeIcon(type);
  return (
    <span className="mt-0.5 inline-flex shrink-0 items-center gap-1 rounded bg-subtle px-1 text-meta uppercase text-muted">
      <Icon size={11} aria-hidden style={family ? { color: FAMILY_VAR[family] } : undefined} />
      {typeLabel(type)}
    </span>
  );
}

function AgentNote({ edge }: { edge: ConnEdge | undefined }) {
  if (!edge || !isUnconfirmedAgent(edge)) return null;
  return (
    <span className="shrink-0 border-b border-dashed border-line-strong text-meta text-muted" title={`Link made by ${agentName(edge)}, not confirmed by a person yet`}>
      link by {agentName(edge)}
    </span>
  );
}

function ItemTitle({ node }: { node: ConnNode }) {
  const cls = clsx("min-w-0 break-words hover:text-accent hover:underline", node.ring === "dead" ? "text-muted line-through" : "text-fg");
  return node.url ? (
    <Link to={node.url} className={cls} title={node.title}>
      {node.title}
    </Link>
  ) : (
    <span className={cls}>{node.title}</span>
  );
}

export function ConnectionsList({
  slug,
  data,
  canWrite,
  linkIdOf,
  isPageItem,
}: {
  slug: string;
  data: Connections;
  canWrite: boolean;
  linkIdOf: LinkIdOf;
  /** the focus is the page's own item (removing links is offered there) */
  isPageItem: boolean;
}) {
  if (data.mode === "up" || data.mode === "down") return <TraceList data={data} slug={slug} canWrite={canWrite} linkIdOf={linkIdOf} />;
  if (data.mode === "for_against") return <ForAgainst data={data} slug={slug} canWrite={canWrite} linkIdOf={linkIdOf} />;
  return <NearbyList data={data} slug={slug} canWrite={canWrite} linkIdOf={linkIdOf} removable={isPageItem} />;
}

/** "Nearby": the item's own links grouped by meaning (the list as it always was). */
function NearbyList({ slug, data, canWrite, linkIdOf, removable }: { slug: string; data: Connections; canWrite: boolean; linkIdOf: LinkIdOf; removable: boolean }) {
  const { data: links } = useLinks(slug, data.focus.type, data.focus.key);
  const remove = useRemoveLink(slug);
  // stance and agent of each link, from the connections answer (matched by the pages of both ends)
  const urlOf = new Map([data.focus, ...flatNodes(data)].map((n) => [n.ref, n.url]));
  const edgeOf = new Map<string, ConnEdge>();
  for (const e of data.edges) {
    const id = linkIdOf(e);
    if (id) edgeOf.set(id, e);
    edgeOf.set(`${urlOf.get(e.src)}|${e.rel}|${urlOf.get(e.dst)}`, e);
  }
  const find = (l: LinkItem) => edgeOf.get(l.id) ?? edgeOf.get(`${l.src.url}|${l.rel}|${l.dst.url}`);
  type Row = { key: string; label: string; link: LinkItem; other: LinkItem["src"] };
  const all: Row[] = [
    ...(links?.outgoing ?? []).map((l) => ({ key: l.id, label: OUT_LABEL[l.rel] ?? l.rel, link: l, other: l.dst })),
    ...(links?.incoming ?? []).map((l) => ({ key: l.id + "-in", label: IN_LABEL[l.rel] ?? l.rel, link: l, other: l.src })),
  ];
  // an entity that is linked with a real relation and also mentioned is shown once (not under "Mentions")
  const strong = new Set(all.filter((r) => r.link.rel !== "mentions").map((r) => `${r.other.type}:${r.other.id}`));
  const rows = all.filter((r) => r.link.rel !== "mentions" || !strong.has(`${r.other.type}:${r.other.id}`));
  const groups = new Map<string, Row[]>();
  for (const r of rows) groups.set(r.label, [...(groups.get(r.label) ?? []), r]);
  if (!links) return null;
  if (rows.length === 0) return <EmptyLine />;
  return (
    <div className="space-y-3">
      {[...groups.entries()].map(([label, items]) => (
        <div key={label}>
          <h4 className="mb-1 text-xs font-normal text-muted">{label}</h4>
          <ul className="space-y-1">
            {items.map((r) => {
              const e = find(r.link);
              return (
                <li key={r.key} className="group/row flex items-start gap-1.5 text-sm">
                  <TypeChip type={r.other.type} />
                  <Link to={r.other.url} className="min-w-0 flex-1 truncate text-fg hover:text-accent hover:underline" title={r.link.note || r.other.title}>
                    {r.other.title}
                  </Link>
                  <AgentNote edge={e} />
                  {r.link.rel === "evidence" && e?.stance && (
                    <StanceMenu slug={slug} linkId={r.link.id} canWrite={canWrite} info={{ stance: e.stance, stance_explicit: e.stance_explicit, unconfirmed: isUnconfirmedAgent(e) }} />
                  )}
                  {canWrite && removable && (
                    <button
                      type="button"
                      onClick={() => remove.mutate(r.link.id)}
                      className="invisible shrink-0 rounded p-0.5 text-muted group-hover/row:visible group-focus-within/row:visible hover:text-danger focus-visible:visible"
                      aria-label={`Remove link to ${r.other.title}`}
                    >
                      <Trash size={13} />
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </div>
  );
}

/** "For and against": the evidence by stance, then the other links. */
function ForAgainst({ slug, data, canWrite, linkIdOf }: { slug: string; data: Connections; canWrite: boolean; linkIdOf: LinkIdOf }) {
  const groups = stanceGroups(data);
  if (groups.length === 0) return <EmptyLine forAgainst />;
  return (
    <div className="space-y-3">
      {groups.map((g) => (
        <div key={g.label}>
          <h4 className="mb-1 text-xs font-normal text-muted">
            {g.label} <span className="tabular-nums">({g.rows.length})</span>
          </h4>
          <ul className="space-y-1">
            {g.rows.map(({ node, edge }) => (
              <li key={node.ref} className="text-sm">
                {/* the title first, so it can wrap; the stance and the facts on the line below */}
                <span className="flex min-w-0 items-start gap-1.5">
                  <TypeChip type={node.type} family={node.family} />
                  <ItemTitle node={node} />
                </span>
                <span className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-meta text-muted">
                  {edge.style === "evidence" && (
                    <StanceMenu
                      slug={slug}
                      linkId={linkIdOf(edge)}
                      canWrite={canWrite}
                      info={{ stance: edge.stance ?? "informs", stance_explicit: edge.stance_explicit, unconfirmed: isUnconfirmedAgent(edge) }}
                    />
                  )}
                  {node.status && <StatusBadge status={node.status} />}
                  <TrustWord node={node} />
                  <RingNote node={node} />
                  <AgentNote edge={edge} />
                </span>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
}

/** Types in "What depends on this", in the order a PI reads them: what may now be wrong first. */
const DOWN_ORDER = ["finding", "decision", "doc", "submission", "chapter", "idea", "thread", "paper", "meeting", "dataset", "pointer", "issue", "repo", "run", "step"];
/** The work between the focus and the claims: folded until asked for. */
const FOLDED = new Set(["run", "step"]);

function plural(type: string, n: number): string {
  const word = type === "finding" ? "result" : type === "thread" ? "question" : type === "pointer" ? "data path" : typeLabel(type).toLowerCase();
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

/** "How we got here" (nearest first) and "What depends on this" (grouped by type, claims first). */
function TraceList({ slug, data, canWrite, linkIdOf }: { slug: string; data: Connections; canWrite: boolean; linkIdOf: LinkIdOf }) {
  const paths = pathsFromFocus(data);
  const titleOf = new Map([data.focus, ...data.nodes].map((n) => [n.ref, n.title]));
  const rows = flatNodes(data).sort((a, b) => a.distance - b.distance || a.type.localeCompare(b.type) || a.title.localeCompare(b.title));
  if (rows.length === 0) return <EmptyLine />;
  const edgeInto = (ref: string) => data.edges.find((e) => e.src === ref || e.dst === ref);
  // "What does this break?" from an issue: every row needs a new check because of this issue
  // (the health line says so once), so the rows do not repeat the cause
  const fromIssue = data.mode === "down" && data.focus.type === "issue";
  const row = (n: ConnNode) => (
    <TraceRow key={n.ref} n={n} slug={slug} canWrite={canWrite} linkIdOf={linkIdOf} path={paths.get(n.ref)} titleOf={titleOf} edge={edgeInto(n.ref)} focus={data.focus.ref} hideCause={fromIssue} />
  );
  const label = data.mode === "up" ? "How we got here" : "What depends on this";
  if (data.mode !== "down")
    return (
      <ul className="divide-y divide-line/60" aria-label={label}>
        {rows.map(row)}
      </ul>
    );
  const groups = new Map<string, ConnNode[]>();
  for (const n of rows) groups.set(n.type, [...(groups.get(n.type) ?? []), n]);
  const order = [...groups.keys()].sort((a, b) => (DOWN_ORDER.indexOf(a) + 1 || 99) - (DOWN_ORDER.indexOf(b) + 1 || 99) || a.localeCompare(b));
  return (
    <div className="space-y-3" aria-label={label}>
      <p className="text-meta text-muted">{order.map((t) => plural(t, groups.get(t)!.length)).join(" · ")}</p>
      {order.map((t) => (
        <TraceGroup key={t} title={plural(t, groups.get(t)!.length)} folded={FOLDED.has(t)}>
          {groups.get(t)!.map(row)}
        </TraceGroup>
      ))}
    </div>
  );
}

function TraceGroup({ title, folded, children }: { title: string; folded: boolean; children: ReactNode }) {
  const [open, setOpen] = useState(!folded);
  return (
    <section>
      <h4 className="text-xs font-normal text-muted">
        <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)} className="inline-flex items-center gap-1 rounded-control py-0.5 pr-1 hover:text-fg focus-visible:outline-2 focus-visible:outline-accent">
          <ChevronRight size={12} className={clsx("transition-transform motion-reduce:transition-none", open && "rotate-90")} aria-hidden />
          {open || !folded ? title.charAt(0).toUpperCase() + title.slice(1) : `Show ${title}`}
        </button>
      </h4>
      {open && <ul className="divide-y divide-line/60">{children}</ul>}
    </section>
  );
}

/** One stacked row: the title (wraps); then type, status, checked or not, the cause of a needed
 * re-check, owner and last change; then how it connects to the focus. */
function TraceRow({
  n,
  slug,
  canWrite,
  linkIdOf,
  path,
  titleOf,
  edge,
  focus,
  hideCause,
}: {
  n: ConnNode;
  slug: string;
  canWrite: boolean;
  linkIdOf: LinkIdOf;
  path: { labels: string[]; via: string[] } | undefined;
  titleOf: Map<string, string>;
  edge: ConnEdge | undefined;
  focus: string;
  hideCause?: boolean;
}) {
  const direct = edge && (edge.src === focus || edge.dst === focus);
  // "rests on" for a direct link; "via Training tiles › 14 runs" for an item further away
  const between = (path?.via ?? []).slice(0, -1).map((r) => titleOf.get(r) ?? "");
  const how = between.length ? `via ${between.map((t) => (t.length > 40 ? t.slice(0, 39) + "…" : t)).join(" › ")}` : (path?.labels[0] ?? "");
  return (
    <li className="py-1.5 text-sm">
      <span className="flex min-w-0 items-start gap-1.5">
        <TypeChip type={n.type} family={n.family} />
        <ItemTitle node={n} />
      </span>
      <span className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-meta text-muted">
        {n.status && <StatusBadge status={n.status} />}
        <TrustWord node={n} />
        <RingNote node={n} hideCause={hideCause} />
        {n.owner && <span>{n.owner}</span>}
        {n.updated_at && <TimeAgo date={n.updated_at} />}
        {edge && isUnconfirmedAgent(edge) && <AgentNote edge={edge} />}
      </span>
      {(how || (direct && edge?.style === "evidence" && edge.stance)) && (
        <span className="mt-0.5 flex flex-wrap items-center gap-x-2 text-meta text-muted">
          {direct && edge?.style === "evidence" && edge.stance ? (
            <StanceMenu slug={slug} linkId={linkIdOf(edge)} canWrite={canWrite} info={{ stance: edge.stance, stance_explicit: edge.stance_explicit, unconfirmed: isUnconfirmedAgent(edge) }} />
          ) : (
            <span className="break-words">{how}</span>
          )}
        </span>
      )}
    </li>
  );
}

export function EmptyLine({ forAgainst }: { forAgainst?: boolean }) {
  return (
    <p className="text-sm text-muted">
      {forAgainst ? "No result tests this yet." : "No connections yet."} Use <span className="font-medium text-fg">+</span> to add a link
      {forAgainst ? ", or link a result to it as its evidence." : "."}
    </p>
  );
}
