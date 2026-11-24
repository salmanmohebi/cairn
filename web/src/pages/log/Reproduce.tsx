/**
 * "How to rerun" on the Run page (pro M3): one closed section with the exact shell lines from
 * the server (checkout, the saved uncommitted changes, the environment, the folder and the
 * command) and a Copy button, the patch to download, and what the record still misses.
 * "Output (end)": the last lines of the command's output, also closed.
 * The same lines come from `cairn rerun <id>` and the MCP tool get_rerun.
 */
import { Check, CircleHelp, Download, X } from "lucide-react";
import type { ReactNode } from "react";
import type { RunDetail } from "@/api/log";
import { useRerun, type RerunItem } from "@/api/runs";
import { ErrorBox, Spinner } from "@/components";
import { CodeLine, formatDuration } from "./shared";

const ICONS: Record<"ok" | "missing" | "unknown", ReactNode> = {
  ok: <Check size={14} className="text-ok" aria-hidden />,
  missing: <X size={14} className="text-danger" aria-hidden />,
  unknown: <CircleHelp size={14} className="text-muted" aria-hidden />,
};
const WORDS = { ok: "yes", missing: "missing", unknown: "not known" };

function state(i: RerunItem): "ok" | "missing" | "unknown" {
  return i.ok === true ? "ok" : i.ok === false ? "missing" : "unknown";
}

function kb(bytes: number): string {
  return bytes < 1024 ? `${bytes} bytes` : bytes < 1024 * 1024 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** A quiet "Title · summary · Show" disclosure, closed by default. */
export function Disclosure({ title, summary, children }: { title: string; summary?: ReactNode; children: ReactNode }) {
  return (
    <details className="group text-sm">
      <summary className="inline-flex cursor-pointer list-none flex-wrap items-center gap-x-1.5 text-muted select-none hover:text-fg [&::-webkit-details-marker]:hidden">
        <span className="font-medium text-fg">{title}</span>
        {summary && <span>· {summary}</span>}
        <span className="text-accent group-open:hidden">Show</span>
        <span className="hidden text-accent group-open:inline">Hide</span>
      </summary>
      <div className="mt-3">{children}</div>
    </details>
  );
}

function Details({ run }: { run: RunDetail }) {
  const env = run.environment ?? {};
  const compute = run.compute ?? {};
  const rows: [string, ReactNode][] = [];
  if (run.code?.branch) rows.push(["Branch", run.code.branch]);
  if (env.python) rows.push(["Python", env.python]);
  if (env.cuda) rows.push(["CUDA", env.cuda]);
  if (env.gpu) rows.push(["GPU", env.gpu]);
  if (env.host) rows.push(["Host", env.host]);
  if (env.slurm_job_id) rows.push(["Slurm job", env.slurm_job_id]);
  if (env.lockfile?.sha256) rows.push([env.lockfile.name ?? "Lock file", <code className="font-mono">{env.lockfile.sha256.slice(0, 12)}</code>]);
  if (compute.gpu_hours !== undefined) rows.push(["GPU hours", String(compute.gpu_hours)]);
  if (compute.nodes !== undefined) rows.push(["Nodes", String(compute.nodes)]);
  if (compute.wall_s !== undefined) rows.push(["Wall time", formatDuration(compute.wall_s)]);
  if (rows.length === 0) return null;
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted">{k}</dt>
          <dd className="min-w-0 break-all text-fg">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export function RerunSection({ slug, run }: { slug: string; run: RunDetail }) {
  const { data, isLoading, error } = useRerun(slug, run.id);
  if (isLoading) return <Spinner label="Loading how to rerun…" />;
  if (error) return <ErrorBox error={error} />;
  if (!data) return null;
  const known = data.checklist.filter((i) => i.ok !== null);
  const done = known.filter((i) => i.ok).length;
  return (
    <Disclosure title="How to rerun" summary={`${done} of ${known.length} things recorded`}>
      <div className="space-y-4">
        <CodeLine>{data.script}</CodeLine>
        {data.has_patch && (
          <p className="text-sm text-muted">
            <a href={data.patch_url || `/api/projects/${slug}/runs/${run.id}/patch`} download className="inline-flex items-center gap-1 text-accent underline">
              <Download size={14} aria-hidden />
              Download the uncommitted changes
            </a>{" "}
            ({kb(data.patch_bytes)}), or run <code className="font-mono text-xs">cairn rerun {run.id} --patch | git apply</code>.
          </p>
        )}
        <ul className="space-y-1.5" aria-label="What the record has">
          {data.checklist.map((i) => {
            const st = state(i);
            return (
              <li key={i.key} className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-sm">
                <span className="inline-flex translate-y-0.5">{ICONS[st]}</span>
                <span className="text-fg">{i.label}</span>
                <span className="sr-only">: {WORDS[st]}</span>
                {i.detail && <span className="min-w-0 truncate font-mono text-xs text-muted">{i.detail}</span>}
                {st === "missing" && i.fix && <span className="basis-full pl-6 text-meta text-muted">{i.fix}</span>}
              </li>
            );
          })}
        </ul>
        <Details run={run} />
      </div>
    </Disclosure>
  );
}

/** The last lines of the command's output, as `cairn run` saw them (secrets removed). */
export function OutputTail({ text }: { text: string }) {
  if (!text) return null;
  const n = text.split("\n").length;
  return (
    <Disclosure title="Output (end)" summary={`last ${n} line${n === 1 ? "" : "s"}`}>
      <pre tabIndex={0} role="region" aria-label="The end of the output" className="max-h-96 overflow-auto rounded-md border border-line bg-subtle px-3 py-2 font-mono text-xs leading-relaxed whitespace-pre text-fg focus-visible:outline-2 focus-visible:outline-accent">
        {text}
      </pre>
    </Disclosure>
  );
}

/** Kept for old imports. */
export const ReproduceCard = RerunSection;
