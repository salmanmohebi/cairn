import { Check, Copy, KeyRound, MapPin, MoreHorizontal, Pencil, Plus, Trash, Variable } from "lucide-react";
import { useEffect, useState } from "react";
import { useCanWrite, useProjectSlug } from "@/api/core";
import { LOCATION_KIND_LABELS, LOCATION_KINDS, useDeleteLocation, useLocations, useSaveLocation, type Location, type LocationKind } from "@/api/data";
import { ActorBadge, Badge, Button, EmptyState, ErrorBox, Input, Markdown, Menu, Modal, PageHeader, PageSpinner, Select, Textarea, TimeAgo } from "@/components";

function CopyText({ text, label }: { text: string; label: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={() =>
        navigator.clipboard?.writeText(text).then(
          () => {
            setDone(true);
            setTimeout(() => setDone(false), 1200);
          },
          () => undefined,
        )
      }
      className="shrink-0 rounded p-1 text-muted hover:bg-subtle hover:text-fg"
    >
      {done ? <Check size={13} /> : <Copy size={13} />}
    </button>
  );
}

function LocationCard({ loc, slug, canWrite, onEdit, onDelete }: { loc: Location; slug: string; canWrite: boolean; onEdit: () => void; onDelete: () => void }) {
  return (
    <li className="flex flex-col rounded-lg border border-line bg-surface p-4 shadow-xs">
      <div className="flex items-start gap-2">
        <MapPin size={18} className="mt-0.5 shrink-0 text-accent" aria-hidden />
        <div className="min-w-0 flex-1">
          <h3 className="font-medium break-words">{loc.name}</h3>
          <p className="text-xs text-muted">
            {LOCATION_KIND_LABELS[loc.kind] ?? loc.kind} · used {loc.pointer_count} {loc.pointer_count === 1 ? "time" : "times"}
          </p>
        </div>
        {canWrite && (
          <Menu
            label="Location actions"
            trigger={<MoreHorizontal size={16} className="text-muted" />}
            items={[
              { label: "Edit", icon: <Pencil size={14} />, onClick: onEdit },
              { label: "Remove", icon: <Trash size={14} />, danger: true, onClick: onDelete },
            ]}
          />
        )}
      </div>
      <dl className="mt-3 space-y-2 text-sm">
        <div>
          <dt className="text-xs text-muted">Root</dt>
          <dd className="flex items-center gap-1">
            {loc.root ? (
              <>
                <code className="min-w-0 rounded bg-subtle px-1.5 py-0.5 font-mono text-xs break-all">{loc.root}</code>
                <CopyText text={loc.root} label="Copy the root path" />
              </>
            ) : (
              <span className="text-muted">not set</span>
            )}
          </dd>
        </div>
        {loc.env_var && (
          <div>
            <dt className="flex items-center gap-1 text-xs text-muted">
              <Variable size={12} aria-hidden /> Environment variable
            </dt>
            <dd className="flex items-center gap-1">
              <code className="rounded bg-subtle px-1.5 py-0.5 font-mono text-xs break-all">{"${" + loc.env_var + "}"}</code>
              {loc.root && <CopyText text={`export ${loc.env_var}=${loc.root}`} label="Copy an export command" />}
            </dd>
          </div>
        )}
        {loc.access_note && (
          <div>
            <dt className="flex items-center gap-1 text-xs text-muted">
              <KeyRound size={12} aria-hidden /> How to get access
            </dt>
            <dd>
              <Markdown projectSlug={slug} compact>
                {loc.access_note}
              </Markdown>
            </dd>
          </div>
        )}
      </dl>
      <p className="mt-auto flex flex-wrap items-center gap-1 pt-3 text-xs text-muted">
        Added by <ActorBadge actor={loc.created_by} size="sm" showAvatar={false} /> <TimeAgo date={loc.created_at} />
      </p>
    </li>
  );
}

function LocationFormModal({ open, onClose, slug, location }: { open: boolean; onClose: () => void; slug: string; location: Location | null }) {
  const save = useSaveLocation(slug);
  const [name, setName] = useState("");
  const [kind, setKind] = useState<LocationKind>("hpc");
  const [root, setRoot] = useState("");
  const [envVar, setEnvVar] = useState("");
  const [note, setNote] = useState("");
  useEffect(() => {
    if (!open) return;
    setName(location?.name ?? "");
    setKind(location?.kind ?? "hpc");
    setRoot(location?.root ?? "");
    setEnvVar(location?.env_var ?? "");
    setNote(location?.access_note ?? "");
    save.reset();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, location?.id]);

  const submit = () => {
    if (!name.trim()) return;
    save.mutate({ id: location?.id, name: name.trim(), kind, root: root.trim(), env_var: envVar.trim(), access_note: note }, { onSuccess: onClose });
  };
  return (
    <Modal
      open={open}
      onClose={onClose}
      title={location ? "Edit location" : "Add a location"}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" onClick={submit} loading={save.isPending} disabled={!name.trim()}>
            {location ? "Save" : "Add location"}
          </Button>
        </>
      }
    >
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <div className="grid gap-3 sm:grid-cols-[3fr_2fr]">
          <Input label="Name" required value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. cluster-project-store" hint="Short and unique in this project." />
          <Select label="Kind" value={kind} onChange={(e) => setKind(e.target.value as LocationKind)} options={LOCATION_KINDS.map((k) => ({ value: k, label: LOCATION_KIND_LABELS[k] }))} />
        </div>
        <Input label="Root" value={root} onChange={(e) => setRoot(e.target.value)} placeholder="/store/project/data or s3://bucket/prefix" className="font-mono" hint="Data paths in this location are relative to this." />
        <Input
          label="Environment variable"
          value={envVar}
          onChange={(e) => setEnvVar(e.target.value.toUpperCase().replace(/[^A-Z0-9_]/g, "_"))}
          placeholder="e.g. PROJECT_DATA_ROOT"
          className="font-mono"
          hint="Optional. Code and the checker can use it instead of the root, so paths work on every machine."
        />
        <Textarea label="How to get access" rows={3} value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Ask the PI to add you to the project group." />
        {save.error && <ErrorBox error={save.error} />}
        <button type="submit" className="hidden" />
      </form>
    </Modal>
  );
}

export default function LocationsPage() {
  const slug = useProjectSlug();
  const canWrite = useCanWrite(slug);
  const [kind, setKind] = useState("");
  const { data, isLoading, error } = useLocations(slug, { kind });
  const del = useDeleteLocation(slug);
  const [editing, setEditing] = useState<Location | null>(null);
  const [adding, setAdding] = useState(false);
  const items = data?.items ?? [];

  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="Data locations"
        breadcrumbs={[{ label: "Data", to: `/p/${slug}/datasets` }, { label: "Data locations" }]}
        description="Named places where data lives: clusters, buckets, shares, Hugging Face. “Where the data lives” on a dataset uses a location root plus a short path, so a move means one change here."
        actions={
          canWrite && (
            <Button variant="primary" icon={<Plus size={15} />} onClick={() => setAdding(true)}>
              Add location
            </Button>
          )
        }
      />
      {(items.length > 0 || kind) && (
        <div className="mb-4 w-48">
          <Select aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value)} placeholder="Any kind" options={LOCATION_KINDS.map((k) => ({ value: k, label: LOCATION_KIND_LABELS[k] }))} />
        </div>
      )}
      {error ? (
        <ErrorBox error={error} />
      ) : isLoading ? (
        <PageSpinner />
      ) : items.length === 0 ? (
        <EmptyState
          icon={<MapPin />}
          title={kind ? "No data locations of this kind" : "No data locations yet"}
          action={
            !kind && canWrite ? (
              <Button variant="primary" icon={<Plus size={15} />} onClick={() => setAdding(true)}>
                Add the first location
              </Button>
            ) : undefined
          }
        >
          A location is where data lives, like a cluster folder or a bucket. Add its root path, an environment variable, and how people get access.
        </EmptyState>
      ) : (
        <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {items.map((loc) => (
            <LocationCard
              key={loc.id}
              loc={loc}
              slug={slug}
              canWrite={canWrite}
              onEdit={() => setEditing(loc)}
              onDelete={() =>
                window.confirm(
                  loc.pointer_count
                    ? `Remove "${loc.name}"? Its ${loc.pointer_count} data paths keep their paths but lose the location.`
                    : `Remove "${loc.name}"?`,
                ) && del.mutate(loc.id)
              }
            />
          ))}
        </ul>
      )}
      {del.error && <ErrorBox error={del.error} className="mt-3" />}
      {items.some((l) => l.kind === "hpc" || l.kind === "share") && (
        <p className="mt-4 text-xs text-muted">
          Tip: run <Badge>cairn check</Badge> on a machine that can see the data to check where every dataset lives and record its size and status.
        </p>
      )}
      <LocationFormModal open={adding || !!editing} onClose={() => (setAdding(false), setEditing(null))} slug={slug} location={editing} />
    </div>
  );
}
