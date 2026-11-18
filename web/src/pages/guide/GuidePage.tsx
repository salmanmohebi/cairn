import { Bot, Database, Link2, LogIn } from "lucide-react";
import type { ReactNode } from "react";
import { useMe } from "@/api/core";
import { ButtonLink } from "@/components/Button";
import { Card } from "@/components/Card";
import { PageHeader } from "@/components/PageHeader";
import { PARTS } from "./parts";

const WEEK: { when: string; what: ReactNode }[] = [
  {
    when: "Monday meeting",
    what: (
      <>
        Open <b>Meetings</b> and write the notes. Put action items under an <code>## Action items</code> heading and start
        agreed points with <code>Decision:</code>. Press <b>Extract items</b>: they become <b>Tasks</b> on the board and{" "}
        <b>Decisions</b> with their reason.
      </>
    ),
  },
  {
    when: "Tuesday: a data bug",
    what: (
      <>
        You find wrong values in a dataset. Click <b>Report an issue</b> on Home. The issue page has an <b>Impact</b> tab: it lists
        every run, result and dataset built from the broken data. Those pages now show a warning.
      </>
    ),
  },
  {
    when: "Wednesday: training",
    what: (
      <>
        On the cluster, start the job with <code>cairn run -m "why I run this" -- python train.py …</code>. Cairn records a{" "}
        <b>Step</b> (command, git commit, who, why) and links it to the <b>Run</b>. You can also log a step by hand with{" "}
        <b>Log a step</b>.
      </>
    ),
  },
  {
    when: "Thursday: a result",
    what: (
      <>
        On <b>Home</b>, use <b>Share a result</b>: a short text, a figure, and links to the runs. Your team sees it in the feed,
        reacts and asks questions in the comments or in a <b>Discussion</b>.
      </>
    ),
  },
  {
    when: "Friday: new ideas and papers",
    what: (
      <>
        Add an <b>Idea</b> or open a <b>Brainstorm</b> board with sticky notes and dot votes. A new paper goes to{" "}
        <b>Literature → Suggestions</b>; someone accepts it and links it to the idea.
      </>
    ),
  },
  {
    when: "Any time: your agent",
    what: (
      <>
        Your own AI agent (Claude Code, Codex, …) connects to Cairn and does the same things for you: reads the context, logs
        steps, reports issues, drafts results. Its work shows as “agent (for You)” in <b>Activity</b>.
      </>
    ),
  },
];

const FIRST_STEPS: { title: string; text: ReactNode }[] = [
  { title: "Log in", text: "Use the account your project owner gave you. On a private project you see nothing until you log in." },
  { title: "Open the project", text: "Click it on the projects page. You land on Home: the feed of everything new." },
  { title: "Read “Start here”", text: "Open Overview. The “Start here” box says what the project is about and what to read first." },
  { title: "Look around", text: "Open Issues (known data problems), Decisions (what was chosen) and Ideas (what to try next)." },
  { title: "Add one thing", text: "Share a result, propose an idea, or comment on a discussion. Use @name to ask someone." },
  { title: "Connect your agent", text: "Optional. Agents → Connect your agent gives a copy-paste setup for Claude Code and Codex." },
];

const WORDS: [string, string][] = [
  ["Step", "One thing someone did: a command, a download, a check. It has who, what, why and how."],
  ["Run", "One training or evaluation job. It groups its steps, config and metrics."],
  ["Result", "Something you learned and want to share, with figures and links to the runs behind it."],
  ["Dataset / pointer", "A description of data and where it lives. Cairn never stores the data itself."],
  ["Issue", "A known problem in data or code, with its impact and its fix."],
  ["Decision", "What the team chose, why, and what it replaced."],
  ["Link", "Any item can point to any other, for example [[issue:3]] or [[dataset:era5]]. Links are how Cairn shows impact."],
];

/** "/guide": how Cairn works, in plain words. Readable without an account. */
export default function GuidePage() {
  const { data: me } = useMe();
  return (
    <div className="space-y-10">
      <PageHeader
        title="How Cairn works"
        description="Cairn is one shared place for a research team and their AI agents. You discuss ideas, share results and plan work there. Every step from data to paper is kept with the reason behind it, so new people can see what was done and why."
        actions={
          me?.user ? (
            <ButtonLink to="/" variant="primary">
              Your projects
            </ButtonLink>
          ) : (
            <ButtonLink to="/login" variant="primary" icon={<LogIn size={15} />}>
              Log in
            </ButtonLink>
          )
        }
      />

      <section>
        <h2 className="mb-1 text-base font-semibold text-fg">The four parts of a project</h2>
        <p className="mb-4 text-sm text-muted">The left sidebar of every project has these four groups.</p>
        <div className="grid gap-4 sm:grid-cols-2">
          {PARTS.map((p) => (
            <Card key={p.title}>
              <div className="flex items-center gap-2">
                <p.icon size={18} className="text-accent" />
                <h3 className="font-semibold text-fg">{p.title}</h3>
              </div>
              <p className="mt-1 text-sm text-fg">{p.summary}</p>
              <p className="mt-1 text-xs text-muted">{p.pages}</p>
              <p className="mt-3 border-l-2 border-line pl-3 text-sm text-muted">{p.example}</p>
            </Card>
          ))}
        </div>
      </section>

      <section>
        <h2 className="mb-1 text-base font-semibold text-fg">A normal week</h2>
        <p className="mb-4 text-sm text-muted">How a team uses Cairn day to day. All of it shows up on the project Home feed.</p>
        <ol className="relative space-y-4 border-l border-line pl-6">
          {WEEK.map((w) => (
            <li key={w.when} className="relative">
              <span className="absolute top-1.5 -left-[29px] h-2.5 w-2.5 rounded-full bg-accent ring-4 ring-bg" aria-hidden />
              <h3 className="text-sm font-semibold text-fg">{w.when}</h3>
              <p className="mt-0.5 text-sm text-muted [&_b]:font-medium [&_b]:text-fg [&_code]:rounded [&_code]:bg-subtle [&_code]:px-1 [&_code]:text-[12px]">
                {w.what}
              </p>
            </li>
          ))}
        </ol>
      </section>

      <section>
        <h2 className="mb-4 text-base font-semibold text-fg">Your first 10 minutes</h2>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {FIRST_STEPS.map((s, i) => (
            <div key={s.title} className="flex gap-3 rounded-lg border border-line bg-surface p-4">
              <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-accent text-xs font-semibold text-accent-fg">
                {i + 1}
              </span>
              <div>
                <h3 className="text-sm font-semibold text-fg">{s.title}</h3>
                <p className="mt-0.5 text-sm text-muted">{s.text}</p>
              </div>
            </div>
          ))}
        </div>
      </section>

      <section className="grid gap-4 md:grid-cols-3">
        <Card>
          <div className="flex items-center gap-2 font-semibold text-fg">
            <Database size={16} className="text-accent" /> Data stays where it is
          </div>
          <p className="mt-2 text-sm text-muted">
            Cairn keeps only descriptions and paths (on a cluster, S3, a laptop). A small checker script runs on the cluster and
            reports which paths are missing or changed. Small figures are the only files you upload.
          </p>
        </Card>
        <Card>
          <div className="flex items-center gap-2 font-semibold text-fg">
            <Bot size={16} className="text-accent" /> Bring your own agent
          </div>
          <p className="mt-2 text-sm text-muted">
            Cairn has an MCP server. Your agent uses your access, with a token you can limit or revoke. Everything it does is
            visible to the team, marked as an agent.
          </p>
        </Card>
        <Card>
          <div className="flex items-center gap-2 font-semibold text-fg">
            <Link2 size={16} className="text-accent" /> Everything is linked
          </div>
          <p className="mt-2 text-sm text-muted">
            Write <code className="rounded bg-subtle px-1 text-[12px]">[[issue:3]]</code> or{" "}
            <code className="rounded bg-subtle px-1 text-[12px]">@name</code> in any text. The Graph page and the Impact tab
            follow these links.
          </p>
        </Card>
      </section>

      <section>
        <h2 className="mb-3 text-base font-semibold text-fg">Words used in Cairn</h2>
        <dl className="divide-y divide-line rounded-lg border border-line bg-surface">
          {WORDS.map(([term, def]) => (
            <div key={term} className="grid gap-1 px-4 py-2.5 sm:grid-cols-[10rem_1fr] sm:gap-4">
              <dt className="text-sm font-medium text-fg">{term}</dt>
              <dd className="text-sm text-muted">{def}</dd>
            </div>
          ))}
        </dl>
      </section>
    </div>
  );
}
