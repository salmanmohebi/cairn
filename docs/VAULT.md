# Project folders (the vault)

Every Cairn project is a folder of plain Markdown files. The files are the truth: the database is
an index that Cairn can delete and build again from the folder. You can open the folder in
Obsidian, VS Code or any editor, change a file and save it. Cairn picks up the change in a few
seconds.

The folders live in `CAIRN_VAULT_DIR` (default `./data/vault`), one folder per project:
`<vault>/<project-slug>/`. Each folder is a git repository: Cairn saves a version a few seconds
after each change (`CAIRN_VAULT_GIT_COMMIT_SECONDS`, default 3, and at least once a minute), with
the person or agent as the author. Only files that Cairn wrote or read are saved; a file that
looks like it holds a secret (a token or a private key) is never saved in git.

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
shares/<id>.md                   share link settings (never the link itself or its password)
comments/<same path as the item>.md   all comments on one item
attachments/<id>-<name>.png      figures
.cairn/events.jsonl              the event log (hash chain; do not edit)
.cairn/versions/<doc id>.jsonl   old versions of docs
.cairn/links.yaml                links of things that have no file of their own (review points)
```

You may add your own Markdown files anywhere else (for example `notes/field-trip.md`). They show
in Files, can be commented on, and are found by search, but they are not items.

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

## New items by hand

Create `ideas/my-idea.md` with only a title (or only a `# Heading`):

```markdown
---
title: Try a bigger model
---

More layers, same data.
```

Cairn makes it an idea with the next number and default values. It does not change your file
while you write; the `id` is added the next time Cairn itself writes the file.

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
  to the comment above.
- A brainstorm board is `boards/<slug>.canvas` (open it in Obsidian Canvas: notes are text cards,
  clusters are groups; move a card into another group to change its cluster) plus
  `boards/<slug>.md` for the question, status and dot votes.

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

`cairn vault lint` prints the same list.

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
notifications, follows, the search index, encrypted secrets (GitHub and W&B tokens), share and
invite secrets, share view counts, the GitHub cache and presence. Permissions never come from
files: the members list in `project.md` is for reading. They live only in the database: back up
the database too.

So the database can be built again from the folders (`cairn vault rebuild`), but people are not in
the files. In a new, empty database the items come back without their authors, members,
assignees, votes and reactions (the rebuild lists them as problems), and the hash chain of the
events is made again in the database. To keep all of that, restore the `users` and `agents`
tables from a backup first, then run the rebuild.
