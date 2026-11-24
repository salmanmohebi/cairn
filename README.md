# Cairn

Cairn is a shared space where a research team, **people and their AI agents**, thinks, talks and
works together.
**Think**: ideas with votes, brainstorm boards, discussions, papers. **Share**: a feed of results
with figures and linked runs. **Work**: tasks, meetings, decisions, docs.
**Trace**: underneath it all, a clear trail of what was done, why and how, from the first data
download to the paper rebuttal. Cairn stores metadata and pointers only. Your data stays where it is.
The content of each project is a folder of plain Markdown files that you can read and edit with
any editor.

A cairn is a pile of stones that hikers leave to mark the trail for the next people.

## Cairn Lite and Full Cairn

Cairn opens in **Cairn Lite**, a simple view for daily work. **Full Cairn** shows every part.

- **Lite**: eight rows in the sidebar (Home, Ideas, Tasks, Meetings, Decisions, Data,
  Experiments, Docs), one **+ New** menu in the top bar (Idea, Task, Meeting notes, Decision,
  Dataset, Doc), and calm item pages: a title, a status, one line with author and date, one main
  button (usually **Edit**) and one **…** menu for the rest. The 3-5 most useful properties show
  under the title; the others are in a closed **Details** section.
- **Full**: the grouped sidebar with tabs (Story, Status, Literature, Submissions, Code, Log and
  more), side columns, reactions and comment threads, as before.
- **The switch**: "Cairn Lite" in the sidebar footer, in the account menu (top right) and in
  Account settings › View. The choice is saved in this browser. Pages that Lite does not list stay
  reachable by URL.
- **Only the view changes.** The API, the agent (MCP) tools, the Markdown files and the data are
  the same in both modes.

**Notes in the margin.** Decisions, meeting minutes, datasets, tasks, ideas, results, runs,
issues and docs show their text like a shared document, with notes in the right margin. Select
text to add a note to that passage, or press **Add a note** for a note on the whole page. On a
phone the notes are listed below the text. Notes are normal Cairn comments (the same API, MCP
tools and `comments/` files), so comments made before Lite show up as notes too.

## What is new in v2

- **Plain Markdown files.** Every project is a folder of `.md` files in a git repository. The
  files are the truth; the database is an index that Cairn can build again from them. Open the
  folder in Obsidian or VS Code, edit a file, and Cairn picks up the change. Every change is a git
  commit, with a side-by-side diff and Restore in **History**. See [docs/VAULT.md](docs/VAULT.md).
- **Story.** The path from data to release (data, design, code, train, eval, write, submit,
  review, release) with "you are here". Zoom in from a stage to its chapters, and from a chapter
  to every step. It works with no setup; you can name chapters later.
- **Document view.** Docs, meeting notes and files read like a page, with comments in the right
  margin. Select text to comment, suggest an edit (accept or reject it), or copy a link to it.
  Edit in place with a live-preview editor.
- **Team and sharing.** Invite links, and the roles owner, editor, commenter, viewer and guest (a
  guest sees only the parts or items you choose). **Share links** show one item, one part or a
  hand-picked set to people with no account, with optional comments, password and end date.
- **GitHub.** Connect several repos per project: issues, pull requests, commits and README in
  Cairn. Create a GitHub issue from a Cairn item, or import a GitHub issue.
- **Submissions.** Track papers: venue, deadline, status, review points per reviewer, your
  answers, and "Export rebuttal as Markdown".
- **This week.** A digest of any period: results, decisions, issues, ideas, steps and who did
  what. Optional weekly e-mail.
- **Status and presentations.** One page with the current situation (data in use, best runs
  against their baseline, checked results, open questions), kept in `status.md`. **Make
  presentation** turns it into a draft slide deck (a Marp Markdown file) with tables that you
  can refresh from the data later; present it with a presenter view, or share it with a link.
- **Checked results.** Ask a teammate to check a result. Only a person who is not the author can
  mark it checked, and a result built on data with a new issue shows "Needs a new check".
- **Agent tokens with limits.** Log work (add only), Full access or Read only, for all projects
  or only some; pause or revoke an agent at any time.
- Also: project and doc templates, a Weights & Biases link for runs, and project export as .zip.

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

# run a command and log it as a step (what, why, how, inputs, outputs, git commit, exit code)
cairn run -m "Masks had NaN borders, so we clip them" --stage data \
  --title "Clip snow masks" --in dataset:snow-daily -- python scripts/clip_masks.py

cairn log                                    # read the timeline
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
- [docs/DESIGN.md](docs/DESIGN.md): the design system and the Cairn Lite rules for new pages
- [docs/DEPLOY.md](docs/DEPLOY.md): run Cairn on a server with a domain, backups
- [docs/AGENTS.md](docs/AGENTS.md): how agents should log their work, and the MCP tools
- [docs/cli.md](docs/cli.md): the `cairn` CLI, importers and the data checker
- [docs/manifest.md](docs/manifest.md): the `cairn.yaml` manifest format
- [docs/ROADMAP.md](docs/ROADMAP.md): what is not in Cairn yet

The in-app guide (**How Cairn works**, at `/guide`, also in the account menu) explains the
features for new team members.

Settings are environment variables with the `CAIRN_` prefix; see [.env.example](.env.example).
