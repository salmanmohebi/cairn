import { Bug, Check, Copy, FileStack, MoreHorizontal, Pencil, Plus, StickyNote, Trash, Upload } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router";
import { useCanWrite } from "@/api/core";
import {
  formatBytes,
  POINTER_KINDS,
  POINTER_STATUS_LABELS,
  POINTER_STATUSES,
  useBulkPointers,
  useDeletePointer,
  useLocations,
  usePointers,
  useSavePointer,
  type BulkResult,
  type Pointer,
  type PointerKind,
  type PointerOwner,
  type PointerStatus,
} from "@/api/data";
import { Badge, Button, EmptyState, ErrorBox, Input, Menu, Modal, PageSpinner, Select, Table, Textarea, TimeAgo, type BadgeTone, type Column } from "@/components";
import { openReportIssue } from "@/layout/reportIssue";
import { AnnotationFormModal } from "./AnnotationsPanel";

const STATUS_TONE: Record<PointerStatus, BadgeTone> = { unknown: "neutral", ok: "ok", missing: "danger", changed: "warn", no_access: "warn" };

export function PointerStatusBadge({ status }: { status: PointerStatus }) {
  return <Badge tone={STATUS_TONE[status] ?? "neutral"}>{POINTER_STATUS_LABELS[status] ?? status}</Badge>;
}

/** Small summary like "3 OK · 1 missing" from status counts. */
export function PointerStatusSummary({ counts }: { counts: Partial<Record<PointerStatus, number>> }) {
  const entries = POINTER_STATUSES.filter((s) => (counts[s] ?? 0) > 0);
  if (!entries.length) return <span className="text-muted">No pointers</span>;
  return (
    <span className="inline-flex flex-wrap gap-1">
      {entries.map((s) => (
        <Badge key={s} tone={STATUS_TONE[s]}>
          {counts[s]} {POINTER_STATUS_LABELS[s].toLowerCase()}
        </Badge>
      ))}
    </span>
  );
}

function CopyButton({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      title="Copy the full path"
      aria-label="Copy the full path"
      className="shrink-0 rounded p-1 text-muted hover:bg-subtle hover:text-fg"
      onClick={(e) => {
        e.stopPropagation();
        navigator.clipboard?.writeText(text).then(
          () => {
            setDone(true);
            setTimeout(() => setDone(false), 1200);
          },
          () => undefined,
        );
      }}
    >
      {done ? <Check size={13} /> : <Copy size={13} />}
    </button>
  );
}

/**
 * Pointers of a dataset or a run: where the data is (location + path), kind, size and the last
 * check status. Editors can add one, paste many, edit, annotate and remove.
 */
export function PointersPanel({ projectSlug, ownerType, ownerId }: { projectSlug: string; ownerType: PointerOwner; ownerId: string }) {
  const canWrite = useCanWrite(projectSlug);
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const { data, isLoading, error } = usePointers(projectSlug, { owner_type: ownerType, owner_id: ownerId, status, q });
  const del = useDeletePointer(projectSlug);
  const [editing, setEditing] = useState<Pointer | null>(null);
  const [adding, setAdding] = useState(false);
  const [bulk, setBulk] = useState(false);
  const [annotating, setAnnotating] = useState<Pointer | null>(null);
  const items = data?.items ?? [];
  const filtered = !!status || !!q;

  const columns: Column<Pointer>[] = [
    {
      key: "path",
      header: "Path",
      render: (p) => (
        <div className="min-w-0">
          <div className="flex items-center gap-1">
            <code className="min-w-0 font-mono text-xs break-all" title={p.full_path}>
              {p.path}
            </code>
            <CopyButton text={p.full_path} />
          </div>
          <p className="mt-0.5 text-xs text-muted">
            {p.location ? (
              <>
                in <span className="font-medium text-fg">{p.location.name}</span>
              </>
            ) : (
              "no location"
            )}
            <span className="md:hidden">
              {" · "}
              {p.kind}
              {p.size_bytes != null && ` · ${formatBytes(p.size_bytes)}`}
            </span>
          </p>
          {p.note && <p className="mt-0.5 text-xs text-muted">{p.note}</p>}
        </div>
      ),
    },
    { key: "kind", header: "Kind", hideOnMobile: true, render: (p) => <Badge>{p.kind}</Badge> },
    { key: "size", header: "Size", hideOnMobile: true, className: "whitespace-nowrap", render: (p) => (p.size_bytes != null ? formatBytes(p.size_bytes) : <span className="text-muted">—</span>) },
    {
      key: "status",
      header: "Status",
      render: (p) => (
        <div className="space-y-0.5">
          <PointerStatusBadge status={p.status} />
          <div className="text-xs whitespace-nowrap text-muted">{p.last_checked_at ? <TimeAgo date={p.last_checked_at} /> : "never checked"}</div>
        </div>
      ),
    },
  ];
  if (canWrite)
    columns.push({
      key: "actions",
      header: <span className="sr-only">Actions</span>,
      className: "w-8",
      render: (p) => (
        <Menu
          label="Pointer actions"
          trigger={<MoreHorizontal size={16} className="text-muted" />}
          items={[
            { label: "Edit", icon: <Pencil size={14} />, onClick: () => setEditing(p) },
            { label: "Annotate", icon: <StickyNote size={14} />, onClick: () => setAnnotating(p) },
            { label: "Report an issue", icon: <Bug size={14} />, onClick: () => openReportIssue({ affects: [{ type: "pointer", id: p.id, title: p.path }] }) },
            { divider: true },
            { label: "Remove", icon: <Trash size={14} />, danger: true, onClick: () => window.confirm(`Remove the pointer ${p.path}? The data itself is not touched.`) && del.mutate(p.id) },
          ]}
        />
      ),
    });

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="min-w-40 flex-1 sm:max-w-xs">
          <Input aria-label="Filter by path" placeholder="Filter by path…" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <div className="w-36">
          <Select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)} placeholder="Any status" options={POINTER_STATUSES.map((s) => ({ value: s, label: POINTER_STATUS_LABELS[s] }))} />
        </div>
        {canWrite && (
          <div className="ml-auto flex gap-2">
            <Button size="sm" icon={<Upload size={14} />} onClick={() => setBulk(true)}>
              Paste many
            </Button>
            <Button size="sm" variant="primary" icon={<Plus size={14} />} onClick={() => setAdding(true)}>
              Add pointer
            </Button>
          </div>
        )}
      </div>
      {error ? (
        <ErrorBox error={error} />
      ) : isLoading ? (
        <PageSpinner />
      ) : (
        <Table
          columns={columns}
          rows={items}
          rowKey={(p) => p.id}
          empty={
            <EmptyState
              icon={<FileStack />}
              title={filtered ? "No pointers match" : "No pointers yet"}
              action={
                !filtered && canWrite ? (
                  <Button variant="primary" icon={<Plus size={14} />} onClick={() => setAdding(true)}>
                    Add pointer
                  </Button>
                ) : undefined
              }
            >
              {filtered ? "Try another filter." : "A pointer says where a file or folder is. The data stays where it is; Cairn keeps only the path."}
            </EmptyState>
          }
        />
      )}
      {del.error && <ErrorBox error={del.error} />}
      {data && data.total > items.length && <p className="text-xs text-muted">Showing {items.length} of {data.total} pointers.</p>}
      <PointerFormModal open={adding || !!editing} onClose={() => (setAdding(false), setEditing(null))} projectSlug={projectSlug} ownerType={ownerType} ownerId={ownerId} pointer={editing} />
      <BulkPointersModal open={bulk} onClose={() => setBulk(false)} projectSlug={projectSlug} ownerType={ownerType} ownerId={ownerId} />
      <AnnotationFormModal open={!!annotating} onClose={() => setAnnotating(null)} projectSlug={projectSlug} targetType="pointer" targetId={annotating?.id ?? ""} />
    </div>
  );
}

function LocationSelect({ projectSlug, value, onChange }: { projectSlug: string; value: string; onChange: (v: string) => void }) {
  const { data } = useLocations(projectSlug);
  const locs = data?.items ?? [];
  return (
    <Select
      label="Location"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      placeholder="No location (full path or URL)"
      options={locs.map((l) => ({ value: l.id, label: `${l.name}${l.root ? ` — ${l.root}` : ""}` }))}
      hint={
        locs.length === 0 ? (
          <>
            No locations yet. <Link className="text-accent hover:underline" to={`/p/${projectSlug}/locations`}>Add one</Link> to keep paths short.
          </>
        ) : (
          "The path is relative to the location root."
        )
      }
    />
  );
}

function PointerFormModal({
  open,
  onClose,
  projectSlug,
  ownerType,
  ownerId,
  pointer,
}: {
  open: boolean;
  onClose: () => void;
  projectSlug: string;
  ownerType: PointerOwner;
  ownerId: string;
  pointer: Pointer | null;
}) {
  const save = useSavePointer(projectSlug);
  const [locationId, setLocationId] = useState("");
  const [path, setPath] = useState("");
  const [kind, setKind] = useState<PointerKind>("file");
  const [size, setSize] = useState("");
  const [checksum, setChecksum] = useState("");
  const [status, setStatus] = useState<PointerStatus>("unknown");
  const [note, setNote] = useState("");
  const [meta, setMeta] = useState("");
  const [metaError, setMetaError] = useState("");

  useEffect(() => {
    if (!open) return;
    setLocationId(pointer?.location_id ?? "");
    setPath(pointer?.path ?? "");
    setKind(pointer?.kind ?? "file");
    setSize(pointer?.size_bytes != null ? String(pointer.size_bytes) : "");
    setChecksum(pointer?.checksum ?? "");
    setStatus(pointer?.status ?? "unknown");
    setNote(pointer?.note ?? "");
    setMeta(pointer && Object.keys(pointer.meta).length ? JSON.stringify(pointer.meta, null, 2) : "");
    setMetaError("");
    save.reset();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, pointer?.id]);

  const submit = () => {
    let metaObj: Record<string, unknown> = {};
    if (meta.trim()) {
      try {
        const parsed = JSON.parse(meta);
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error();
        metaObj = parsed;
      } catch {
        setMetaError("Metadata must be a JSON object, like {\"shape\": [365, 100, 100]}");
        return;
      }
    }
    setMetaError("");
    const sizeNum = size.trim() ? Number(size) : null;
    const body = {
      location_id: locationId || null,
      path: path.trim(),
      kind,
      size_bytes: sizeNum !== null && Number.isFinite(sizeNum) ? Math.max(0, Math.round(sizeNum)) : null,
      checksum: checksum.trim(),
      status,
      note,
      meta: metaObj,
    };
    save.mutate(pointer ? { id: pointer.id, body } : { body: { owner_type: ownerType, owner_id: ownerId, ...body } }, { onSuccess: onClose });
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      size="lg"
      title={pointer ? "Edit pointer" : "Add a pointer"}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" onClick={submit} loading={save.isPending} disabled={!path.trim()}>
            {pointer ? "Save" : "Add pointer"}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <LocationSelect projectSlug={projectSlug} value={locationId} onChange={setLocationId} />
        <Input label="Path" required value={path} onChange={(e) => setPath(e.target.value)} placeholder="e.g. era5/2001.nc or ${DATA_ROOT}/era5" className="font-mono" />
        <div className="grid gap-3 sm:grid-cols-3">
          <Select label="Kind" value={kind} onChange={(e) => setKind(e.target.value as PointerKind)} options={[...POINTER_KINDS]} />
          <Input label="Size (bytes)" inputMode="numeric" value={size} onChange={(e) => setSize(e.target.value.replace(/[^0-9]/g, ""))} hint={size ? formatBytes(Number(size)) : "Optional"} />
          <Select label="Status" value={status} onChange={(e) => setStatus(e.target.value as PointerStatus)} options={POINTER_STATUSES.map((s) => ({ value: s, label: POINTER_STATUS_LABELS[s] }))} />
        </div>
        <Input label="Checksum" value={checksum} onChange={(e) => setChecksum(e.target.value)} placeholder="e.g. sha256:…" className="font-mono" hint="Optional" />
        <Textarea label="Note" rows={2} value={note} onChange={(e) => setNote(e.target.value)} />
        <Textarea label="Metadata (JSON)" rows={4} value={meta} onChange={(e) => setMeta(e.target.value)} className="font-mono text-xs" error={metaError} hint="Optional: variables, shape, units, time range, CRS… The checker fills this for you." />
        {save.error && <ErrorBox error={save.error} />}
      </div>
    </Modal>
  );
}

function BulkPointersModal({ open, onClose, projectSlug, ownerType, ownerId }: { open: boolean; onClose: () => void; projectSlug: string; ownerType: PointerOwner; ownerId: string }) {
  const bulk = useBulkPointers(projectSlug);
  const [locationId, setLocationId] = useState("");
  const [lines, setLines] = useState("");
  const [kind, setKind] = useState<PointerKind>("file");
  const [result, setResult] = useState<BulkResult | null>(null);

  useEffect(() => {
    if (open) {
      setResult(null);
      bulk.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const count = lines.split("\n").filter((l) => l.trim() && !l.trim().startsWith("#")).length;
  const submit = () =>
    bulk.mutate(
      { owner_type: ownerType, owner_id: ownerId, location_id: locationId || null, lines, default_kind: kind },
      {
        onSuccess: (r) => {
          setResult(r);
          if (r.errors.length === 0) setLines("");
        },
      },
    );

  return (
    <Modal
      open={open}
      onClose={onClose}
      size="lg"
      title="Paste many pointers"
      footer={
        result ? (
          <>
            <Button variant="ghost" onClick={() => setResult(null)}>
              Paste more
            </Button>
            <Button variant="primary" onClick={onClose}>
              Done
            </Button>
          </>
        ) : (
          <>
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button variant="primary" onClick={submit} loading={bulk.isPending} disabled={count === 0}>
              Add {count || ""} pointer{count === 1 ? "" : "s"}
            </Button>
          </>
        )
      }
    >
      {result ? (
        <div className="space-y-3 text-sm">
          <p>
            <span className="font-medium text-ok">Added {result.created.length}</span>
            {result.skipped.length > 0 && <span className="text-muted"> · {result.skipped.length} already there (skipped)</span>}
            {result.errors.length > 0 && <span className="text-danger"> · {result.errors.length} with errors</span>}
          </p>
          {result.errors.length > 0 && (
            <ul className="space-y-1 rounded-md border border-danger/30 bg-danger-soft p-3 text-xs text-danger">
              {result.errors.map((e) => (
                <li key={e.line}>
                  Line {e.line}: <code className="font-mono">{e.text}</code> — {e.error}
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : (
        <div className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <LocationSelect projectSlug={projectSlug} value={locationId} onChange={setLocationId} />
            <Select label="Default kind" value={kind} onChange={(e) => setKind(e.target.value as PointerKind)} options={[...POINTER_KINDS]} hint="Used when a line has no kind." />
          </div>
          <Textarea
            label="One pointer per line"
            rows={10}
            value={lines}
            onChange={(e) => setLines(e.target.value)}
            className="font-mono text-xs"
            placeholder={"era5/t2m_2001.nc netcdf\nera5/t2m_2002.nc [netcdf]\nstations/meta.parquet parquet\ntiles/"}
            hint={`Format: path [kind]. Kinds: ${POINTER_KINDS.join(", ")}. Lines starting with # are skipped. Paths that already exist are skipped.`}
          />
          {bulk.error && <ErrorBox error={bulk.error} />}
        </div>
      )}
    </Modal>
  );
}
