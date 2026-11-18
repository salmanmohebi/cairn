import { Link2, Plus, Trash } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { errorMessage } from "@/api/client";
import { ENTITY_LABELS, ENTITY_TYPES, RELS, useAddLink, useCanWrite, useLinks, useRemoveLink, type EntityType, type LinkItem, type Rel } from "@/api/core";
import { Button } from "./Button";
import { ErrorBox } from "./ErrorBox";
import { Input } from "./Input";
import { Modal } from "./Modal";
import { Select } from "./Select";

/** How a link reads from this entity's side. */
const OUT_LABEL: Record<Rel, string> = {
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

type Row = { key: string; label: string; link: LinkItem; other: LinkItem["src"] };

/** Links and backlinks of one entity, grouped by meaning. Editors can add and remove links. */
export function LinksPanel({ projectSlug, targetType, targetId }: { projectSlug: string; targetType: string; targetId: string }) {
  const { data } = useLinks(projectSlug, targetType, targetId);
  const canWrite = useCanWrite(projectSlug);
  const remove = useRemoveLink(projectSlug);
  const [adding, setAdding] = useState(false);
  const all: Row[] = [
    ...(data?.outgoing ?? []).map((l) => ({ key: l.id, label: OUT_LABEL[l.rel] ?? l.rel, link: l, other: l.dst })),
    ...(data?.incoming ?? []).map((l) => ({ key: l.id + "-in", label: IN_LABEL[l.rel] ?? l.rel, link: l, other: l.src })),
  ];
  // an entity that is linked with a real relation and also mentioned is shown once (not under "Mentions")
  const strong = new Set(all.filter((r) => r.link.rel !== "mentions").map((r) => `${r.other.type}:${r.other.id}`));
  const rows = all.filter((r) => r.link.rel !== "mentions" || !strong.has(`${r.other.type}:${r.other.id}`));
  const groups = new Map<string, Row[]>();
  for (const r of rows) groups.set(r.label, [...(groups.get(r.label) ?? []), r]);

  return (
    <section>
      <div className="mb-2 flex items-center justify-between">
        <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-muted">
          <Link2 size={13} aria-hidden /> Links
        </h3>
        {canWrite && (
          <button type="button" onClick={() => setAdding(true)} className="rounded p-0.5 text-muted hover:bg-subtle hover:text-fg" aria-label="Add link" title="Add link">
            <Plus size={15} />
          </button>
        )}
      </div>
      {rows.length === 0 ? (
        <p className="text-sm text-muted">No links yet.</p>
      ) : (
        <div className="space-y-3">
          {[...groups.entries()].map(([label, items]) => (
            <div key={label}>
              <p className="mb-1 text-xs text-muted">{label}</p>
              <ul className="space-y-1">
                {items.map((r) => (
                  <li key={r.key} className="group flex items-start gap-1.5 text-sm">
                    <span className="mt-0.5 shrink-0 rounded bg-subtle px-1 text-[10px] uppercase text-muted">{ENTITY_LABELS[r.other.type as EntityType] ?? r.other.type}</span>
                    <Link to={r.other.url} className="min-w-0 flex-1 truncate text-fg hover:text-accent hover:underline" title={r.link.note || r.other.title}>
                      {r.other.title}
                    </Link>
                    {canWrite && (
                      <button
                        type="button"
                        onClick={() => remove.mutate(r.link.id)}
                        className="invisible shrink-0 rounded p-0.5 text-muted group-hover:visible hover:text-danger"
                        aria-label="Remove link"
                      >
                        <Trash size={13} />
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
      <AddLinkModal open={adding} onClose={() => setAdding(false)} projectSlug={projectSlug} srcType={targetType} srcId={targetId} />
    </section>
  );
}

function AddLinkModal({ open, onClose, projectSlug, srcType, srcId }: { open: boolean; onClose: () => void; projectSlug: string; srcType: string; srcId: string }) {
  const add = useAddLink(projectSlug);
  const [rel, setRel] = useState<Rel>("relates");
  const [dstType, setDstType] = useState<string>("dataset");
  const [dstId, setDstId] = useState("");
  const submit = () =>
    add.mutate(
      { src_type: srcType, src_id: srcId, rel, dst_type: dstType, dst_id: dstId.trim() },
      {
        onSuccess: () => {
          setDstId("");
          onClose();
        },
      },
    );
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Add a link"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" onClick={submit} loading={add.isPending} disabled={!dstId.trim()}>
            Add link
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Select label="This item…" value={rel} onChange={(e) => setRel(e.target.value as Rel)} options={RELS.map((r) => ({ value: r, label: `${OUT_LABEL[r]} (${r})` }))} />
        <div className="grid grid-cols-2 gap-3">
          <Select label="Type" value={dstType} onChange={(e) => setDstType(e.target.value)} options={ENTITY_TYPES.map((t) => ({ value: t, label: ENTITY_LABELS[t] }))} />
          <Input label="Id, number or slug" value={dstId} onChange={(e) => setDstId(e.target.value)} placeholder="e.g. 12" onKeyDown={(e) => e.key === "Enter" && submit()} />
        </div>
        {add.error && <ErrorBox error={errorMessage(add.error)} />}
      </div>
    </Modal>
  );
}
