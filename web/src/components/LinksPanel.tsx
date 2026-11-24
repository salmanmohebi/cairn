import { Maximize2, Network, Plus } from "lucide-react";
import clsx from "clsx";
import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { errorMessage } from "@/api/client";
import type { ConnMode } from "@/api/connections";
import { ENTITY_LABELS, ENTITY_TYPES, RELS, useAddLink, useCanWrite, type Rel } from "@/api/core";
import { Button } from "./Button";
import { Connections } from "./connections/Connections";
import { OUT_LABEL } from "./connections/ConnectionsList";
import { LazyConnectionsModal } from "./connections";
import { ErrorBox } from "./ErrorBox";
import { Input } from "./Input";
import { Modal } from "./Modal";
import { Select } from "./Select";

const iconBtn = "rounded p-1 text-muted hover:bg-subtle hover:text-fg focus-visible:outline-2 focus-visible:outline-accent";

/** True once the element is on screen or close to it (then it stays true). */
function useNearView(ref: RefObject<HTMLElement | null>): boolean {
  const [near, setNear] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (near || !el) return;
    if (typeof IntersectionObserver === "undefined") {
      setNear(true);
      return;
    }
    const obs = new IntersectionObserver((entries) => entries.some((e) => e.isIntersecting) && setNear(true), { rootMargin: "600px 0px" });
    obs.observe(el);
    return () => obs.disconnect();
  }, [ref, near]);
  return near;
}

/**
 * Connections of one entity (open on every item page, after its content): a List | Graph switch.
 * List is the links grouped by meaning (or the trace as stacked rows); Graph is the fixed compass
 * view. Editors can add and remove links and change the stance of evidence. The Expand button
 * shows the same view full screen. It loads when it comes near the screen.
 */
export function LinksPanel({ projectSlug, targetType, targetId, className }: { projectSlug: string; targetType: string; targetId: string; className?: string }) {
  const box = useRef<HTMLElement>(null);
  const near = useNearView(box);
  const canWrite = useCanWrite(projectSlug);
  const [adding, setAdding] = useState(false);
  const [expanded, setExpanded] = useState<{ type: string; key: string; mode: ConnMode | undefined } | null>(null);
  const [state, setState] = useState<{ type: string; key: string; mode: ConnMode | undefined }>({ type: targetType, key: targetId, mode: undefined });
  const onState = useCallback((s: { type: string; key: string; mode: ConnMode | undefined }) => setState(s), []);

  if (!near)
    return (
      <section ref={box} aria-label="Connections" className={clsx("min-h-40", className)}>
        <h2 className="flex items-center gap-1.5 text-sm font-semibold text-muted">
          <Network size={13} aria-hidden /> Connections
        </h2>
      </section>
    );
  return (
    <section ref={box} aria-label="Connections" className={className}>
      <Connections
        projectSlug={projectSlug}
        type={targetType}
        id={targetId}
        onState={onState}
        heading={
          <h2 className="flex items-center gap-1.5 text-sm font-semibold text-muted">
            <Network size={13} aria-hidden /> Connections
          </h2>
        }
        actions={
          <>
            {canWrite && (
              <button type="button" onClick={() => setAdding(true)} className={iconBtn} aria-label="Add link" title="Add link">
                <Plus size={15} />
              </button>
            )}
            <button type="button" onClick={() => setExpanded(state)} className={iconBtn} aria-label="Open full screen" title="Open full screen" aria-haspopup="dialog">
              <Maximize2 size={14} />
            </button>
          </>
        }
      />
      <AddLinkModal open={adding} onClose={() => setAdding(false)} projectSlug={projectSlug} srcType={targetType} srcId={targetId} />
      <LazyConnectionsModal
        open={!!expanded}
        onClose={() => setExpanded(null)}
        projectSlug={projectSlug}
        type={expanded?.type ?? targetType}
        id={expanded?.key ?? targetId}
        mode={expanded?.mode}
      />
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
