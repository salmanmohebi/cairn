# Cairn

Cairn is a shared space where a research team, **people and their AI agents**, plans, discusses
and records its work: ideas with votes and open questions, tasks, meeting notes, decisions, data
and its issues, experiments (results, runs and the steps behind them) and docs. Underneath it all
is a clear trail of what was done, why and how, from the first data download to the paper
rebuttal. Cairn stores metadata and pointers only. Your data stays where it is. The content of
each project is a folder of plain Markdown files that you can read and edit with any editor.

A cairn is a pile of stones that hikers leave to mark the trail for the next people.

## One design, two menus

Every page has one simple design: a title, a status, one line with author and date, one main
button (usually **Edit**) and one **…** menu for the rest. The 3-5 most useful properties show
under the title; the others are in a closed **Details** section. Comments sit in the right margin,
next to the text.

- **Cairn Lite** (the default): eight rows in the sidebar: Home, Ideas, Tasks, Meetings,
  Decisions, Data, Experiments, Docs.
- **Full Cairn**: the same eight rows, plus Literature, Submissions, Log and Code.
- **The switch**: "Cairn Lite" in the sidebar footer. The choice is saved in this browser. The
  four Full pages also open by URL in Lite.
- **Only the menu changes.** The pages, the API, the agent (MCP) tools, the Markdown files and
  the data are the same in both.

The top bar is the same everywhere: project switcher, Search, **+ New** (Idea, Question, Task, Meeting
notes, Decision, Dataset, Data issue, Result, Doc), notifications and your account menu (Help, Theme).

**Comments in the margin.** Decisions, meeting minutes, datasets, tasks, ideas, results, runs,
issues and docs show their text like a shared document, with comments in the right margin. Select
text to comment on that passage, or press **Add a comment** for the whole page. On a phone the
comments are listed below the text. They are normal Cairn comments (the same API, MCP tools and
`comments/` files).

## What Cairn does

- **Plain Markdown files.** Every project is a folder of `.md` files in a git repository. The
  files are the truth; the database is an index that Cairn can build again from them. Open the
  folder in Obsidian or VS Code, edit a file, and Cairn picks up the change. Every change is a git
  commit, with a side-by-side diff and Restore in **History**. See [docs/VAULT.md](docs/VAULT.md).
- **Home** shows where the project stands (summary, data in use, best results, open questions),
  what needs you (with agent proposals to Accept or Decline: "Waiting for you"), **Doing now**
  (running steps and runs, agent work sessions, tasks in Doing with the agent's state) and what
  changed since your last visit. The **Inbox** has Done, Snooze and Save, and an optional e-mail.
- **Experiments.** `cairn run` makes a run, logs the step (command, git commit, exit code, the
  experiment's Python), saves the metrics, the end of the output and the uncommitted changes, and
  marks the run done, failed or "killed (time limit or preempted)". Pick 2-8 runs to **Compare**
  (seeds fold into "0.176 ± 0.003", changes against the group's baseline, copy as Markdown, LaTeX
  or CSV). "How to rerun" gives the exact lines. The version of each dataset a run used is
  pinned, so a later change shows "Data changed since this run".
- **One trust chip.** Every result and run shows one computed chip: "Checked by Tom", "Needs a
  new check: edited after check" (or data issue, data changed), "Made by agent, not reviewed",
  "Not checked". A check pins the version it approved; a result without evidence stays a draft;
  a result that did not work is kept too ("Did not work").
- **Docs with live numbers.** `![[run:<name>]]`, `[[run:<name>#metric]]` and a `cairn-runs`
  table show numbers from the runs, with the trust chip; "Freeze numbers" makes them plain text.
  Meetings can follow up the last one ("Open from last time", "Since last time"), and a reply
  can be marked as the answer of a comment thread.
- **Data and issues.** Datasets with their lineage and data locations; an issue lists every run,
  result and dataset it affects.
- **Team and sharing.** Invite links, and the roles owner, editor, commenter, viewer and guest (a
  guest sees only the parts or items you choose). **Share links** show one item, one part or a
  hand-picked set to people with no account, with optional comments, password and end date.
- **Full Cairn rows.** **Literature** (papers, with suggested papers from people and agents),
  **Submissions** (venue, deadline, review points and your answers, "Export rebuttal as
  Markdown"), **Log** (everything that happened, day by day) and **Code** (GitHub repos; connect
  one in Project settings › GitHub).
- **Agent tokens with limits.** Log work (add only), Full access or Read only, for all projects
  or only some; pause or revoke an agent at any time. Create calls (MCP and REST) take a
  `client_key`, so a retry never makes a second item.
- Also: project and doc templates, a Weights & Biases link for runs, and project export as .zip.

**Removed in the simplification (data kept).** Story (path, map, numbers), the Status page,
presentations, brainstorm boards, the weekly digest ("This week"), the literature radar, the live
log and stages view, reactions, presence, annotations and calendar feeds are gone from the app.
Their Markdown files stay in the project folder (visible under **Docs › All files**), their
database tables stay, and old URLs open the page that holds them now (for example `/status` and
`/story` open Home, `/boards` opens Ideas, `/presentations` opens the presentations folder).

## Quick start (local)

You need [uv](https://docs.astral.sh/uv/) and Node.js 22+.

```sh
make install      # uv sync + npm install
make demo         # optional: a fictional demo project (log in as demo@example.org / demo-password)
make dev          # backend on http://127.0.0.1:8810, web app on http://localhost:5181
```

Open http://localhost:5181 and sign up. The first account becomes the server admin.

Developer commands: `make test` (pytest), `make check` (ruff, TypeScript check, web build).

## Self-host with Docker

The image runs in **production mode**: it refuses to start without a strong
`CAIRN_SECRET_KEY` (32+ characters) and an `https://` base URL, sign-up is closed (invite only),
and it uses one worker. Follow [docs/DEPLOY.md](docs/DEPLOY.md) step by step: secrets, admin
account, start, a test restore, then Caddy for HTTPS.

To try the image on your laptop, see section 9 of DEPLOY.md ("Try it on your laptop",
`CAIRN_ENV=dev`). Demo data: `docker compose exec cairn python -m cairn.demo`.

- `make docker-smoke` builds the image and checks it end to end (uid 10001, healthy, demo,
  backup and restore into a fresh volume). It removes only what it made.
- `python -m cairn.backup run|list|restore` makes and restores backups (database, figures and
  project folders with their git history). The compose file has a daily `backup` service.

## Connect an agent (MCP)

Agents are members of the team. Each agent has its own token and always acts for a person, and
Cairn shows both ("claude-code (for Sara)").

1. In Cairn, open **Agents**, create an agent (for example `claude-code`) and a token. Copy the
   token: it is shown only once. New agent tokens can only **log work** (steps, runs, draft
   results, issues, comments). Choose "Full" access only when the agent must change or close
   things.
2. Add the MCP server. For Claude Code:

   ```sh
   export CAIRN_TOKEN=cairn_...     # keep the token out of your shell history
   claude mcp add --transport http cairn https://cairn.example.org/mcp \
     --header "Authorization: Bearer ${CAIRN_TOKEN}"
   ```

   The **Connect your agent** page in Cairn has ready-to-copy settings for Claude Code, Codex,
   Cursor and other MCP clients.
3. Tell the agent how to log its work: copy the snippet from [docs/AGENTS.md](docs/AGENTS.md)
   into your `CLAUDE.md` or `AGENTS.md`.

## CLI quick start

```sh
uv tool install .            # from a clone of this repo; installs the `cairn` command
cairn login --url https://cairn.example.org --project snow-demo   # asks for a token
cairn whoami

# run a command as a run in Experiments: logs the step (what, why, how, inputs, outputs,
# git commit, exit code) and marks the run done or failed
cairn run -m "Masks had NaN borders, so we clip them" --stage data \
  --title "Clip snow masks" --in dataset:snow-daily -- python scripts/clip_masks.py

cairn run --group lstm --seed 2 --config lr=0.001 -- python train.py   # seeds fold into one row
cairn run --no-run -m "Fetch the raw files" -- ./fetch.sh   # only a step, no run
cairn log                                    # read the log
cairn issue report "Snow cover is 0 over glaciers in 2003" --affects dataset:snow-daily
cairn import minutes notes/meetings.md       # also: papers, git, hydra, manifest
cairn check                                  # check that data pointers still exist
```

All commands: [docs/cli.md](docs/cli.md).

## Documentation

- [docs/SPEC.md](docs/SPEC.md) and [docs/SPEC-V2.md](docs/SPEC-V2.md): what Cairn is and does
  (the contract; v2 wins where they differ)
- [docs/VAULT.md](docs/VAULT.md): the project folders: file format, safe hand edits, rebuild
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how the code is organized
- [docs/DESIGN.md](docs/DESIGN.md): the design system and the rules for new pages
- [docs/DEPLOY.md](docs/DEPLOY.md): run Cairn on a server with a domain, backups
- [docs/AGENTS.md](docs/AGENTS.md): how agents should log their work, and the MCP tools
- [docs/cli.md](docs/cli.md): the `cairn` CLI, importers and the data checker
- [docs/manifest.md](docs/manifest.md): the `cairn.yaml` manifest format
- [docs/ROADMAP.md](docs/ROADMAP.md): what is not in Cairn yet

The in-app guide (**How Cairn works**, at `/guide`, also under Help in the account menu)
explains the sidebar and the agents for new team members.

Settings are environment variables with the `CAIRN_` prefix; see [.env.example](.env.example).
