# Project folders (the vault)

Every Cairn project is a folder of plain Markdown files. The files are the truth: the database is
an index that Cairn can delete and build again from the folder. You can open the folder in
Obsidian, VS Code or any editor, change a file and save it. Cairn picks up the change in a few
seconds.

The folders live in `CAIRN_VAULT_DIR` (default `./data/vault`), one folder per project:
`<vault>/<project-slug>/`. Each folder is a git repository: Cairn saves a version a few seconds
after each change (`CAIRN_VAULT_GIT_COMMIT_SECONDS`, default 3, and at least once a minute), with
the person or agent as the author. Writes of different people never share a commit, and each
commit holds the version of the file that its author left (also when someone else changed the
file a second later). The commit message names what happened and ends with
`Cairn-Events: <first>..<last>` (the numbers of the events in it). Only files that Cairn wrote or
read are saved; a file that looks like it holds a secret (a token or a private key) is never
saved in git, and **Settings → Project folder** lists it so you can remove the secret. Tokens
that someone pastes into a text are also removed from the event log
(`[removed: looks like a secret]`), so the log is always saved.

Do not put `CAIRN_VAULT_DIR` inside iCloud Drive, Dropbox, OneDrive or Google Drive: a sync tool
and git in one folder lose or duplicate files. Cairn refuses to start there (set
`CAIRN_VAULT_ALLOW_SYNCED_DIR=true` only if you are sure). Share a project with a git remote
instead. A new project folder gets a `.gitattributes` (the event log merges without conflicts)
and, when it has no `.obsidian/` folder yet, small Obsidian settings that hide `.cairn/`.

Edits made while Cairn is stopped are read when it starts again. If you change a file at the same
moment as someone changes the same item in the app, Cairn keeps both changes when they touch
different fields. When they change the same field, the app's value wins and your version is saved
in `.cairn/conflicts/`, with a note under Settings → Project folder.

## What is in a folder

```
project.md                       name, visibility, members (handle, name, role); body = Start here
README.md                        "How this folder works" (written by Cairn; do not edit)
ideas/0001-mask-clouds.md        numbered items: ideas, tasks, decisions, issues, discussions
tasks/  decisions/  issues/  discussions/
boards/<slug>.md + .canvas       brainstorm boards (Obsidian Canvas: sticky notes and groups)
results/  docs/  meetings/  datasets/  locations/  runs/  annotations/
steps/2026-11/2026-11-18-<title>-<id8>.md   steps, one folder per month
literature/papers/  literature/suggestions/  literature/radar.yaml
story/01-get-the-data-ready.md  story chapters (numbered)
repos/<owner>__<name>.md         connected GitHub repos (the link only, never the GitHub cache)
submissions/<slug>.md            paper submissions with their review points
comments/<same path as the item>.md   all comments on one item
attachments/<id>-<name>.png      figures
.cairn/events.jsonl              the event log (hash chain; do not edit; Cairn only adds lines)
.cairn/versions/<doc id>.jsonl   old versions of docs
.cairn/links.yaml                links of things that have no file of their own (review points)
```

You may add your own Markdown files anywhere else (for example `notes/field-trip.md`). They show
in Files, can be commented on, and are found by search, but they are not items.

Share links are not in the folder: they live only in the database, like invites. Older folders
may have a `shares/` folder; Cairn ignores it (it never reads it, shows it or saves it), and you
may delete it.

Cairn skips files whose name starts with `.` or `~` or ends with `~`, `.swp` or `.tmp` (editor
lock and backup files such as `.#0001-idea.md`).

## One item = one file

```markdown
---
title: Fill cloud gaps with the days before and after
status: testing
owner: lena
tags:
  - data
  - clouds
effort: m
risk: medium
number: 2
votes:
  lena: 1
  tom: 1
created: 2026-11-09T09:34:00Z
created_by: lena
relates:
  - "[[0004-pretrain-on-synthetic-snow-scenes]]"
reactions:
  agree:
    - tom
id: "01M7R7Q2SVRMV8YWS4KSR9YB98"
cairn_type: idea
---

Use the nearest clear days to guess the snow under clouds.

## Motivation

Clouds hide up to 40% of the pixels in spring.
```

- The header between the two `---` lines holds the properties (YAML). The text below is the main
  Markdown field. Extra Markdown fields are `## Motivation`, `## Hypothesis`, `## Context`,
  `## Alternatives`, `## How`, `## Workaround` ... sections.
- People are written by **handle** (`lena`), as listed in `project.md` under `members`. Agents
  are written as `claude-code (for lena)`.
- Links to other items are wikilinks to their file name: `"[[0004-pretrain-on-synthetic-snow-scenes]]"`.
  The v1 form `[[issue:12]]` works too.
- Dates look like `2026-11-18`, times like `2026-11-18T10:32:05Z` (UTC).
- **Keep the `id:` line.** It is how Cairn knows which item a file is. You may rename or move a
  file: the item stays the same.

## What is safe to edit

| Safe | Careful |
|---|---|
| title, status, tags, owner/assignee, dates, the text | `id`, `number`, `cairn_type` (Cairn's own keys) |
| your own extra keys (Cairn keeps them) | files in `.cairn/` (the event log) |
| adding a new file in a known folder | two files with the same `id` (the copy gets a new id) |

Allowed values (Cairn tells you when a value is unknown):

| Type | status | other choices |
|---|---|---|
| idea | raw, discussing, planned, testing, validated, rejected, parked | effort: s, m, l; risk: low, medium, high |
| task | backlog, todo, doing, review, done | priority: low, normal, high |
| decision | proposed, accepted, superseded, rejected | |
| issue | open, confirmed, fixed, wontfix, closed | severity: low, medium, high, critical; kind: data_bug, code_bug, question, erratum, other |
| result | draft, checked, published, retracted | |
| step | planned, running, done, failed, abandoned | stage: data, design, code, train, eval, write, submit, review, release, other |
| run | planned, running, done, failed, discarded | |
| paper | to_read, reading, read, relevant, used, not_relevant | |
| discussion | open, answered, resolved, closed | category: question, proposal, result, announcement, general, review |

## Each type at a glance

Only `title` is required in a new file; Cairn fills in the rest. The examples come from the
fictional demo project (`make demo`). Machine keys (`id`, `number`, `cairn_type`, `created`,
`created_by`) are left out below unless they matter.

**Task** (`tasks/0001-<slug>.md`): `status`, `priority`, `assignee` (a handle), `due` (a date).
The text is the task description.

```markdown
---
title: Ask the data provider about the cloud flag
status: todo          # backlog, todo, doing, review, done
priority: high        # low, normal, high
assignee: tom
---

They should say if cloudy pixels are 0 or missing in 2019-2021.
```

**Decision** (`decisions/0001-<slug>.md`): the text is the decision; `## Context` and
`## Alternatives` are optional sections.

```markdown
---
title: Treat cloudy pixels as missing, never as no-snow.
status: accepted      # proposed, accepted, superseded, rejected
decided_on: 2026-11-11
meeting: "[[2026-11-13-weekly-sync]]"
---

Treat cloudy pixels as missing, never as no-snow.

## Context

Clouds were stored as 0 in the satellite maps.
```

**Issue** (`issues/0001-<slug>.md`): `affects` lists what the problem breaks (the Impact view
follows it); `## Workaround` is optional.

```markdown
---
title: Cloudy pixels are stored as 'no snow' in the satellite maps
status: confirmed     # open, confirmed, fixed, wontfix, closed
severity: high
kind: data_bug
stage: data
affects:
  - "[[satellite-snow]]"
---

In the 2019-2021 files the snow value under a cloud is 0, not missing.

## Workaround

Use the `cloud` band and treat cloudy pixels as missing.
```

**Result** (`results/<slug>.md`): the claim is the title, the text explains it, `evidence`
lists the runs or datasets behind it, `attachments` lists figures (Cairn writes this list when
you upload a figure in the app).

```markdown
---
title: The cloud mask cuts test RMSE by 17%
status: checked       # draft, checked, published, retracted
stage: eval
evidence:
  - "[[unet-cloudmask]]"
  - "[[unet-baseline]]"
---

Test year 2021: RMSE 0.181 with the mask, 0.219 without.
```

**Step** (`steps/<YYYY-MM>/<date>-<slug>-<id8>.md`): what was done. The text is the **why**,
`## How` is the method. Steps are usually written by `cairn run` or an agent, with `command`,
`git_commit` and `inputs` / `outputs`.

```markdown
---
title: Choose the 1 km target grid
status: done          # planned, running, done, failed, abandoned
stage: design
---

All inputs must be put on one grid before we cut tiles.

## How

Compared three grids by area error and file size. EPSG:3035 at 1 km wins.
```

**Run** (`runs/<slug>.md`): one training or evaluation job. The text is the intent (why the run
exists); `config` and `metrics` are maps you may edit.

```markdown
---
title: unet-baseline
status: done          # planned, running, done, failed, discarded
group: unet
config:
  optim:
    lr: 0.001
    epochs: 40
metrics:
  test_rmse: 0.219
derived_from:
  - "[[training-tiles]]"
---

The reference model: plain U-Net on the coarse fields only.
```

**Meeting** (`meetings/<date>-<slug>.md`): plain Markdown notes. Lines under `## Action items`
become tasks and lines that start with `Decision:` become decisions when someone presses
**Extract items** (`- [ ] tom: ...`, `- [ ] Tom Berger: ...` and `@tom` all name the owner).

```markdown
---
title: Weekly sync
date: 2026-11-13
attendees:
  - Lena Novak
  - Tom Berger
---

## Action items
- [ ] tom: ask the data provider about the cloud flag by 2026-11-24

## Decisions
Decision: Treat cloudy pixels as missing, never as no-snow.
```

**Doc** (`docs/<slug>.md`): plain Markdown. `kind` is one of note, report, paper, rebuttal,
readme, other.

**Dataset** (`datasets/<slug>.md`): `status` (active, legacy, deprecated), `role`, `version`,
`license`, a `card:` map (summary, variables, coverage, resolution, format, size, known
limitations) and `pointers:` (where the files are: location, path, kind). The text is the
description. Edit the card freely; let Cairn or `cairn check` keep the pointers.

**project.md**: the project name, description and "Start here" text (the body). The `members`
list is a copy for reading (see "What is not in the files").

**Relations** are lists of wikilinks under these keys: `derived_from`, `produced_by`,
`evidence`, `affects`, `fixes`, `part_of` (story chapter), `relates`, `tracks` (a GitHub
issue), and `mentions`. Cairn writes `mentions` itself from the links in the text; you do
not need to edit it.

## Edit files safely: a short checklist

1. Keep the two `---` lines and the `id:` line. Everything else in the header may change.
2. Use the allowed values (table above). A wrong value is not lost: the app keeps the last good
   value and **Settings → Project folder** shows the line to fix.
3. Write people as handles (`lena`), as listed in `project.md`.
4. To link, type `[[file-name]]` (Obsidian completes it) or `[[issue:12]]`.
5. Save. Cairn reads the file within a few seconds and commits it in git. The author is you when
   you edit in the app, and "Cairn" when you edit outside it. Undo any change from **History**
   (Restore).
6. Do not edit `.cairn/` or `README.md`; Cairn writes them.

You can also edit in the app: **Open file** on any item page, or **Docs → All files**. **New
note** there makes a free Markdown file (for example `notes/field-trip.md`).

## New items by hand

Create `ideas/my-idea.md` with only a title (or only a `# Heading`):

```markdown
---
title: Try a bigger model
---

More layers, same data.
```

Cairn makes it an idea with the next number and default values. It does not change your file
while you write: Cairn waits until nobody saved the file for 30 seconds, then adds only the
`id:` and `number:` lines at the end of the header. Nothing else in your file changes: your
heading stays a heading, your values stay as you typed them. When the app changes the item in
the meantime (for example a vote), Cairn writes that change after the 30 seconds, with the
person who made it as the git author. If you save again during those 30 seconds, your change
and the app's change are merged; neither is lost.

- **Rename or move** a file freely. A file with `id:` stays the same item. A new file without
  `id:` that has the same content as a file that just disappeared is the same item too. Its
  comments file (`comments/<path>.md`) moves with it. Cairn also updates the lists it wrote in
  other files (`mentions:`, `relates:`, ... and `target:` of the comments file) to the new file
  name, so a rebuild still finds the links. Links you typed in a text are not changed.
- **Links in a text:** a `[[file-name]]` you type in the text of a task, result, doc, meeting,
  step or post is a "mentions" link, also after a rebuild of the database.
- **Copies:** when two files have the same `id` or `number`, the older file keeps them (first
  added in git, else the older modification time); the copy gets a new id and number, and Vault
  health says so.
- **Deleting files:** Cairn waits 2 seconds before it deletes the item of a removed file. When
  many files go away in a short time (more than 20, or more than 10% of the folder), Cairn
  deletes nothing and shows a problem on Vault health: put the files back, or use **Rebuild
  index** if you really want to delete them. When a removed file comes back (undo, Obsidian's
  `.trash`, `git checkout`), the links other items had to it come back too.

## Discussions, comments and boards

- A discussion file has the first post as its text. Replies are sections
  `### tom · 2026-11-18 10:32` with a hidden `<!-- post:ID -->` line under the heading. Edit the
  text of a post freely; keep the hidden line. To reply by hand, add a new heading in the same
  form (`### tom · 2026-11-18 10:32`, your handle and the time) and your text under it; Cairn adds
  the hidden line later.
- Comments on an item live in `comments/<same path>.md`: the quoted passage (`> ...`), then
  `**lena** · 2026-11-18 10:32: the comment`. Each comment starts with a hidden
  `<!-- comment:ID -->` line. To comment by hand, add a new line in the same form (your handle,
  the time, then `: ` and the text); write `**lena** · 2026-11-18 10:32 (reply): ...` to reply
  to the comment above (also when the comment above is one you typed by hand). A time in the
  future (for example your local time read as UTC) counts as "now", so your comment stays where
  you typed it.
- A brainstorm board is `boards/<slug>.canvas` (open it in Obsidian Canvas: notes are text cards,
  clusters are groups; move a card into another group to change its cluster) plus
  `boards/<slug>.md` for the question, status and dot votes. A card you add in Obsidian keeps
  its id, size, extra keys and edges; when its id is not Cairn's, `boards/<slug>.md` lists it
  under that id with Cairn's id inside (`notes: {handnode01: {id: 01J...}}`).
- A line in a comment or post that looks like the start of another entry (`**ana** · ...:` or
  `### ana · ...`) is written with a `\` in front, so nobody can add an entry in someone
  else's name by typing it into a comment.

## Story chapters, repos and submissions

A story chapter (`story/04-evaluate-against-the-satellite-maps.md`). The text is the summary.
Items join a chapter with `part_of` in **their own** file:
`part_of: ["[[04-evaluate-against-the-satellite-maps]]"]`.

```markdown
---
title: Evaluate against the satellite maps
status: active          # planned, active, done
stage: eval             # data, design, code, train, eval, write, submit, review, release, other
start: 2026-11-02       # optional
created: 2026-11-17T10:16:00Z
created_by: lena
number: 4
position: 4
id: "01M7RAGWS42QCSDKZSVT5MS1G9"
cairn_type: chapter
---

Test year 2021: RMSE 0.181 with the cloud mask (0.219 before).
```

A connected GitHub repo (`repos/example-lab__snow-model.md`). Only the connection is in the
file; issues, pull requests, commits and the README come from GitHub and stay in the database.
A hand-made file needs only `title: owner/name`.

```markdown
---
title: example-lab/snow-model
default_branch: main
connected_by: lena
auto_import_label: cairn   # only when auto-import is on
url: https://github.com/example-lab/snow-model
created: 2026-11-17T10:20:00Z
created_by: lena
id: "01M7RAGVZ3D4K5P6Q7R8S9T0UV"
cairn_type: repo
---

The model code: data loaders, the U-Net and the evaluation scripts.
```

A paper submission (`submissions/<slug>.md`). The notes come first; each review point is a
`### R1.2 · <category> · <status>` section with the reviewer's text quoted (`> `) and our
response under it. Keep the hidden `<!-- point: ID -->` line; a new point you write by hand may
leave it out.

```markdown
---
title: Downscaling Alpine snow cover with a small U-Net
status: rebuttal
venue: Workshop on Climate ML
deadline: "2026-11-24"
paper: "[[paper-draft]]"
---

Rebuttal is due next week.

<!-- cairn:review-points -->
## Review points

### R1.1 · experiment · done
<!-- point: 01M7RAGWVR9JA0J53W1M3JZX5Q -->

> How does the model do on years with very little snow?

We added 2022, a year with little snow, as a hold-out test.
```

Statuses of a submission: drafting, submitted, under_review, rebuttal, accepted, rejected,
withdrawn, camera_ready, published. Review point categories: clarity, experiment, related_work,
novelty, other. Point statuses: todo, drafted, done, wont_address (plain words like
"won't address" work too).

## When a file has a problem

A file Cairn cannot read (broken YAML, unknown status, a link to nothing) never blocks other
files. Cairn keeps the last good state of the item and lists the file under **Settings → Project
folder** with the line number, for example:

> This file has a problem: status 'doing-it' is unknown — use one of: backlog, todo, doing, review, done (line 3)

A value Cairn cannot use (an unknown status, a typo, a bad date) never resets the item to the
default: the item keeps its last good value (a new file gets the default), and Cairn keeps your
text in the file when it writes the file again (also in `cairn vault export`), until you fix it
or someone sets that field in the app. The note goes away as soon as the file is right again,
also when the app fixed it. `cairn vault lint` prints the same list.

## Commands (on the server)

```bash
cairn vault export   [--project SLUG]   # write every file from the database (safe to repeat)
cairn vault rebuild  [--project SLUG]   # make the database match the folders (files win);
                                        # also reads folders whose project is not in the database
cairn vault status   [--project SLUG]   # folder, git state, files with problems
cairn vault lint     [--project SLUG]   # check every file, change nothing
cairn vault import   PATH [--slug S]    # copy a project folder (from another Cairn) and read it,
                                        # with its git history; a folder in the vault is read in place
```

The same in the app: **Files** (read, comment, edit source, history with side-by-side diff and
Restore) and **Settings → Project folder** (git remote and Push now, Rebuild index, Download
.zip, the list of files with problems).

## What is not in the files

Users, passwords and sessions, API tokens, agents (their names are copied into events),
notifications, follows, the search index, encrypted secrets (GitHub and W&B tokens), share
links, invites, the GitHub cache and presence. They live only in the database: back up the
database too.

**Permissions never come from files.** The `members` list and `visibility` in `project.md` are a
copy for reading. When you change them in the file, nothing changes in the app (also not with
**Rebuild index**), and Vault health says that the file and the app differ. Change members and
visibility in Settings. Only when the project is not in the database at all (a lost database, or
`cairn vault import` of a folder from another server) does Cairn take members and visibility from
`project.md`, as a start.

So the database can be built again from the folders (`cairn vault rebuild`). People are not in
the files, so in a new, empty database Cairn makes a **placeholder account** for each person and
agent that the folder names (members and the authors of events): same id and name, no password,
email `<id>@restored.cairn.local`. Authors, members, assignees, votes and reactions stay, and
the files do not change: `cairn vault export` after the rebuild writes nothing. A placeholder
cannot log in. To give it back to the person, an admin sets a real email and a password:

```bash
python -m cairn.manage set-email <id>@restored.cairn.local lena@example.org
python -m cairn.manage set-password lena@example.org
```

You can also restore the `users` and `agents` tables from a backup first, then run the rebuild.

**Recover after losing the database**, step by step:

1. Stop Cairn. Keep the project folders as they are (make a copy first if you want to be safe).
2. Restore the database from a backup if you have one ([DEPLOY.md](DEPLOY.md), section 6).
   Then start Cairn: it reads the files that changed after the backup by itself. Done.
3. No backup: point `CAIRN_DATABASE_URL` to a new, empty database and run
   `cairn vault rebuild`. It reads every folder in `CAIRN_VAULT_DIR` and prints one line per
   project (and the files with problems).
4. Start Cairn, log in with an admin account (the first account you make, or
   `python -m cairn.manage add-user`), and give the placeholder accounts back to their people
   with `set-email` and `set-password`.
5. Make share links, invites and agent tokens again: they were only in the database.

The event log `.cairn/events.jsonl` is history: Cairn only adds lines to it, and never writes old
lines again. A line of a write that was rolled back moves to `.cairn/events-dropped.jsonl`.

## Decks and status.md

`status.md` (the Status page curation) and the decks in `presentations/` are Markdown files that
Cairn writes from items of many parts of the project. A guest or a share link that sees the
**Files** part does not see them; share a deck by its file to show it. The generated tables and
lists of a deck are in data blocks:

```markdown
[//]: # (cairn:data models sha:1a2b3c4d5e6f)
| Group | Best run | rmse | Baseline | rmse |
|---|---|---|---|---|
| unet | unet-big | 0.3 | baseline-a | 0.5 |
[//]: # (cairn:end)
```

**Refresh from data** (`POST /presentations/refresh`, MCP `refresh_presentation`) shows what
would change first, then replaces a block only when nobody edited it (its text still has the
`sha`). An edited block is kept unless you pick "take new". Text outside the blocks, speaker
notes and the slide order never change.

## How far the format follows SPEC-V2 S.5

SPEC-V2 S.5 ("frozen file format decisions") describes a newer format. Cairn does not write all
of it yet (SPEC-V2 S.5 has a status line per point). Done: no `shares/` folder; permissions and
members are never read from files (only in a restore); the 30-second wait; the mass-delete guard
and the delete delay; the older file keeps a duplicated id or number; Cairn's own `.gitignore`
and `.gitattributes` are committed; `.obsidian/` settings on init; the synced-folder check;
staged paths only, one author per commit, the `Cairn-Events` trailer and the secret scan. Not
yet: files still have
`cairn_type:` and `id:` keys, `created_by:` (not `by:`/`via:`), `created:` with a UTC time,
votes and reactions as maps (`votes: {lena: 1}`, `reactions: {like: [...]}`), one
`.cairn/events.jsonl` with the hash chain (not `.cairn/events/YYYY-MM.jsonl`), step names with
an id suffix, `literature/radar.yaml` and `literature/suggestions/`, attachments named
`<id>-<name>`, `user_id` in the members of `project.md`, link notes inside the wikilink text,
and times in UTC (not the project time zone). This page describes the format Cairn writes today.
