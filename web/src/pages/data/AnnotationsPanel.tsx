import { Calendar, Columns3, Globe, List, MoreHorizontal, Pencil, Plus, StickyNote, Trash } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { useCanWrite } from "@/api/core";
import { useAnnotations, useDeleteAnnotation, useSaveAnnotation, type Annotation, type AnnotationTarget, type Selector } from "@/api/data";
import { ActorBadge, Badge, Button, EmptyState, ErrorBox, Input, Markdown, Menu, Modal, PageSpinner, Tabs, Textarea, TimeAgo } from "@/components";

// ---------------------------------------------------------------- selector display

function shortList(items: (string | number)[], n = 6): string {
  const head = items.slice(0, n).join(", ");
  return items.length > n ? `${head} (+${items.length - n} more)` : head;
}

function Chip({ icon, children }: { icon: ReactNode; children: ReactNode }) {
  return (
    <span className="inline-flex max-w-full items-center gap-1 rounded-md border border-line bg-subtle px-1.5 py-0.5 text-xs text-fg">
      <span className="shrink-0 text-muted">{icon}</span>
      <span className="min-w-0 truncate">{children}</span>
    </span>
  );
}

/** Human view of a selector: which samples / region / time / columns the annotation is about. */
export function SelectorSummary({ selector }: { selector: Selector }) {
  const chips: ReactNode[] = [];
  if (Array.isArray(selector.samples)) chips.push(<Chip key="s" icon={<List size={12} />}>{`${selector.samples.length} sample${selector.samples.length === 1 ? "" : "s"}: ${shortList(selector.samples)}`}</Chip>);
  const bbox = selector.region?.bbox;
  if (Array.isArray(bbox) && bbox.length === 4) chips.push(<Chip key="r" icon={<Globe size={12} />}>{`W ${bbox[0]} · S ${bbox[1]} · E ${bbox[2]} · N ${bbox[3]}`}</Chip>);
  else if (selector.region) chips.push(<Chip key="r" icon={<Globe size={12} />}>region</Chip>);
  if (Array.isArray(selector.time)) chips.push(<Chip key="t" icon={<Calendar size={12} />}>{`${selector.time[0] || "start"} → ${selector.time[1] || "end"}`}</Chip>);
  if (typeof selector.column === "string") chips.push(<Chip key="c" icon={<Columns3 size={12} />}>{`column ${selector.column}`}</Chip>);
  if (Array.isArray(selector.columns)) chips.push(<Chip key="cs" icon={<Columns3 size={12} />}>{`columns ${shortList(selector.columns)}`}</Chip>);
  const known = new Set(["samples", "region", "time", "column", "columns"]);
  const other = Object.keys(selector).filter((k) => !known.has(k));
  if (other.length) chips.push(<Chip key="o" icon="{}">{other.join(", ")}</Chip>);
  if (!chips.length) return <span className="text-xs text-muted">The whole thing</span>;
  return <span className="flex flex-wrap gap-1">{chips}</span>;
}

// ---------------------------------------------------------------- selector editor

type Mode = "whole" | "samples" | "region" | "column" | "json";

function modeOf(sel: Selector): Mode {
  const keys = Object.keys(sel);
  if (keys.length === 0) return "whole";
  if (keys.every((k) => k === "samples")) return "samples";
  if (keys.every((k) => k === "region" || k === "time")) {
    const r = sel.region;
    if (!r || (Object.keys(r).every((k) => k === "bbox") && (!r.bbox || r.bbox.length === 4))) return "region";
  }
  if (keys.every((k) => k === "column" || k === "columns")) return "column";
  return "json";
}

const splitList = (s: string) =>
  s
    .split(/[\n,]+/)
    .map((x) => x.trim())
    .filter(Boolean);

type Draft = { samples: string; w: string; s: string; e: string; n: string; from: string; to: string; columns: string; json: string };

function draftOf(sel: Selector): Draft {
  const bbox = sel.region?.bbox ?? [];
  const cols = Array.isArray(sel.columns) ? sel.columns : typeof sel.column === "string" ? [sel.column] : [];
  return {
    samples: (sel.samples ?? []).join("\n"),
    w: bbox[0]?.toString() ?? "",
    s: bbox[1]?.toString() ?? "",
    e: bbox[2]?.toString() ?? "",
    n: bbox[3]?.toString() ?? "",
    from: sel.time?.[0] ?? "",
    to: sel.time?.[1] ?? "",
    columns: cols.join(", "),
    json: JSON.stringify(sel, null, 2),
  };
}

/** Build the selector from the form. Returns [selector, error]. */
function buildSelector(mode: Mode, d: Draft): [Selector | null, string] {
  switch (mode) {
    case "whole":
      return [{}, ""];
    case "samples": {
      const items = splitList(d.samples);
      return items.length ? [{ samples: items }, ""] : [null, "List at least one sample id."];
    }
    case "region": {
      const sel: Selector = {};
      const raw = [d.w, d.s, d.e, d.n];
      if (raw.some((x) => x.trim())) {
        const nums = raw.map((x) => Number(x));
        if (raw.some((x) => !x.trim()) || nums.some((x) => !Number.isFinite(x))) return [null, "Give all four numbers of the box: west, south, east, north."];
        if (nums[0] > nums[2] || nums[1] > nums[3]) return [null, "West must be smaller than east, and south smaller than north."];
        sel.region = { bbox: nums as [number, number, number, number] };
      }
      if (d.from.trim() || d.to.trim()) {
        if (d.from && d.to && d.from > d.to) return [null, "The start of the time range must be before the end."];
        sel.time = [d.from.trim() || null, d.to.trim() || null];
      }
      return Object.keys(sel).length ? [sel, ""] : [null, "Give a box, a time range, or both."];
    }
    case "column": {
      const cols = splitList(d.columns);
      if (!cols.length) return [null, "Give at least one column name."];
      return [cols.length === 1 ? { column: cols[0] } : { columns: cols }, ""];
    }
    case "json":
      try {
        const v = JSON.parse(d.json || "{}");
        if (!v || typeof v !== "object" || Array.isArray(v)) return [null, "The selector must be a JSON object."];
        return [v as Selector, ""];
      } catch {
        return [null, "This is not valid JSON."];
      }
  }
}

const MODES: { id: Mode; label: string }[] = [
  { id: "whole", label: "Whole thing" },
  { id: "samples", label: "Samples" },
  { id: "region", label: "Region & time" },
  { id: "column", label: "Columns" },
  { id: "json", label: "JSON" },
];

/** Add or edit an annotation on a dataset, pointer or run. */
export function AnnotationFormModal({
  open,
  onClose,
  projectSlug,
  targetType,
  targetId,
  annotation,
}: {
  open: boolean;
  onClose: () => void;
  projectSlug: string;
  targetType: AnnotationTarget;
  targetId: string;
  annotation?: Annotation | null;
}) {
  const save = useSaveAnnotation(projectSlug);
  const [mode, setMode] = useState<Mode>("samples");
  const [draft, setDraft] = useState<Draft>(draftOf({}));
  const [label, setLabel] = useState("");
  const [body, setBody] = useState("");
  const [err, setErr] = useState("");

  useEffect(() => {
    if (!open) return;
    const sel = annotation?.selector ?? {};
    setMode(annotation ? modeOf(sel) : "samples");
    setDraft(draftOf(sel));
    setLabel(annotation?.label ?? "");
    setBody(annotation?.body ?? "");
    setErr("");
    save.reset();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, annotation?.id]);

  const set = (k: keyof Draft) => (e: { target: { value: string } }) => setDraft((d) => ({ ...d, [k]: e.target.value }));
  const switchMode = (m: string) => {
    // keep the JSON view in sync with the friendly form
    if (m === "json") {
      const [sel] = buildSelector(mode, draft);
      if (sel) setDraft((d) => ({ ...d, json: JSON.stringify(sel, null, 2) }));
    }
    setErr("");
    setMode(m as Mode);
  };

  const submit = () => {
    const [selector, error] = buildSelector(mode, draft);
    if (!selector) return setErr(error);
    if (!label.trim() && !body.trim()) return setErr("Give a label or a note.");
    setErr("");
    const fields = { selector, label: label.trim(), body };
    save.mutate(annotation ? { id: annotation.id, body: fields } : { body: { target_type: targetType, target_id: targetId, ...fields } }, { onSuccess: onClose });
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      size="lg"
      title={annotation ? "Edit annotation" : `Annotate this ${targetType}`}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" onClick={submit} loading={save.isPending}>
            {annotation ? "Save" : "Add annotation"}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <Input label="Label" value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. Broken sensors, Cloud gap, Bad column" />
        <div>
          <p className="mb-1.5 text-sm font-medium">Which part?</p>
          <Tabs tabs={MODES} value={mode} onChange={switchMode} />
          <div className="pt-3">
            {mode === "whole" && <p className="text-sm text-muted">The note is about the whole {targetType}.</p>}
            {mode === "samples" && <Textarea rows={5} value={draft.samples} onChange={set("samples")} className="font-mono text-xs" placeholder={"station-017\nstation-042"} hint="Sample, station or file ids. One per line, or separated by commas." aria-label="Sample ids" />}
            {mode === "region" && (
              <div className="space-y-3">
                <div>
                  <p className="mb-1 text-xs text-muted">Bounding box (in the data's coordinates, e.g. degrees)</p>
                  <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                    <Input label="West" inputMode="decimal" value={draft.w} onChange={set("w")} />
                    <Input label="South" inputMode="decimal" value={draft.s} onChange={set("s")} />
                    <Input label="East" inputMode="decimal" value={draft.e} onChange={set("e")} />
                    <Input label="North" inputMode="decimal" value={draft.n} onChange={set("n")} />
                  </div>
                </div>
                <div className="grid gap-2 sm:grid-cols-2">
                  <Input label="From" value={draft.from} onChange={set("from")} placeholder="2019-01-01" hint="Date or date-time. Leave empty for an open start." />
                  <Input label="To" value={draft.to} onChange={set("to")} placeholder="2019-03-31" hint="Leave empty for an open end." />
                </div>
              </div>
            )}
            {mode === "column" && <Input value={draft.columns} onChange={set("columns")} placeholder="e.g. pp, t2m" hint="One column, or several separated by commas." aria-label="Columns" className="font-mono" />}
            {mode === "json" && <Textarea rows={6} value={draft.json} onChange={set("json")} className="font-mono text-xs" hint='Any JSON object, e.g. {"region": {"bbox": [5.9, 45.8, 10.5, 47.8]}, "time": ["2019-01-01", null]}' aria-label="Selector JSON" />}
          </div>
        </div>
        <Textarea label="Note" rows={4} value={body} onChange={(e) => setBody(e.target.value)} placeholder="What is special about this part? Markdown works." />
        {err && <ErrorBox error={err} />}
        {save.error && <ErrorBox error={save.error} />}
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------- panel

/**
 * Annotations on a dataset, pointer or run. With includePointers, a dataset or run also shows the
 * annotations on its pointers.
 */
export function AnnotationsPanel({ projectSlug, targetType, targetId, includePointers = false }: { projectSlug: string; targetType: AnnotationTarget; targetId: string; includePointers?: boolean }) {
  const canWrite = useCanWrite(projectSlug);
  const { data, isLoading, error } = useAnnotations(projectSlug, { target_type: targetType, target_id: targetId, include_pointers: includePointers || undefined });
  const del = useDeleteAnnotation(projectSlug);
  const [editing, setEditing] = useState<Annotation | null>(null);
  const [adding, setAdding] = useState(false);
  const items = data?.items ?? [];

  if (error) return <ErrorBox error={error} />;
  if (isLoading) return <PageSpinner />;
  return (
    <div className="space-y-3">
      {canWrite && items.length > 0 && (
        <div className="flex justify-end">
          <Button size="sm" variant="primary" icon={<Plus size={14} />} onClick={() => setAdding(true)}>
            Add annotation
          </Button>
        </div>
      )}
      {items.length === 0 ? (
        <EmptyState
          icon={<StickyNote />}
          title="No annotations yet"
          action={
            canWrite ? (
              <Button variant="primary" icon={<Plus size={14} />} onClick={() => setAdding(true)}>
                Add annotation
              </Button>
            ) : undefined
          }
        >
          Annotations are notes on a part of the data: some samples, a region and time range, or a column.
        </EmptyState>
      ) : (
        <ul className="space-y-3">
          {items.map((a) => (
            <li key={a.id} id={`annotation-${a.id}`} className="rounded-lg border border-line bg-surface p-3 sm:p-4">
              <div className="flex items-start gap-2">
                <div className="min-w-0 flex-1 space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2">
                    {a.label && <span className="font-medium">{a.label}</span>}
                    {a.target_type !== targetType && a.target && (
                      <Badge tone="info">
                        on {a.target_type}{" "}
                        <Link to={a.target.url} className="ml-1 max-w-48 truncate font-mono hover:underline">
                          {a.target.title}
                        </Link>
                      </Badge>
                    )}
                  </div>
                  <SelectorSummary selector={a.selector} />
                </div>
                {canWrite && (
                  <Menu
                    label="Annotation actions"
                    trigger={<MoreHorizontal size={16} className="text-muted" />}
                    items={[
                      { label: "Edit", icon: <Pencil size={14} />, onClick: () => setEditing(a) },
                      { label: "Remove", icon: <Trash size={14} />, danger: true, onClick: () => window.confirm("Remove this annotation?") && del.mutate(a.id) },
                    ]}
                  />
                )}
              </div>
              {a.body && (
                <div className="mt-2">
                  <Markdown projectSlug={projectSlug} compact>
                    {a.body}
                  </Markdown>
                </div>
              )}
              <div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs text-muted">
                <ActorBadge actor={a.created_by} size="sm" /> · <TimeAgo date={a.created_at} />
              </div>
            </li>
          ))}
        </ul>
      )}
      {del.error && <ErrorBox error={del.error} />}
      <AnnotationFormModal open={adding || !!editing} onClose={() => (setAdding(false), setEditing(null))} projectSlug={projectSlug} targetType={editing?.target_type ?? targetType} targetId={editing?.target_id ?? targetId} annotation={editing} />
    </div>
  );
}
