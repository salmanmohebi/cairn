# Cairn

Cairn is a shared space where a research team, **people and their AI agents**, keeps one honest
record of its work:

- **Done**: what was done, why and how, by whom (a person, or "claude-code (for Sara)"), with
  the checks that say which results you can trust.
- **Doing**: what people and agents work on right now, and what waits for a person.
- **The chain data → runs → results**: which data version a run used, which runs back a
  result, and what a data bug breaks.

People use the web app; agents use the MCP server and the `cairn` CLI. Both see the same record.
Cairn stores metadata and pointers only: your data stays where it is. Each project is a folder of
plain Markdown files in git that you can read and edit with any editor (Obsidian, VS Code).

A cairn is a pile of stones that hikers leave to mark the trail for the next people.

## A short tour

| Where | What you see and do | The agent's twin |
|---|---|---|
| **Home** | **For you** (your checks, mentions, failed runs, and **To approve**: agent proposals with Accept / Decline), **Doing now** (running steps and runs, agent work sessions, tasks in Doing with the agent's state), **Where we stand** (data now, best run per group, results and where they come from) and **What changed** since your last visit. A new member gets a short first-week list. | `briefing`, `doing_now`, `waiting_for_you` |
| **Experiments** | Results, runs and steps. `cairn run` makes a run with its commit, uncommitted changes, environment, metrics and the end of its output. Pick 2-8 runs to **Compare** (seeds fold into "0.176 ± 0.003", deltas against the group baseline, copy as Markdown, LaTeX or CSV). **How to rerun** gives the exact lines. A run that misses its heartbeats for 30 minutes (or, without heartbeats, has no sign of life for 48 h) shows "Lost?". The runs box takes a query (`lr<0.01 val_rmse<0.2`) and the **…** menu downloads the runs as CSV. | `register_run`, `find_runs`, `compare_runs`, `get_rerun`, `runs_now`; `cairn run`, `cairn runs`, `cairn rerun` |
| **Trust chip** | One computed chip on every result and run: "Checked by Tom", "Needs a new check: edited after check" (or evidence changed, data issue, data changed), "Made by agent, not reviewed", "Not checked". A check pins the version it approved. A result without evidence stays a draft. A result that did not work is kept too (outcome "negative": "Did not work"). | `get_trust`, `review_result`, `request_check`, `amend_result`; `cairn result review` |
| **Data** | Datasets with lineage and locations, and their issues. The version each run used is pinned, so a later change shows "Data changed since this run". A dataset page shows its chain: the runs that used it (and which version) and the results built on them. An issue lists every run, result and dataset it affects. | `add_dataset`, `add_pointer`, `report_issue`, `impact`; `cairn check` |
| **Meetings, Decisions, Tasks, Ideas** | Meeting notes that follow up the last meeting ("Open from last time", "Since last time"); extract tasks and decisions; decisions with their reason; one task board; ideas with votes and open questions. A reply can be marked as the answer to a question. | `create_meeting_notes(follow_up_of="last")`, `record_decision`, `update_task(state=…)`, `mark_answer` |
| **Docs** | Docs with **live numbers**: `![[run:<name>]]`, `[[run:<name>#metric]]` and a `cairn-runs` table, with the trust chip. "Freeze numbers" makes them plain text. Every file of the project folder, with History. | `read_doc`, `append_to_doc`, `check_doc_numbers`, `freeze_doc_numbers` |
| **Agents & tokens** (sidebar footer) | Connect an agent, make a personal token, set its token limits and the project's Rules for agents. Each **work session** of an agent is one card (steps, runs, results, file changes, wrap-up note) that a person marks reviewed. Draft an AI-use statement for a paper. | `wrap_up_session`, `list_sessions`, `draft_ai_statement` |
| **Inbox** (the bell) | Needs you / To approve / Everything else / Saved / Done. Every row: Done, Snooze, Save, with Undo. Optional e-mail of your own unread items (Account › E-mail me: off, daily, right away). | `get_notifications` |

Small things on every page: one quiet line "Missing: license, location" under the title when the
record has a gap (each word links to the fix; agents get `whats_missing`), "Has this been tried?"
under a new title (`similar_items`), keyboard keys (`?` lists them), and Undo instead of "Are you
sure?".

## One design, two menus

Every page has one simple design: a title, a status, one line with author and date, one main
button (usually **Edit**) and one **…** menu for the rest. The 3-5 most useful properties show
under the title; the others are in a closed **Details** section. Comments sit in the right margin,
next to the text, like in Google Docs (on a phone, below the text).

- **Cairn Lite** (the default): eight rows in the sidebar: Home, Ideas, Tasks, Meetings,
  Decisions, Data, Experiments, Docs.
- **Full Cairn**: the same eight rows, plus Literature, Submissions, Log and Code.
- **The switch**: "Cairn Lite" in the sidebar footer. The choice is saved in this browser. The
  four Full pages also open by URL in Lite.
- **Only the menu changes.** The pages, the API, the agent (MCP) tools, the Markdown files and
  the data are the same in both.

The top bar is the same everywhere: project switcher, Search, **+ New** (Idea, Question, Task,
Meeting notes, Decision, Dataset, Data issue, Result, Doc), the bell and your account menu (Help,
Theme).

## Agents: the recommended loop

```text
briefing  ->  start_step  ->  cairn run -- python train.py  ->  finish_step  ->  share_result
(what is      (say what and    (one run per job: commit,        (outcome,        (claim + evidence,
 going on,     why, before      data versions, metrics,          outputs)          then request_check)
 rules)        you start)       output; asks before a repeat)
```

End with `check_my_session` (what is still open, with the fix for each item) and
`wrap_up_session(note, next=[...])`: the next agent of the same person reads the `next` list in
its briefing. With the hooks of `cairn agent setup` the briefing and the wrap-up happen by
themselves. Agents log steps, runs, comments, issues and draft results
freely. Only changes to the shared record wait for a person (**To approve**): proposed decisions,
suggested edits of someone's text, suggested papers, draft results, drafted rebuttal answers and
GitHub issue drafts. Only a person who is not the author can mark a result checked. Details:
[docs/AGENTS.md](docs/AGENTS.md).

## More of what Cairn does

- **Plain Markdown files.** The files are the truth; the database is an index that Cairn can
  build again from them. Edit a file in Obsidian and Cairn picks up the change. Every change is a
  git commit, with a side-by-side diff and Restore in **History**. New data of this round (data
  versions, check hashes, outcomes, follow-ups, answers, agent sessions) is in the files too.
  See [docs/VAULT.md](docs/VAULT.md).
- **Connections.** Every item page has a Connections panel (List | Graph): "How we got here"
  for a result or decision (what it rests on, down to the raw data), "What depends on this" for
  data and issues ("What does this break?"), "For and against" for an idea or question
  (results that support, contradict or inform it). A fixed layout, never a moving hairball.
  Evidence links can carry a stance; items that rest on a problem (open issue, retracted result,
  changed data) say "Needs a new check" with the cause; agent links stay dashed until a person
  confirms them. Home
  lists the **loose ends** (a result with one run, an idea nobody tested, ...), each with one
  action and Ignore. Agents get the same: `trace`, `set_stance`, `gaps` and `cairn trace`.
  No global map page: open the project folder in Obsidian, and its graph view (coloured by
  Cairn's `.obsidian/graph.json`) is the brain map of the whole project.
- **Team and sharing.** Invite links, and the roles owner, editor, commenter, viewer and guest (a
  guest sees only the parts or items you choose). **Share links** show one item, one part or a
  hand-picked set to people with no account, with optional comments, password and end date.
- **Full Cairn rows.** **Literature** (papers, with suggested papers from people and agents;
  papers an agent adds are looked up first), **Submissions** (venue, deadline, review points and
  your answers, "Export rebuttal as Markdown"), **Log** (everything that happened, day by day)
  and **Code** (GitHub repos; connect one in Project settings › GitHub).
- **Agent tokens with limits.** Log work (add only), Full access or Read only, for all projects
  or only some; pause or revoke an agent at any time. Each project has one **Agents & tokens**
  page (sessions, agents, your tokens for this project, rules for agents); the account menu has
  **Agents and tokens (all projects)**. Create calls (MCP and REST) take a
  `client_key`, so a retry never makes a second item.
- **Day one.** Start from a fictional example project (clearly labelled, deletable) when you make
  a new project.
- **Search filters.** The search box, `cairn search` and the MCP `search` take filters next to
  words: `type:run by:me is:open since:7d` (also `agent:`, `until:`, `on:`, `is:negative`,
  `is:checked`, `is:needs-check`, `is:unchecked`, `is:lost`). A bad filter says why.
- **One alert per run group.** Failed runs of a group fold into one bell item ("3 failed: OOM 2,
  killed 1; 2 still running"), and you hear "sweep finished" when the last run of the group ends.
- **New here?** A person or agent new to a project gets a short primer (Start here, key decisions,
  data in use, best runs, open issues, the last 7 days): a card on Home, `briefing(primer=true)`
  and `cairn brief --primer`.
- **Handover.** When a member leaves, Cairn lists their open work (tasks, issues, ideas, running
  steps, datasets, unchecked results, agent tokens) and hands it to another member in one step,
  with a "Handover" doc. Also `cairn handover` and the MCP tool `handover` (read only).
- **Export with history.** Project settings › Advanced › "Download with history" (or
  `cairn export --history`): the folder, its git history as a bundle, runs and results as CSV,
  the papers as BibTeX, and the restore steps.
- **Notebooks.** `cairn-client` (`uv pip install ./clients/python`) records a run from a Python
  script or notebook (`with cairn.run(...)`, or the `%%cairn_run` cell magic), offline too. See
  [docs/notebook.md](docs/notebook.md).
- Also: project and doc templates, a Weights & Biases link for runs, and project export as .zip.

**Removed in the simplification (data kept).** Story (path, map, numbers), the Status page,
presentations, brainstorm boards, the weekly digest ("This week"), the literature radar, the live
log and stages view, reactions, presence, annotations and calendar feeds are gone from the app.
Their Markdown files stay in the project folder (visible under **Docs › All files**), their
database tables stay, and old URLs open the page that holds them now (for example `/status` and
`/story` open Home, `/boards` opens Ideas, `/presentations` opens the presentations folder).

## Quick start for a team

1. **One person runs the server.** For a team, use Docker on a server with a domain
   ([docs/DEPLOY.md](docs/DEPLOY.md)). To try it on a laptop: `make install && make dev` (below),
   or `uv tool install .` and `cairn serve` in an empty folder (it makes `./data` with the database
   and the project folders).
2. **Sign up.** The first account is the server admin. Create a project (or start from the
   fictional example project).
3. **Invite the team.** In the project, **Settings › Members and sharing** › invite link, with a
   role (owner, editor, commenter, viewer, guest). Each link is for one person; they sign up with
   it and join with that role.
4. **Each person installs the CLI** (`uv tool install .` in a clone of this repo), creates a
   personal token (in the project: **Agents & tokens** › **New personal token**) and runs
   `cairn login --url <server> --project <slug>`.
5. **Each person connects their agent** in their code repo: `cairn agent setup` (see below).
6. **Work.** Run jobs with `cairn run -m "why" -- python train.py`; share results, write meeting
   notes and review agent work in the web app. Every item is also a Markdown file in the
   project folder (`data/vault/<slug>/`), a git repository you can open in Obsidian.

## Quick start (local)

You need [uv](https://docs.astral.sh/uv/) and Node.js 22+.

```sh
make install      # uv sync + npm install
make demo         # optional: a fictional demo project (log in as demo@example.org / demo-password)
make dev          # backend on http://127.0.0.1:8810, web app on http://localhost:5181
```

Open http://localhost:5181 and sign up. The first account becomes the server admin.

Developer commands: `make test` (pytest), `make check` (ruff, TypeScript check, web build),
`make e2e` (the end-to-end checks of [docs/CHECKLIST.md](docs/CHECKLIST.md) against a real
server that it starts itself on port 9040).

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

## Connect your agent: `cairn agent setup`

Agents are members of the team. Each agent has its own token and always acts for a person, and
Cairn shows both ("claude-code (for Sara)").

The quickest way, in your code repo (after `uv tool install .` in a clone of Cairn):

```sh
cairn login --url https://cairn.example.org      # your personal token, once
cairn agent setup --client claude-code --project snow-demo   # or codex, cursor; --dry-run first
```

It makes an agent token with your login (kept in the OS keychain or `~/.config/cairn/`, never
in the repo), adds the MCP server with the 22 core tools (`/mcp?tools=core`), installs hooks
(briefing at session start, one reminder before stopping with open work, an automatic note at
session end) and adds the agent rules to `CLAUDE.md`. Running it twice changes nothing;
`cairn agent remove` undoes it. Details: [docs/AGENTS.md](docs/AGENTS.md).

By hand:

1. In Cairn, open **Agents & tokens** › **Connect your agent**, create an agent (for example
   `claude-code`) and a token. Copy the token: it is shown only once. New agent tokens can only
   **log work** (steps, runs, draft results, issues, comments). Choose "Full" access only when
   the agent must change or close things.
2. Add the MCP server. For Claude Code:

   ```sh
   export CAIRN_TOKEN=cairn_...     # keep the token out of your shell history
   claude mcp add --transport http cairn "https://cairn.example.org/mcp?tools=core" \
     --header "Authorization: Bearer ${CAIRN_TOKEN}"
   ```

   The **Connect your agent** page in Cairn has ready-to-copy settings for Claude Code, Codex,
   Cursor and other MCP clients. `?tools=core` loads 22 tools; more sets are `review`, `data`,
   `docs`, `meetings`, `github` (`?tools=core,review`); no `tools` = all tools.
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
cairn doing                                  # who works on what now (people and agents)
cairn rerun <run-id>                         # the exact lines to run a run again
cairn missing                                # what the record lacks, and how to fix it
cairn trace result:<id>                      # how we got here (--down: what depends on it)
cairn gaps                                   # loose ends you could take
cairn result review <result-id>              # trust chip and number check before a check
cairn log                                    # read the log
cairn issue report "Snow cover is 0 over glaciers in 2003" --affects dataset:snow-daily
cairn import minutes notes/meetings.md       # also: papers, git, hydra, manifest
cairn import papers refs.bib                 # BibTeX or CSL-JSON; keeps the citekeys
cairn numbers --doc paper-numbers --tex -o numbers.tex --strict   # live numbers as LaTeX macros
cairn brief --short                          # the agent briefing (also: cairn wrap-up, cairn agent check)
cairn brief --primer                         # the project in short, for someone new
cairn check                                  # check that data pointers still exist

# the daily loop without the web app (also for agents that have only a shell)
cairn note "Clipped the masks" --on dataset:snow-daily
cairn search "cloud mask"
cairn search snow type:run is:open since:7d   # filters: type: by: agent: is: since: until: on:
cairn task ls --mine                         # also: task add, task claim, task done
cairn decide "Use the 2020 split" -m "2021 has too many cloud gaps"
cairn runs --where "lr<0.01 val_rmse<0.2"    # find runs; runs export -o runs.csv
cairn result add "U-Net beats the baseline" --group unet --best val_rmse
cairn sync                                   # send what waited in the local outbox (no network)
cairn open result:<id>                       # the item's web address
cairn export --history -o snow.zip           # the project folder, git history, CSV tables, BibTeX
cairn handover lena --to tom --remove        # hand over Lena's open work, then remove her
```

All commands: [docs/cli.md](docs/cli.md).

### Notebook quick start

```sh
uv pip install "./clients/python[notebook]"   # cairn-client (Python 3.9+, httpx) and IPython
```

```python
import cairn_client as cairn                    # finds Cairn like the CLI: CAIRN_* or cairn login

with cairn.run(name="baseline", group="sweep-1", config={"lr": 0.1}, why="first baseline") as r:
    r.log(rmse=0.81)                            # metrics
    r.save("fig.png")                           # a file the run made
print(r.url)
```

In Jupyter: `%load_ext cairn_client`, then start a cell with `%%cairn_run --name baseline`.
Without network the run waits in the outbox; `cairn sync` (or `python -m cairn_client sync`)
sends it. Example notebook: [examples/notebook_quickstart.ipynb](examples/notebook_quickstart.ipynb).
Details: [docs/notebook.md](docs/notebook.md).

## Documentation

- [docs/SPEC.md](docs/SPEC.md) and [docs/SPEC-V2.md](docs/SPEC-V2.md): what Cairn is and does
  (the contract; v2 wins where they differ)
- [docs/VAULT.md](docs/VAULT.md): the project folders: file format, safe hand edits, rebuild
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how the code is organized
- [docs/DESIGN.md](docs/DESIGN.md): the design system and the rules for new pages
- [docs/DEPLOY.md](docs/DEPLOY.md): run Cairn on a server with a domain, backups
- [docs/AGENTS.md](docs/AGENTS.md): how agents should log their work, and the MCP tools
- [docs/cli.md](docs/cli.md): the `cairn` CLI, importers and the data checker
- Notebooks and Python scripts: [docs/notebook.md](docs/notebook.md) (`cairn-client`,
  `uv pip install ./clients/python`)
- [docs/manifest.md](docs/manifest.md): the `cairn.yaml` manifest format
- [docs/ROADMAP.md](docs/ROADMAP.md): what is not in Cairn yet
- [docs/CHECKLIST.md](docs/CHECKLIST.md): the 54 "must work" scenarios plus 8 for 0.2.0, their status, and `make e2e`

The in-app guide (**How Cairn works**, at `/guide`, also under Help in the account menu)
explains the sidebar and the agents for new team members.

Settings are environment variables with the `CAIRN_` prefix; see [.env.example](.env.example).
