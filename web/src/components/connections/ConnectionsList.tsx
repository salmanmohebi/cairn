/**
 * The List view of Connections. It is also what screen readers get.
 * - Nearby: the links of the item grouped by meaning ("Made from", "Evidence for"), as before,
 *   with the stance on evidence rows. Editors can remove a link.
 * - For and against: evidence by stance (For / Against / Informs), then the other links.
 * - How we got here / What depends on this: a real table with the relation path and the distance.
 */
import clsx from "clsx";
import { Trash } from "lucide-react";
import { Link } from "react-router";
import type { ConnEdge, ConnNode, Connections } from "@/api/connections";
import { useLinks, useRemoveLink, type LinkItem, type Rel } from "@/api/core";
import { typeLabel } from "../EntityLink";
import { StatusBadge } from "../StatusBadge";
import { TimeAgo } from "../TimeAgo";
import { agentName, FAMILY_VAR, isUnconfirmedAgent, ringWord, typeIcon } from "./family";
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

/** A ring as words: "suspect: data issue #7", "no longer valid", "not checked". */
function RingNote({ node }: { node: ConnNode }) {
  if (node.ring !== "suspect" && node.ring !== "dead") return null;
  const word = ringWord(node);
  return (
    <span className={clsx("shrink-0 text-meta", node.ring === "suspect" ? "text-warn" : "text-muted")} title={word ?? undefined}>
      {node.ring === "suspect" ? "! suspect" : "no longer valid"}
    </span>
  );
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
    <span className="shrink-0 border-b border-dashed border-line-strong text-meta text-muted" title={`Made by ${agentName(edge)}, not confirmed by a person yet`}>
      {agentName(edge)}
    </span>
  );
}

function ItemTitle({ node }: { node: ConnNode }) {
  const cls = clsx("min-w-0 truncate hover:text-accent hover:underline", node.ring === "dead" ? "text-muted line-through" : "text-fg");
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
  if (data.mode === "up" || data.mode === "down") return <TraceTable data={data} slug={slug} canWrite={canWrite} linkIdOf={linkIdOf} />;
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
              <li key={node.ref} className="flex items-start gap-1.5 text-sm">
                {edge.style === "evidence" && (
                  <StanceMenu
                    slug={slug}
                    linkId={linkIdOf(edge)}
                    canWrite={canWrite}
                    className="w-24"
                    info={{ stance: edge.stance ?? "informs", stance_explicit: edge.stance_explicit, unconfirmed: isUnconfirmedAgent(edge) }}
                  />
                )}
                <span className="min-w-0 flex-1">
                  <span className="flex min-w-0 items-start gap-1.5">
                    <TypeChip type={node.type} family={node.family} />
                    <ItemTitle node={node} />
                  </span>
                  {(node.status || node.ring === "suspect" || node.ring === "dead" || isUnconfirmedAgent(edge)) && (
                    <span className="flex flex-wrap items-center gap-x-2 text-meta text-muted">
                      {node.status && <StatusBadge status={node.status} />}
                      <RingNote node={node} />
                      <AgentNote edge={edge} />
                    </span>
                  )}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
}

/** "How we got here" / "What depends on this": item, type, relation path, distance, status, owner, last change. */
function TraceTable({ slug, data, canWrite, linkIdOf }: { slug: string; data: Connections; canWrite: boolean; linkIdOf: LinkIdOf }) {
  const paths = pathsFromFocus(data);
  const rows = flatNodes(data).sort((a, b) => a.distance - b.distance || a.type.localeCompare(b.type) || a.title.localeCompare(b.title));
  if (rows.length === 0) return <EmptyLine />;
  const edgeInto = (ref: string) => data.edges.find((e) => e.src === ref || e.dst === ref);
  return (
    <div className="-mx-1 overflow-x-auto px-1" tabIndex={0} role="region" aria-label={data.mode === "up" ? "How we got here, as a table" : "What depends on this, as a table"}>
      <table className="w-full min-w-[38rem] text-left text-sm">
        <thead>
          <tr className="border-b border-line text-meta text-muted">
            <th scope="col" className="py-1.5 pr-3 font-normal">Item</th>
            <th scope="col" className="py-1.5 pr-3 font-normal">How it connects</th>
            <th scope="col" className="py-1.5 pr-3 text-right font-normal">Distance</th>
            <th scope="col" className="py-1.5 pr-3 font-normal">Status</th>
            <th scope="col" className="py-1.5 pr-3 font-normal">Owner</th>
            <th scope="col" className="py-1.5 font-normal">Last change</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((n) => {
            const p = paths.get(n.ref);
            const e = edgeInto(n.ref);
            return (
              <tr key={n.ref} className="border-b border-line/60 align-top last:border-0">
                <td className="max-w-[15rem] py-1.5 pr-3">
                  <span className="flex min-w-0 items-center gap-1.5">
                    <ItemTitle node={n} />
                    <RingNote node={n} />
                  </span>
                  <span className="flex min-w-0 flex-wrap items-center gap-x-1.5 text-meta text-muted">
                    {typeLabel(n.type)}
                    {e && isUnconfirmedAgent(e) && (
                      <>
                        <span aria-hidden>·</span>
                        <AgentNote edge={e} />
                      </>
                    )}
                  </span>
                </td>
                <td className="py-1.5 pr-3 whitespace-nowrap text-muted">
                  {e?.style === "evidence" && e.stance && p?.labels.length === 1 ? (
                    <StanceMenu slug={slug} linkId={linkIdOf(e)} canWrite={canWrite} info={{ stance: e.stance, stance_explicit: e.stance_explicit, unconfirmed: isUnconfirmedAgent(e) }} />
                  ) : (
                    (p?.labels ?? []).join(" › ") || "—"
                  )}
                </td>
                <td className="py-1.5 pr-3 text-right tabular-nums text-muted">{n.distance}</td>
                <td className="py-1.5 pr-3">{n.status ? <StatusBadge status={n.status} /> : <span className="text-muted">—</span>}</td>
                <td className="max-w-[9rem] truncate py-1.5 pr-3 whitespace-nowrap text-muted" title={n.owner ?? undefined}>
                  {n.owner ?? "—"}
                </td>
                <td className="py-1.5 whitespace-nowrap text-muted">{n.updated_at ? <TimeAgo date={n.updated_at} /> : "—"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function EmptyLine({ forAgainst }: { forAgainst?: boolean }) {
  return (
    <p className="text-sm text-muted">
      {forAgainst ? "No evidence for or against yet." : "No connections yet."} Use <span className="font-medium text-fg">+</span> to add a link
      {forAgainst ? ", or link this from a result as its evidence." : "."}
    </p>
  );
}
