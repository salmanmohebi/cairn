import { Bot, LogIn } from "lucide-react";
import type { ReactNode } from "react";
import { useMe } from "@/api/core";
import { ButtonLink } from "@/components/Button";
import { PageHeader } from "@/components/PageHeader";
import { Keys, openShortcuts } from "@/components/Shortcuts";
import { NAV } from "@/layout/nav";

/** What each sidebar row is for (the rows come from layout/nav.ts NAV). */
const ROW_TEXT: Record<string, ReactNode> = {
  Home: (
    <>
      What needs you (with agent proposals <b>To approve</b>), <b>Doing now</b> (what people and agents work on right now), where the project
      stands, the <b>Loose ends</b> someone could take, and what changed since your last visit. New to a project? A <b>New here?</b> card
      gives the project in a few lines.
    </>
  ),
  Ideas: "Ideas with votes, and the open questions the team discusses.",
  Tasks: "One board with three lanes: To do, Doing, Done.",
  Meetings: (
    <>
      Meeting notes. A new meeting can follow up the last one (what is still open, what happened since). <b>Extract tasks and decisions</b>{" "}
      turns the action items into tasks and the agreed points into decisions.
    </>
  ),
  Decisions: "What the team decided, why, and what it replaced.",
  Data: "Datasets, their open issues and where the data lives, with the runs that used each version and the results built on them. Cairn never stores the data itself.",
  Experiments: (
    <>
      Results, runs and the steps behind them. Select 2-8 runs to <b>Compare</b>. Every result and run shows one <b>trust chip</b>.
    </>
  ),
  Docs: "Docs (they can show live numbers from runs), and All files: every item is a Markdown file in the project folder.",
  Literature: (
    <>
      The papers the team reads. Papers that people or agents suggest wait at the top; <b>Add</b> or <b>Dismiss</b> them.
    </>
  ),
  Submissions: "Papers sent to venues: deadline, status, the reviewers' points and our answers. Export the rebuttal as Markdown.",
  Log: "Everything that happened, day by day, by people and agents.",
  Code: "The project's GitHub repos: issues, pull requests, commits and README. Connect a repo in Settings › GitHub.",
};

const WEEK: { when: string; what: ReactNode }[] = [
  {
    when: "Monday",
    what: (
      <>
        Open <b>Home</b>: where we stand, what needs you, and what changed last week. Write the meeting notes in <b>Meetings</b> and press{" "}
        <b>Extract tasks and decisions</b>.
      </>
    ),
  },
  {
    when: "A data bug",
    what: (
      <>
        Use <b>+ New › Data issue</b>. On the issue page, <b>What does this break?</b> shows every run, result and decision built on the broken
        data, and those items say <b>Needs a new check</b> with the cause.
      </>
    ),
  },
  {
    when: "Training",
    what: (
      <>
        On the cluster, run <code>cairn run -m "why I run this" -- python train.py …</code>. Cairn makes a <b>run</b> in Experiments, logs the step
        (command, git commit, settings, data versions, who, why) and marks the run done or failed when the command ends. It asks first when the
        same run already exists. <code>--save "out/*.png"</code> keeps the files the run made. No network on the node? The run waits in a local
        outbox; send it later with <code>cairn sync</code>.
      </>
    ),
  },
  {
    when: "Find runs",
    what: (
      <>
        Type a query in the runs box, for example <code>lr&lt;0.01 val_rmse&lt;0.2 status=done</code>. The same query works in{" "}
        <code>cairn runs --where</code> and for agents (<code>find_runs</code>). The <b>…</b> menu downloads the runs as CSV.
      </>
    ),
  },
  {
    when: "A notebook",
    what: (
      <>
        Install <code>cairn-client</code> (<code>uv pip install ./clients/python</code>) and wrap the work in{" "}
        <code>with cairn.run(name=…, why=…) as r:</code>, or start a cell with <code>%%cairn_run</code>. It records a run like{" "}
        <code>cairn run</code> does, offline too.
      </>
    ),
  },
  {
    when: "After a data fix",
    what: (
      <>
        Mark the issue fixed. <code>cairn rerun --affected-by issue:7</code> lists the runs made before the fix, one command each. A redo
        is linked to the run it replaces, and the result says <b>Newer run available</b> with <b>Use the new runs</b>.
      </>
    ),
  },
  {
    when: "Paper time",
    what: (
      <>
        Put live numbers in a doc, then <b>Download numbers.tex</b> from its <b>…</b> menu (or <code>cairn numbers --doc …</code>): one LaTeX
        macro per number, with a warning for numbers that need a new check. <code>cairn import papers refs.bib</code> keeps your citekeys.
      </>
    ),
  },
  {
    when: "A result",
    what: (
      <>
        Use <b>+ New › Result</b>: a short text, a figure and links to the runs. Ask a teammate to check it; only a person who is not the
        author can mark it <b>checked</b>. If it changes later, its chip says <b>Needs a new check</b>. <b>How do we know this?</b> shows the runs,
        steps and data it rests on. A result that did not work is worth keeping too: link it to the idea it tests, and the idea shows it under{" "}
        <b>For and against</b>.
      </>
    ),
  },
  {
    when: "Search",
    what: (
      <>
        Add filters to the words: <code>type:run by:me is:open since:7d</code> (also <code>agent:</code>, <code>on:</code>,{" "}
        <code>is:negative</code>, <code>is:needs-check</code>). The same filters work in <code>cairn search</code> and for agents.
      </>
    ),
  },
  {
    when: "Someone leaves",
    what: (
      <>
        In <b>Settings › Members and sharing</b>, <b>Remove</b> (or <b>Leave</b>) lists their open work: tasks, data issues, ideas, running
        steps, datasets, results not checked yet and agent tokens. Pick who takes it over; a <b>Handover</b> doc lists everything. Also{" "}
        <code>cairn handover</code>.
      </>
    ),
  },
  {
    when: "Leaving Cairn",
    what: (
      <>
        <b>Settings › Advanced › Download with history</b> (or <code>cairn export --history</code>): the project folder with its git history,
        runs and results as CSV, the papers as BibTeX, and the steps to restore it.
      </>
    ),
  },
  {
    when: "Any time",
    what: (
      <>
        Select text on a page and add a <b>comment</b> in the margin, or <b>Add a comment</b> on the whole page. Write <code>@name</code> to ask
        someone, and <code>[[issue:3]]</code> to link an item.
      </>
    ),
  },
];

const WORDS: [string, string][] = [
  ["Step", "One thing someone did: a command, a download, a check. It has who, what, why and how."],
  ["Run", "One training or evaluation job. It groups its steps, config and metrics."],
  ["Result", "Something you learned and want to share, with figures and links to the runs behind it. It can also say that something did not work."],
  ["Trust chip", "One label on every result and run: Checked by a person, Needs a new check (with the reason), Made by agent, not reviewed, or Not checked."],
  ["Dataset", "A description of data and where it lives. Cairn never stores the data itself."],
  ["Data issue", "A known problem in data or code, with its impact and its fix."],
  ["Comment", "A remark in the margin of a page, on one passage or on the whole page. A suggested edit is a comment with new text."],
  ["Session", "What one agent did in one sitting: its steps, runs, results and file changes, with a wrap-up note. A person reviews it on the Agents & tokens page."],
  ["Decision", "What the team chose, why, and what it replaced."],
  ["Link", "Any item can point to any other, for example [[issue:3]] or [[dataset:era5]]. Links are how Cairn shows impact."],
  [
    "Connections",
    "The links of one item, as a list or a small graph, on every item page: how we got here (what it rests on), what depends on this, for and against (for an idea or question), or nearby. Dashed lines were made by an agent and no person has confirmed them yet.",
  ],
  ["Stance", "How a result bears on an idea: it supports, contradicts or only informs it. It follows the result's outcome unless someone sets it."],
  ["Loose ends", "Gaps in the record that someone could close, such as a result that rests on one run or an idea nobody tested. Each row has one action, or Ignore."],
  ["Project folder", "Every item is a Markdown file in one folder per project (a git repository). Open it in Obsidian or VS Code; Cairn picks up your changes. Obsidian's graph view shows the whole project as a coloured map."],
  ["Share link", "A link that people without an account can open. It shows only what you chose."],
  ["Agent token", "The key an AI agent uses: Full access, Log work (add only) or Read only, for all your projects or only some."],
  ["Personal token", "A key that acts as you, for the cairn command, notebooks and scripts. Make one on Agents & tokens › New personal token."],
  ["Handover", "When a member leaves, their open work goes to another member in one step, with a Handover doc that lists it."],
];

/** "/guide": how Cairn works, in plain words. Readable without an account. */
export default function GuidePage() {
  const { data: me } = useMe();
  const main = NAV.filter((r) => !r.full);
  const full = NAV.filter((r) => r.full);
  return (
    <div className="mx-auto max-w-4xl">
      <PageHeader
        title="How Cairn works"
        description="Cairn is one shared place for a research team and their AI agents. You plan the work, share results and keep every step from data to paper with the reason behind it, so new people can see what was done and why."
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

      <Section title="The sidebar of a project">
        <Rows rows={main} />
        <h3 className="mt-6 mb-1 text-sm font-semibold text-fg">Full Cairn adds four rows</h3>
        <p className="mb-2 text-sm text-muted">
          Cairn starts in <b className="font-medium text-fg">Cairn Lite</b>: the eight rows above. Turn off the <b className="font-medium text-fg">Cairn Lite</b>{" "}
          switch at the bottom of the sidebar to see four more. Pages look the same in both; only the menu changes, and the choice is saved in this
          browser.
        </p>
        <Rows rows={full} />
        <p className="mt-3 text-sm text-muted">
          At the top of every page: <b className="font-medium text-fg">Search</b>, <b className="font-medium text-fg">+ New</b> (idea, question, task,
          meeting notes, decision, dataset, data issue, result, doc) and your notifications. Press <Kbd>?</Kbd> for all{" "}
          <button type="button" onClick={openShortcuts} className="underline underline-offset-2 hover:text-accent">
            keyboard shortcuts
          </button>
          : <Kbd>G</Kbd> then a letter opens a row, <Kbd>C</Kbd> creates, <Kbd>/</Kbd> searches.
        </p>
      </Section>

      <Section title="Your AI agents">
        <div className="flex gap-3">
          <Bot size={18} className="mt-0.5 shrink-0 text-accent" aria-hidden />
          <p className="text-sm text-muted [&_b]:font-medium [&_b]:text-fg [&_code]:rounded [&_code]:bg-subtle [&_code]:px-1 [&_code]:text-[12px]">
            Your own agent (Claude Code, Codex, Cursor, …) connects to Cairn through its MCP server or the <code>cairn</code> command and works for
            you: it reads the context, logs steps, reports issues and drafts results. Its work shows as “agent (for you)”. In your code repo,{" "}
            <code>cairn agent setup</code> connects it in one step (token, MCP server, hooks that give the briefing at the start and a note at the
            end). Open <b>Agents &amp; tokens</b> at the bottom of the sidebar to connect one by hand, to make a <b>personal token</b> for the{" "}
            <code>cairn</code> command and your scripts, and to write the <b>Rules for agents</b> of the project. A <b>Log work</b> token can add work but never close, accept or overwrite
            anything. What an agent does in one sitting is one <b>session</b>: on the Agents &amp; tokens page you see its steps, runs, results and file
            changes with its wrap-up note (what is done, what is open, what the next session does first), and you <b>Mark reviewed</b>. Steps, runs and comments never wait. Decisions, results, papers and edits that an agent
            proposes wait for a person under <b>To approve</b> on Home and in the Inbox.
          </p>
        </div>
      </Section>

      <Section title="A normal week">
        <ul className="divide-y divide-line border-y border-line">
          {WEEK.map((w) => (
            <li key={w.when} className="grid gap-1 py-3 sm:grid-cols-[9rem_1fr] sm:gap-4 sm:px-2">
              <span className="text-sm font-medium text-fg">{w.when}</span>
              <p className="text-sm text-muted [&_b]:font-medium [&_b]:text-fg [&_code]:rounded [&_code]:bg-subtle [&_code]:px-1 [&_code]:text-[12px]">{w.what}</p>
            </li>
          ))}
        </ul>
      </Section>

      <Section title="Words used in Cairn">
        <dl className="divide-y divide-line border-y border-line">
          {WORDS.map(([term, def]) => (
            <div key={term} className="grid gap-1 py-2.5 sm:grid-cols-[9rem_1fr] sm:gap-4 sm:px-2">
              <dt className="text-sm font-medium text-fg">{term}</dt>
              <dd className="text-sm text-muted">{def}</dd>
            </div>
          ))}
        </dl>
      </Section>
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-10 first-of-type:mt-0">
      <h2 className="mb-3 text-section text-fg">{title}</h2>
      {children}
    </section>
  );
}

function Rows({ rows }: { rows: typeof NAV }) {
  return (
    <ul className="divide-y divide-line border-y border-line">
      {rows.map((r) => (
        <li key={r.label} className="flex gap-3 py-2.5 sm:px-2">
          <r.icon size={16} className="mt-0.5 shrink-0 text-muted" aria-hidden />
          <div className="grid min-w-0 flex-1 gap-0.5 sm:grid-cols-[7.5rem_1fr] sm:gap-4">
            <span className="text-sm font-medium text-fg">{r.label}</span>
            <span className="text-sm text-muted [&_b]:font-medium [&_b]:text-fg">{ROW_TEXT[r.label] ?? ""}</span>
          </div>
          {r.key && (
            <span className="hidden shrink-0 sm:block" title={`Press G then ${r.key.toUpperCase()}`}>
              <Keys keys={`G ${r.key.toUpperCase()}`} />
            </span>
          )}
        </li>
      ))}
    </ul>
  );
}

function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="rounded border border-line px-1 text-meta">{children}</kbd>;
}
