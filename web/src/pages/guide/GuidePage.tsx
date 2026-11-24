import { BadgeCheck, Bot, CalendarRange, ClipboardList, Database, FolderGit2, FolderTree, KeyRound, LayoutTemplate, Link2, LogIn, MessageSquareText, Presentation, Route, Send, UserPlus, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { useMe } from "@/api/core";
import { ButtonLink } from "@/components/Button";
import { Card } from "@/components/Card";
import { PageHeader } from "@/components/PageHeader";
import { PARTS } from "./parts";

const WEEK: { when: string; what: ReactNode }[] = [
  {
    when: "Monday morning",
    what: (
      <>
        Open <b>Home → This week</b>: new results, decisions, issues, ideas and who did what in the last 7 days. Open{" "}
        <b>Status</b> to see where the project stands now: the data in use, the best runs, the main results and the open
        questions.
      </>
    ),
  },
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
        reacts and asks questions in the comments or in a <b>Discussion</b>. Press <b>Request a check</b>: a teammate reads it
        and marks it <b>checked</b>, so everyone knows it is more than a first look.
      </>
    ),
  },
  {
    when: "Friday: group meeting",
    what: (
      <>
        Open <b>Status</b> and press <b>Make presentation</b>. Cairn writes a draft deck from the current data: goal, data, best
        runs against their baseline, results and open questions. Edit the text, then <b>Present</b>. Before the next meeting,{" "}
        <b>Refresh from data</b> updates the tables and keeps your own text.
      </>
    ),
  },
  {
    when: "Friday: new ideas and papers",
    what: (
      <>
        Add an <b>Idea</b> or open a brainstorm board (<b>Ideas → Boards</b>) with sticky notes and dot votes. A new paper goes
        to <b>Literature → Suggestions</b>; someone accepts it and links it to the idea.
      </>
    ),
  },
  {
    when: "Before a deadline",
    what: (
      <>
        Track the paper in <b>Submissions</b>: venue, deadline and status. When reviews come in, add each review point
        (R1.1, R1.2, …), write the answers, and press <b>Export rebuttal as Markdown</b>. A co-author outside the team can read
        the draft through a <b>share link</b>.
      </>
    ),
  },
  {
    when: "Any time: your agent",
    what: (
      <>
        Your own AI agent (Claude Code, Codex, …) connects to Cairn and does the same things for you: reads the context, logs
        steps, reports issues, drafts results. Its work shows as “agent (for You)” in <b>Log → Live</b>. Give it a{" "}
        <b>Log work</b> token: it can add work, but not close, accept or overwrite anything.
      </>
    ),
  },
];

const FIRST_STEPS: { title: string; text: ReactNode }[] = [
  { title: "Log in or join", text: "Use your account, or open the invite link you got: it lets you join, even when sign-up is closed. On a private project you see nothing until you log in." },
  { title: "Open the project", text: "Click it on the projects page. You land on Home: the feed of everything new." },
  { title: "Read “Start here”", text: "On Home, the “Start here” box on the right says what the project is about and what to read first." },
  { title: "Look around", text: "Open Status (where we are now) and Story (how we got here). Then Issues (known data problems), Decisions and Ideas." },
  { title: "Add one thing", text: "Share a result, propose an idea, or comment on a discussion. Use @name to ask someone." },
  { title: "Connect your agent", text: "Optional. Agents → Connect your agent gives a copy-paste setup for Claude Code and Codex, with a token you can limit to one project." },
  { title: "Open the folder", text: "Optional. Every item is a Markdown file. Open the project folder in Obsidian or VS Code and edit there; Cairn picks up the change." },
];

const WORDS: [string, string][] = [
  ["Step", "One thing someone did: a command, a download, a check. It has who, what, why and how."],
  ["Run", "One training or evaluation job. It groups its steps, config and metrics."],
  ["Result", "Something you learned and want to share, with figures and links to the runs behind it."],
  ["Dataset / pointer", "A description of data and where it lives. Cairn never stores the data itself."],
  ["Issue", "A known problem in data or code, with its impact and its fix."],
  ["Decision", "What the team chose, why, and what it replaced."],
  ["Link", "Any item can point to any other, for example [[issue:3]] or [[dataset:era5]]. Links are how Cairn shows impact."],
  ["Chapter", "A part of the Story: a group of steps, runs, results and decisions with a short summary."],
  ["Project folder", "Every item is a Markdown file in one folder per project (a git repository). The folder is the truth; Cairn reads and writes it."],
  ["Share link", "A link that people without an account can open. It shows only what you chose: one item, one part, or items you picked."],
  ["Guest", "A member who sees only some parts or items of a project."],
  ["Handle", "A short name for a person in the project files, for example lena. Use it in files and in meeting notes (“lena: rerun eval”)."],
  ["Submission", "A paper sent to a venue, with its deadline, status, review points and your answers."],
  ["Status", "One page with where the project stands now. Pins and texts are kept in the file status.md."],
  ["Deck", "A presentation: one Markdown file (Marp format) in the presentations folder. Tables made from data can be refreshed."],
  ["Checked", "A result that a teammate (not the author, not an agent) has read and marked as checked."],
  ["Agent token", "The key an AI agent uses. Full access, Log work (add only) or Read only; for all your projects or only some."],
];

/** The v2 features: what they do and where to find them. */
const FEATURES: { icon: LucideIcon; title: string; where: string; text: ReactNode }[] = [
  {
    icon: Route,
    title: "Story: the big picture",
    where: "Story → Path, Map, Numbers",
    text: (
      <>
        The stages from data to release on one path, with “you are here”. Click a stage to see its chapters, and a chapter to
        see every step. It works without any setup; later you can group items into chapters with a short summary (or ask your
        agent to write it). <b>Map</b> shows how things are linked, <b>Numbers</b> shows progress by stage.
      </>
    ),
  },
  {
    icon: ClipboardList,
    title: "Status: where we are now",
    where: "Status",
    text: (
      <>
        The data in use, the best run per group against its baseline, the checked results, the decisions in force, open questions,
        next tasks and papers. No history noise. <b>Pin</b> the items that matter so they show first, choose the metric and the
        baseline, and write a short summary. All of it is kept in the file <code>status.md</code>, which you can also edit by hand.
      </>
    ),
  },
  {
    icon: Presentation,
    title: "Presentations",
    where: "Status → Make presentation, or Docs → Presentations",
    text: (
      <>
        <b>Make presentation</b> on the Status page writes a draft slide deck. <b>Add to presentation</b> on a result, run, dataset,
        decision or chapter adds a slide. A deck is a Markdown file (Marp format) you can edit anywhere. The deck page lists
        things to check before the talk (text that is too long, results not checked yet, data with open issues).{" "}
        <b>Refresh from data</b> updates the generated tables and never changes your own text. <b>Present</b> shows it full
        screen (arrow keys, F for full screen, P for the presenter view with notes and a timer); <b>Print / PDF</b> gives one
        slide per page. A share link shows a deck to people outside the team.
      </>
    ),
  },
  {
    icon: FolderTree,
    title: "Markdown files and Obsidian",
    where: "Docs → All files",
    text: (
      <>
        Every idea, task, result and doc is a plain Markdown file in the project folder. Open the folder in <b>Obsidian</b> or
        VS Code and edit it: Cairn picks the change up in a few seconds. Links are normal <code>[[wikilinks]]</code>, so the
        Obsidian graph works too. Every change is saved in git with who made it, so each file has a <b>History</b> with a
        side-by-side diff and <b>Restore</b>. A file Cairn cannot read (for example a value with <code>: </code> that needs quotes)
        is listed under <b>Settings → Project folder</b> with the line to fix. <b>New note</b> adds a free page;{" "}
        <b>Download .zip</b> gives you the whole folder, and <b>Push now</b> copies it to a private git remote.
      </>
    ),
  },
  {
    icon: MessageSquareText,
    title: "Notes and comments in the margin",
    where: "Docs, meetings, decisions, data, tasks, ideas and more",
    text: (
      <>
        Select text and choose <b>Comment</b> (in Cairn Lite: <b>Add a note</b>), <b>Suggest edit</b> or{" "}
        <b>Copy link to here</b>. Notes show in the right margin next to the text. In Cairn Lite, <b>Add a note</b> at the
        top of the margin adds a note on the whole page, and on a phone the notes are listed below the text. Notes and
        comments are the same thing, so both modes show them. A suggested edit shows old → new; an editor can{" "}
        <b>Accept</b> it. Resolve a note when it is done. <b>Edit</b> changes the text in place; in Full Cairn,{" "}
        <b>Print</b> saves it as a PDF.
      </>
    ),
  },
  {
    icon: FolderGit2,
    title: "GitHub",
    where: "Code",
    text: (
      <>
        Connect one or more repos: you see their issues, pull requests, commits and README. Press <b>Create GitHub issue</b> on
        a Cairn issue, task or idea, or import a GitHub issue into Cairn. Add your GitHub token in your account settings. Steps
        logged with <code>cairn run</code> keep the git commit, so a run page can show how to run it again.
      </>
    ),
  },
  {
    icon: UserPlus,
    title: "Invites and roles",
    where: "Settings → Members and sharing",
    text: (
      <>
        Send an invite link to people who should join the project; it works even when sign-up is closed, and it expires. Roles: <b>owner</b>,{" "}
        <b>editor</b>, <b>commenter</b> (can comment and vote, not edit), <b>viewer</b>, and <b>guest</b> (sees only the parts or
        single items you choose, in a private project).
      </>
    ),
  },
  {
    icon: Link2,
    title: "Share links",
    where: "Share button, or Settings → Members and sharing",
    text: (
      <>
        For people outside the team, with no account: share one item, one part of the project (for example Results or Story), or
        items you pick by hand. You can allow comments, set an end date and a password, and see how often it was opened. Links
        to things you did not share show as “private item”.
      </>
    ),
  },
  {
    icon: BadgeCheck,
    title: "Checked results",
    where: "Results → a result → Request a check",
    text: (
      <>
        Ask a teammate to check a result. Only a person who is not the author can mark it <b>checked</b>; agents never can. If an
        issue is found later in the data behind it, the result shows <b>Needs a new check</b>, on Status and on the slides too.
      </>
    ),
  },
  {
    icon: KeyRound,
    title: "Agent tokens",
    where: "Agents → Connect your agent",
    text: (
      <>
        Each agent gets its own token. Choose <b>Log work</b> (adds steps, runs, draft results, issues and comments; never
        closes, accepts or overwrites), <b>Full access</b> (everything you can do) or <b>Read only</b>. A token can be limited
        to some projects, can expire, and can be paused or revoked at any time on the Agents page.
      </>
    ),
  },
  {
    icon: Send,
    title: "Submissions and rebuttal",
    where: "Submissions",
    text: <>Deadlines and status of each paper. Review points per reviewer with your answers and a progress bar; export the rebuttal as Markdown. Answers that are still drafts are marked, so an unchecked draft is not sent by mistake.</>,
  },
  {
    icon: CalendarRange,
    title: "This week",
    where: "Home → This week",
    text: <>A summary of any week: results, decisions, issues opened and fixed, ideas, steps per stage, who did what, and deadlines. If your server sends e-mail, you can get it every Monday.</>,
  },
  {
    icon: LayoutTemplate,
    title: "Templates and W&B",
    where: "New project, New doc, Runs",
    text: (
      <>
        Start a project from the <b>ML research</b> template, and a doc from templates like meeting notes, experiment report,
        paper draft or rebuttal. With your Weights &amp; Biases key, a run can <b>Fetch from W&amp;B</b> its metrics and
        config.
      </>
    ),
  },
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

      <section aria-labelledby="guide-lite">
        <h2 id="guide-lite" className="mb-1 text-base font-semibold text-fg">
          Cairn Lite and Full Cairn
        </h2>
        <p className="max-w-3xl text-sm text-muted">
          Cairn starts in <b>Cairn Lite</b>: a simple view with eight places in the sidebar (Home, Ideas, Tasks, Meetings,
          Decisions, Data, Experiments and Docs), a <b>+ New</b> button at the top, and calm item pages. On decisions, meeting
          notes, datasets, docs and other items you can select text and add a <b>note</b> next to it, like comments in a shared
          document; <b>Add a note</b> adds one for the whole page. Home shows where the project stands and what changed. To see
          every part of Cairn (Story, Status, Literature, Submissions, Code, the Log and more), turn off the <b>Cairn Lite</b>{" "}
          switch at the bottom of the sidebar, in your account menu, or in Account settings. Only the view changes: your data,
          files and agent tools are the same in both. The choice is saved in this browser.
        </p>
      </section>

      <section>
        <h2 className="mb-1 text-base font-semibold text-fg">The four parts of a project</h2>
        <p className="mb-4 text-sm text-muted">
          In Full Cairn, the left sidebar of every project has these four parts: the rows at the top (Share), then Think, Work and Trace. Some
          rows have tabs, for example Story → Path, Map and Numbers. Press{" "}
          <kbd className="rounded border border-line px-1 text-meta">[</kbd> to make the sidebar small, and again to open it.
        </p>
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
        <h2 className="mb-1 text-base font-semibold text-fg">More you can do</h2>
        <p className="mb-4 text-sm text-muted">What each feature does, and where to find it in a project.</p>
        <div className="grid gap-4 sm:grid-cols-2">
          {FEATURES.map((f) => (
            <Card key={f.title}>
              <div className="flex items-center gap-2">
                <f.icon size={18} className="shrink-0 text-accent" aria-hidden />
                <h3 className="font-semibold text-fg">{f.title}</h3>
              </div>
              <p className="mt-0.5 text-xs text-muted">Where: {f.where}</p>
              <p className="mt-2 text-sm text-muted [&_b]:font-medium [&_b]:text-fg">{f.text}</p>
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
            <code className="rounded bg-subtle px-1 text-[12px]">@name</code> in any text. Story → Map and the Impact tab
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
