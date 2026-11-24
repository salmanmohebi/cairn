/**
 * The Reproduce card on the Run page (PLAN C4): a copy block to get the same code, environment
 * and command again, and a checklist of what the trail still misses.
 */
import { Check, CircleHelp, X } from "lucide-react";
import type { ReactNode } from "react";
import type { RunDetail, Step } from "@/api/log";
import { CodeLine, Section, formatDuration } from "./shared";

type State = "ok" | "missing" | "unknown";
type Item = { label: string; state: State; detail?: ReactNode; fix?: string };

const LOCKFILE_SETUP: Record<string, string> = {
  "uv.lock": "uv sync --frozen",
  "pixi.lock": "pixi install --frozen",
  "environment.yml": "conda env create -f environment.yml",
  "poetry.lock": "poetry install --no-root",
};

function setupLine(name: string | undefined): string | null {
  if (!name) return null;
  if (LOCKFILE_SETUP[name]) return LOCKFILE_SETUP[name];
  if (/^requirements.*\.txt$/.test(name)) return `pip install -r ${name}`;
  return `# install from ${name}`;
}

/** The step that holds the run's command: the newest train step with a command, else any. */
export function runCommandStep(steps: Step[]): Step | null {
  const withCmd = steps.filter((s) => s.command.trim());
  if (withCmd.length === 0) return null;
  const train = withCmd.filter((s) => s.stage === "train");
  return (train.length ? train : withCmd)[(train.length ? train : withCmd).length - 1];
}

function seedText(seed: RunDetail["seed"]): string | null {
  if (seed === null || seed === undefined) return null;
  return Array.isArray(seed) ? seed.join(", ") : String(seed);
}

/** The shell lines that bring back the run's code, environment and command. */
export function reproduceScript(run: RunDetail): string {
  const code = run.code ?? {};
  const env = run.environment ?? {};
  const step = runCommandStep(run.steps);
  const lines: string[] = [];
  if (code.repo) {
    const dir = code.repo.replace(/\.git$/, "").split("/").pop() || "repo";
    lines.push(`git clone ${code.repo}`, `cd ${dir}`);
  }
  if (code.commit) lines.push(`git checkout ${code.commit}`);
  else lines.push("# commit not recorded: use the code as it was on " + (run.started_at ?? run.created_at).slice(0, 10));
  if (code.dirty) lines.push("# the work tree had uncommitted changes: the commit alone is not the exact code");
  if (env.container_image) lines.push(`# container: ${env.container_image}`);
  if (env.uenv) lines.push(`uenv start ${env.uenv}`);
  const setup = setupLine(env.lockfile?.name);
  if (setup) lines.push(setup);
  if (step?.cwd) lines.push(`cd ${step.cwd}`);
  const seed = seedText(run.seed);
  if (step) lines.push(step.command.trim());
  else lines.push("# command not recorded: log the step that ran this run");
  if (seed) lines.push(`# seed: ${seed}`);
  return lines.join("\n");
}

export function reproduceChecklist(run: RunDetail): Item[] {
  const code = run.code ?? {};
  const env = run.environment ?? {};
  const step = runCommandStep(run.steps);
  const seed = seedText(run.seed);
  const envPinned = !!(env.lockfile?.sha256 || env.container_image || env.uenv);
  const fill = "Run `cairn run --run " + run.id + "` in the repo to record it.";
  return [
    {
      label: "Code pinned",
      state: code.commit ? "ok" : "missing",
      detail: code.commit ? <code className="font-mono">{code.commit.slice(0, 12)}</code> : undefined,
      fix: fill,
    },
    {
      label: "Clean work tree",
      state: code.dirty === false ? "ok" : code.dirty ? "missing" : "unknown",
      detail: code.dirty ? "uncommitted changes" : undefined,
      fix: "Commit your changes before the run starts.",
    },
    {
      label: "Environment pinned",
      state: envPinned ? "ok" : "missing",
      detail: env.lockfile?.name ?? env.container_image ?? env.uenv,
      fix: "Keep a lock file (uv.lock, requirements.txt, environment.yml) or a container image. " + fill,
    },
    { label: "Seed", state: seed ? "ok" : "missing", detail: seed ?? undefined, fix: "Set and record the random seed (seed in the run)." },
    {
      label: "Command known",
      state: step ? "ok" : "missing",
      detail: step ? step.title : undefined,
      fix: "Log the step that ran it, with its command (cairn run -- <command>).",
    },
  ];
}

const ICONS: Record<State, ReactNode> = {
  ok: <Check size={14} className="text-ok" aria-hidden />,
  missing: <X size={14} className="text-danger" aria-hidden />,
  unknown: <CircleHelp size={14} className="text-muted" aria-hidden />,
};
const WORDS: Record<State, string> = { ok: "yes", missing: "missing", unknown: "not known" };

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

export function ReproduceCard({ run, lite }: { run: RunDetail; lite?: boolean }) {
  const items = reproduceChecklist(run);
  const done = items.filter((i) => i.state === "ok").length;
  // Lite: one quiet line; the commands and the checklist open on demand
  if (lite)
    return (
      <details className="group text-sm">
        <summary className="inline-flex cursor-pointer list-none items-center gap-1.5 text-muted select-none hover:text-fg [&::-webkit-details-marker]:hidden">
          Reproducible: {done} of {items.length} checks.
          <span className="text-accent group-open:hidden">Show</span>
          <span className="hidden text-accent group-open:inline">Hide</span>
        </summary>
        <div className="mt-3 space-y-3">
          <CodeLine>{reproduceScript(run)}</CodeLine>
          <ul className="space-y-1.5" aria-label="Reproducibility checklist">
            {items.map((i) => (
              <li key={i.label} className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-sm">
                <span className="inline-flex translate-y-0.5">{ICONS[i.state]}</span>
                <span className="text-fg">{i.label}</span>
                <span className="sr-only">: {WORDS[i.state]}</span>
                {i.detail && <span className="min-w-0 truncate text-muted">{i.detail}</span>}
                {i.state !== "ok" && i.fix && <span className="basis-full pl-6 text-xs text-muted">{i.fix}</span>}
              </li>
            ))}
          </ul>
          <Details run={run} />
        </div>
      </details>
    );
  return (
    <Section title={`Reproduce · ${done} of ${items.length}`}>
      <div className="space-y-3 rounded-lg border border-line bg-surface p-4">
        <CodeLine>{reproduceScript(run)}</CodeLine>
        <ul className="space-y-1.5" aria-label="Reproducibility checklist">
          {items.map((i) => (
            <li key={i.label} className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-sm">
              <span className="inline-flex translate-y-0.5">{ICONS[i.state]}</span>
              <span className="font-medium text-fg">{i.label}</span>
              <span className="sr-only">: {WORDS[i.state]}</span>
              {i.detail && <span className="min-w-0 truncate text-muted">{i.detail}</span>}
              {i.state !== "ok" && i.fix && <span className="basis-full pl-6 text-xs text-muted">{i.fix}</span>}
            </li>
          ))}
        </ul>
        <Details run={run} />
      </div>
    </Section>
  );
}
