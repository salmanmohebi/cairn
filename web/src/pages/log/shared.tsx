/**
 * Small pieces shared by the log pages (module B): entity ref picker, JSON viewer, duration,
 * and the "Log a step" form.
 */
import { useQuery } from "@tanstack/react-query";
import clsx from "clsx";
import { ChevronDown, ChevronRight, Copy, Plus, Search, X } from "lucide-react";
import { useEffect, useId, useMemo, useState, type ReactNode } from "react";
import { useNavigate } from "react-router";
import { api, errorMessage } from "@/api/client";
import { ENTITY_TYPES, STAGES, type EntityInfo, type EntityType, type Page, type SearchHit, type Stage } from "@/api/core";
import { STEP_STATUSES, useLogStep, type RefInput, type StepStatus } from "@/api/log";
import { Button, ErrorBox, Field, Input, Modal, Select, Textarea, typeLabel } from "@/components";
import { SimilarItems } from "@/components/SimilarItems";

// ---------------------------------------------------------------- formatting

/** Where a step came from, in words, or null when the actor already says it (an agent's steps
 * show "agent (for person)"; steps made in the web need no note). */
export function sourceNote(source: string | null | undefined): string | null {
  if (source === "cli") return "from the command line";
  if (source && !["web", "mcp"].includes(source)) return `from ${source}`;
  return null;
}

export function formatDuration(s: number | null | undefined): string {
  if (s === null || s === undefined) return "";
  if (s < 1) return "<1s";
  if (s < 60) return `${Math.round(s)}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ${Math.round(s % 60)}s`;
  const h = Math.floor(m / 60);
  if (h < 48) return `${h}h ${m % 60}m`;
  return `${Math.floor(h / 24)}d ${h % 24}h`;
}

export function formatValue(v: unknown): string {
  if (v === null || v === undefined) return "—";
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : Number(v.toPrecision(5)).toString();
  if (typeof v === "string") return v;
  if (typeof v === "boolean") return v ? "true" : "false";
  return JSON.stringify(v);
}

export function shortCommit(c: string): string {
  return c.length > 10 ? c.slice(0, 10) : c;
}

/** Labeled section used in the main column of entity pages. */
export function Section({ title, children, actions, className }: { title: ReactNode; children: ReactNode; actions?: ReactNode; className?: string }) {
  return (
    <section className={className}>
      <div className="mb-2 flex items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-muted">{title}</h2>
        {actions}
      </div>
      {children}
    </section>
  );
}

/** A command or code line with a copy button. */
export function CodeLine({ children }: { children: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="group relative">
      <pre tabIndex={0} role="region" aria-label="Command" className="overflow-x-auto rounded-md border border-line bg-subtle px-3 py-2 pr-10 font-mono text-xs leading-relaxed text-fg focus-visible:outline-2 focus-visible:outline-accent">{children}</pre>
      <button
        type="button"
        onClick={() => {
          navigator.clipboard?.writeText(children).then(() => {
            setCopied(true);
            window.setTimeout(() => setCopied(false), 1200);
          });
        }}
        className="absolute top-1.5 right-1.5 rounded p-1 text-muted hover:bg-surface hover:text-fg"
        aria-label="Copy"
        title={copied ? "Copied" : "Copy"}
      >
        <Copy size={13} />
      </button>
    </div>
  );
}

// ---------------------------------------------------------------- JSON viewer

function isObj(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function JsonNode({ name, value, depth, filter }: { name: string; value: unknown; depth: number; filter: string }) {
  const [open, setOpen] = useState(depth < 2);
  const nested = isObj(value) || Array.isArray(value);
  const entries = nested ? Object.entries(value as Record<string, unknown>) : [];
  const show = !filter || matches(name, value, filter);
  if (!show) return null;
  return (
    <div className="font-mono text-xs leading-6">
      <div className="flex min-w-0 items-start gap-1" style={{ paddingLeft: depth * 14 }}>
        {nested ? (
          <button type="button" onClick={() => setOpen(!open)} className="mt-1 shrink-0 text-muted hover:text-fg" aria-label={open ? "Collapse" : "Expand"}>
            {open || filter ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
          </button>
        ) : (
          <span className="w-3 shrink-0" />
        )}
        <span className="shrink-0 text-violet">{name}</span>
        <span className="text-muted">:</span>
        {nested ? (
          <span className="text-muted">{Array.isArray(value) ? `[${entries.length}]` : `{${entries.length}}`}</span>
        ) : (
          <span className={clsx("min-w-0 break-all", typeof value === "string" ? "text-ok" : typeof value === "number" ? "text-info" : "text-warn")}>
            {typeof value === "string" ? `"${value}"` : formatValue(value)}
          </span>
        )}
      </div>
      {nested && (open || !!filter) && entries.map(([k, v]) => <JsonNode key={k} name={k} value={v} depth={depth + 1} filter={filter} />)}
    </div>
  );
}

function matches(name: string, value: unknown, f: string): boolean {
  if (name.toLowerCase().includes(f)) return true;
  if (isObj(value) || Array.isArray(value)) return Object.entries(value as Record<string, unknown>).some(([k, v]) => matches(k, v, f));
  return formatValue(value).toLowerCase().includes(f);
}

/** Collapsible JSON tree with a filter box and a "raw" toggle. */
export function JsonView({ value, empty = "Nothing here yet." }: { value: Record<string, unknown> | null | undefined; empty?: string }) {
  const [filter, setFilter] = useState("");
  const [raw, setRaw] = useState(false);
  const entries = Object.entries(value ?? {});
  if (entries.length === 0) return <p className="text-sm text-muted">{empty}</p>;
  const text = JSON.stringify(value, null, 2);
  return (
    <div className="rounded-lg border border-line bg-surface">
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-2">
        <div className="relative min-w-0 flex-1">
          <Search size={13} className="pointer-events-none absolute top-1/2 left-2 -translate-y-1/2 text-muted" />
          <input
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder="Filter keys and values"
            className="h-7 w-full rounded border border-line bg-bg pr-2 pl-7 text-xs text-fg outline-none focus:border-accent"
          />
        </div>
        <Button size="sm" variant="ghost" onClick={() => setRaw(!raw)}>
          {raw ? "Tree" : "Raw JSON"}
        </Button>
        <Button size="sm" variant="ghost" icon={<Copy size={12} />} onClick={() => navigator.clipboard?.writeText(text)}>
          Copy
        </Button>
      </div>
      <div className="max-h-[32rem] overflow-auto px-3 py-2">
        {raw ? (
          <pre className="font-mono text-xs leading-relaxed text-fg">{text}</pre>
        ) : (
          entries.map(([k, v]) => <JsonNode key={k} name={k} value={v} depth={0} filter={filter.trim().toLowerCase()} />)
        )}
      </div>
    </div>
  );
}

/** Parse a JSON object typed by a person. Returns [value, error]. */
export function parseJsonObject(text: string): [Record<string, unknown> | null, string | null] {
  if (!text.trim()) return [{}, null];
  try {
    const v = JSON.parse(text);
    if (!isObj(v)) return [null, "Please give a JSON object, like {\"lr\": 0.001}"];
    return [v, null];
  } catch (e) {
    return [null, `Not valid JSON: ${(e as Error).message}`];
  }
}

// ---------------------------------------------------------------- entity ref picker

export type PickedRef = RefInput & { title?: string };

export function pickedFromInfo(items: EntityInfo[]): PickedRef[] {
  return items.map((i) => ({ type: i.type, id: i.id, title: i.title }));
}

export function toRefs(items: PickedRef[]): RefInput[] {
  return items.map(({ type, id }) => ({ type, id }));
}

function useDebounced<T>(value: T, ms = 250): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = window.setTimeout(() => setV(value), ms);
    return () => window.clearTimeout(t);
  }, [value, ms]);
  return v;
}

const TYPED_REF = /^([a-z]+):(.+)$/;

/**
 * Pick entities of this project (datasets, runs, ideas, ...): search by title, or type "dataset:era5".
 */
export function RefPicker({
  projectSlug,
  label,
  hint,
  value,
  onChange,
  types,
  placeholder = "Search by title, or type dataset:name",
}: {
  projectSlug: string;
  label?: ReactNode;
  hint?: ReactNode;
  value: PickedRef[];
  onChange: (refs: PickedRef[]) => void;
  types?: EntityType[];
  placeholder?: string;
}) {
  const inputId = useId();
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const dq = useDebounced(q.trim());
  const typed = TYPED_REF.exec(dq);
  const { data, isFetching } = useQuery({
    queryKey: ["project", projectSlug, "log", "refsearch", dq, types ?? []],
    queryFn: () => api.get<Page<SearchHit>>(`/projects/${projectSlug}/search`, { q: dq, types: types, limit: 8 }),
    enabled: !!projectSlug && dq.length >= 2 && !typed,
    staleTime: 10_000,
  });
  const hits = (data?.items ?? []).filter((h) => h.type !== "attachment" && !value.some((v) => v.type === h.type && v.id === h.id));
  const add = (r: PickedRef) => {
    if (!value.some((v) => v.type === r.type && v.id === r.id)) onChange([...value, r]);
    setQ("");
  };
  const addTyped = () => {
    if (!typed) return false;
    const t = typed[1] as EntityType;
    if (!(ENTITY_TYPES as readonly string[]).includes(t)) return false;
    add({ type: t, id: typed[2].trim() });
    return true;
  };
  return (
    <Field label={label} hint={hint} htmlFor={inputId}>
      <div className="rounded-md border border-line bg-bg focus-within:border-accent">
        {value.length > 0 && (
          <div className="flex flex-wrap gap-1.5 border-b border-line p-2">
            {value.map((r) => (
              <span key={`${r.type}:${r.id}`} className="inline-flex max-w-full items-center gap-1 rounded-full bg-subtle px-2 py-0.5 text-xs text-fg">
                <span className="text-muted">{typeLabel(r.type)}:</span>
                <span className="truncate">{r.title ?? r.id}</span>
                <button type="button" onClick={() => onChange(value.filter((v) => v !== r))} className="text-muted hover:text-danger" aria-label="Remove">
                  <X size={12} />
                </button>
              </span>
            ))}
          </div>
        )}
        <div className="relative">
          <input
            id={inputId}
            aria-label={typeof label === "string" ? undefined : "Search things to link"}
            value={q}
            onChange={(e) => {
              setQ(e.target.value);
              setOpen(true);
            }}
            onFocus={() => setOpen(true)}
            onBlur={() => window.setTimeout(() => setOpen(false), 150)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                if (!addTyped() && hits[0]) add({ type: hits[0].type, id: hits[0].id, title: hits[0].title });
              }
            }}
            placeholder={placeholder}
            className="h-9 w-full bg-transparent px-3 text-sm text-fg outline-none placeholder:text-muted"
          />
          {open && dq.length >= 2 && (
            <div className="absolute inset-x-0 top-full z-30 mt-1 max-h-64 overflow-auto rounded-md border border-line bg-surface p-1 shadow-lg">
              {typed ? (
                <button type="button" onMouseDown={(e) => e.preventDefault()} onClick={addTyped} className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm hover:bg-subtle">
                  <Plus size={13} /> Add <code className="text-xs">{dq}</code>
                </button>
              ) : hits.length > 0 ? (
                hits.map((h) => (
                  <button
                    key={`${h.type}:${h.id}`}
                    type="button"
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => add({ type: h.type, id: h.id, title: h.title })}
                    className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm hover:bg-subtle"
                  >
                    <span className="w-16 shrink-0 text-xs text-muted">{typeLabel(h.type)}</span>
                    <span className="truncate">{h.title}</span>
                  </button>
                ))
              ) : (
                <p className="px-2 py-1.5 text-sm text-muted">{isFetching ? "Searching…" : "Nothing found. You can also type type:id."}</p>
              )}
            </div>
          )}
        </div>
      </div>
    </Field>
  );
}

// ---------------------------------------------------------------- log a step

const stageOptions = STAGES.map((s) => ({ value: s, label: s }));

function nowLocalInput(): string {
  const d = new Date();
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  return d.toISOString().slice(0, 16);
}

/** Modal form: log a step that is done, or start one that is running now. */
export function LogStepModal({
  projectSlug,
  open,
  onClose,
  defaults,
}: {
  projectSlug: string;
  open: boolean;
  onClose: () => void;
  defaults?: { stage?: Stage; run_id?: string; inputs?: PickedRef[]; outputs?: PickedRef[] };
}) {
  const navigate = useNavigate();
  const save = useLogStep(projectSlug);
  const [title, setTitle] = useState("");
  const [stage, setStage] = useState<Stage>(defaults?.stage ?? "other");
  const [status, setStatus] = useState<StepStatus>("done");
  const [why, setWhy] = useState("");
  const [how, setHow] = useState("");
  const [command, setCommand] = useState("");
  const [gitRepo, setGitRepo] = useState("");
  const [gitCommit, setGitCommit] = useState("");
  const [when, setWhen] = useState(nowLocalInput);
  const [inputs, setInputs] = useState<PickedRef[]>(defaults?.inputs ?? []);
  const [outputs, setOutputs] = useState<PickedRef[]>(defaults?.outputs ?? []);
  const [more, setMore] = useState(false);

  useEffect(() => {
    if (open) {
      setStage(defaults?.stage ?? "other");
      setInputs(defaults?.inputs ?? []);
      setOutputs(defaults?.outputs ?? []);
      setWhen(nowLocalInput());
    }
    // reset only when the modal opens
  }, [open]);

  const reset = () => {
    setTitle("");
    setWhy("");
    setHow("");
    setCommand("");
    setGitRepo("");
    setGitCommit("");
    setOutputs([]);
    setStatus("done");
    save.reset();
  };
  const close = () => {
    reset();
    onClose();
  };
  const submit = (e?: React.FormEvent) => {
    e?.preventDefault();
    if (!title.trim()) return;
    const start = status === "running";
    const whenIso = when ? new Date(when).toISOString() : null;
    save.mutate(
      {
        start,
        title: title.trim(),
        stage,
        why,
        how,
        command,
        git_repo: gitRepo,
        git_commit: gitCommit,
        run_id: defaults?.run_id ?? null,
        ...(start ? { started_at: whenIso } : { status, started_at: whenIso, ended_at: status === "planned" ? null : whenIso }),
        inputs: toRefs(inputs),
        outputs: toRefs(outputs),
      },
      {
        onSuccess: (step) => {
          close();
          // The step page shows open issues that may affect the new step as a warning.
          const warn = (step.open_issues ?? []).length > 0;
          navigate(`/p/${projectSlug}/steps/${step.id}`, warn ? { state: { justLogged: true } } : undefined);
        },
      },
    );
  };

  const statusOptions = useMemo(
    () => STEP_STATUSES.map((s) => ({ value: s, label: s === "running" ? "running (start now)" : s })),
    [],
  );

  return (
    <Modal
      open={open}
      onClose={close}
      title="Log a step"
      size="lg"
      footer={
        <>
          <Button variant="ghost" onClick={close}>
            Cancel
          </Button>
          <Button variant="primary" loading={save.isPending} disabled={!title.trim()} onClick={() => submit()}>
            {status === "running" ? "Start step" : "Log step"}
          </Button>
        </>
      }
    >
      <form onSubmit={submit} className="space-y-4">
        <Input label="What did you do?" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Regrid the snow data to 1 km" required autoFocus />
        <SimilarItems projectSlug={projectSlug} title={title} kind="step" />
        <div className="grid gap-3 sm:grid-cols-3">
          <Select label="Stage" value={stage} onChange={(e) => setStage(e.target.value as Stage)} options={stageOptions} />
          <Select label="Status" value={status} onChange={(e) => setStatus(e.target.value as StepStatus)} options={statusOptions} />
          <Input label={status === "running" ? "Started" : "When"} type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} />
        </div>
        <Textarea label="Why?" hint="The reason for this step. This is what the next person needs most." value={why} onChange={(e) => setWhy(e.target.value)} rows={3} />
        <Textarea label="How?" hint="Markdown. Settings, tools, things to watch out for." value={how} onChange={(e) => setHow(e.target.value)} rows={3} />
        <RefPicker projectSlug={projectSlug} label="Inputs" hint="What this step used (datasets, runs, …)." value={inputs} onChange={setInputs} />
        <RefPicker projectSlug={projectSlug} label="Outputs" hint="What this step made." value={outputs} onChange={setOutputs} />
        <button type="button" onClick={() => setMore(!more)} className="inline-flex items-center gap-1 text-sm text-accent hover:underline">
          {more ? <ChevronDown size={14} /> : <ChevronRight size={14} />} Command and git
        </button>
        {more && (
          <div className="space-y-3">
            <Input label="Command" value={command} onChange={(e) => setCommand(e.target.value)} placeholder="python regrid.py --res 1km" className="font-mono" />
            <div className="grid gap-3 sm:grid-cols-2">
              <Input label="Git repository" value={gitRepo} onChange={(e) => setGitRepo(e.target.value)} placeholder="https://github.com/org/repo" />
              <Input label="Git commit" value={gitCommit} onChange={(e) => setGitCommit(e.target.value)} placeholder="a1b2c3d" className="font-mono" />
            </div>
          </div>
        )}
        {save.error && <ErrorBox error={errorMessage(save.error)} />}
        <button type="submit" hidden />
      </form>
    </Modal>
  );
}
