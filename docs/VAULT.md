# Project folders (the vault)

Every Cairn project is a folder of plain Markdown files. The files are the truth: the database is
an index that Cairn can delete and build again from the folder. You can open the folder in
Obsidian, VS Code or any editor, change a file and save it. Cairn picks up the change in a few
seconds.

This page describes the **file format** (SPEC-V2 S.5, "frozen"): what each file looks like, which
keys are required, and what is safe to edit. Every example comes from the fictional demo project
(`make demo`); only the ids are shortened.

## Contents

- [Where the folders are](#where-the-folders-are)
- [What is in a folder](#what-is-in-a-folder)
- [The rules of every item file](#the-rules-of-every-item-file)
- [Each file type, with an example](#each-file-type-with-an-example)
- [Edit files safely](#edit-files-safely)
- [Git, sharing and merging](#git-sharing-and-merging)
- [Safety](#safety)
- [When a file has a problem](#when-a-file-has-a-problem)
- [Commands](#commands)
- [Export as .zip (with history)](#export-as-zip-with-history)
- [Move an older folder to this format](#move-an-older-folder-to-this-format)
- [What is not in the files](#what-is-not-in-the-files)

## Where the folders are

The folders live in `CAIRN_VAULT_DIR` (default `./data/vault`), one folder per project:
`<vault>/<project-slug>/`. Each folder is a git repository. Cairn saves a version a few seconds
after each change (`CAIRN_VAULT_GIT_COMMIT_SECONDS`, default 3, and at least once a minute), with
the person or agent as the author.

Do not put `CAIRN_VAULT_DIR` inside iCloud Drive, Dropbox, OneDrive or Google Drive: a sync tool
and git in one folder lose or duplicate files. Cairn refuses to start there (set
`CAIRN_VAULT_ALLOW_SYNCED_DIR=true` only if you are sure), and also when the folder is not
writable. Share a project with a git remote instead (see [Git](#git-sharing-and-merging)).

One Cairn process owns the folders: the server takes `<vault>/.cairn-owner.lock` when it starts.
A command such as `cairn vault rebuild` waits a few seconds and then stops with a clear message
while the server runs; use the same action in the app (Settings › Advanced › Project folder) instead.

## What is in a folder

```
project.md                        name, description, time zone, Start here (body)
README.md                         "How this folder works" (Cairn keeps it up to date until you edit it)
status.md                         Home "Where we stand": summary and pinned items (*)
ideas/0001-mask-clouds.md         numbered items: ideas, tasks, decisions, issues, discussions
tasks/  decisions/  issues/  discussions/
results/<slug>.md                 results (findings)
runs/<slug>.md                    training and evaluation runs
steps/2026-11/2026-11-18-regrid-era5.md   one file per step, one folder per month
datasets/<slug>.md  locations/<name>.md  annotations/<id>.md (*)
meetings/2026-11-13-weekly-sync.md
docs/<slug>.md                    documents
literature/papers/<slug>.md       papers
literature/radar.md               saved literature searches (*)
boards/<slug>.md + <slug>.canvas  brainstorm boards (Obsidian Canvas) (*)
story/01-get-the-data-ready.md    story chapters (numbered) (*)
repos/<owner>__<name>.md          connected GitHub repos (the link only)
submissions/<slug>.md             paper submissions with their review points
presentations/<slug>.md           slide decks (Marp) (*)
comments/<item path>.comments.md   all comments on one item (comments/ideas/0001-x.comments.md)
attachments/2026-11-18-loss-curve.png figures, named by date and file name
.cairn/events/2026-11.jsonl       the event log, one file per month (do not edit)
.cairn/versions/<doc id>.jsonl    old versions of docs
.cairn/conflicts/                 versions Cairn kept aside after a conflict
.cairn/cache/                     Cairn's local notes (not in git)
.gitattributes  .gitignore        git settings for this folder (written once)
.obsidian/app.json, types.json    Obsidian settings (only when the folder had none)
.obsidian/graph.json              graph colours (only when missing, never overwritten)
```

(*) **Files of removed parts.** Since 2026-11 the app has no pages for annotations, the radar,
brainstorm boards, story chapters and slide decks, and `status.md` has no editor for pins (Home
reads it). Cairn keeps reading these files: a rebuild indexes them without errors, they stay in
git, and you see and edit them under **Docs › All files**. Cairn does not write new ones. Their
format is described below, so you can still read and edit them by hand.

**The folder decides the type.** `ideas/x.md` is an idea; there is no `type:` key (you may use
`type:` for your own purpose). You may add your own Markdown files anywhere else (for example
`notes/field-trip.md`). They show in Files, can be commented on, and are found by search, but
they are not items.

Cairn skips files whose name starts with `.` or `~` or ends with `~`, `.swp` or `.tmp` (editor
lock and backup files such as `.#0001-idea.md`), the folders `.obsidian/`, `.trash/`, `.git/`
and `.cairn/`, and symbolic links.

## The rules of every item file

An item file has a header (front matter, YAML) between two `---` lines, then the text:

```markdown
---
title: Fill cloud gaps with the days before and after
status: testing
owner: demo
tags:
  - data
  - clouds
effort: m
risk: medium
number: 2
upvotes:
  - lena
  - tom
created: 2026-11-09
by: demo
related:
  - "[[0004-pretrain-on-synthetic-snow-scenes|#4]]"
reactions_agree:
  - lena
id: "01M7S1KXK92ZFNCX79YC5SKBQZ"
---

Use the nearest clear days to guess the snow under clouds.

## Motivation

Clouds hide up to 40% of the pixels in spring.
```

1. **Order:** human keys first (`title`, `status`, `stage`, people, `tags`, dates, the type's
   own keys), then `created`, `by` / `via`, the relations, reactions (from older versions),
   attachments, and `id` last.
2. **People** are written by **handle**, as listed in `project.md` under `members`: `by: lena`.
   When an agent did the work, `via:` names it: `by: lena` + `via: claude-code`. Keys that hold
   one person (`owner`, `assignee`) write an agent as `claude-code (for lena)`. Never user ids.
3. **Dates** look like `2026-11-18`. `created:` is a date, written once. Times appear only where
   they matter (steps, runs, posts) and look like `2026-11-18T10:32` (seconds only when not
   zero), in the project's time zone (`timezone:` in `project.md`, default `UTC`). The app and
   the database keep UTC. A time with `Z` or an offset (`2026-11-18T10:32:05+01:00`) works too.
   There is no `updated_at`: "last updated" comes from git.
4. **Relations** are lists of wikilinks, one key per kind: `derived_from`, `produced_by`,
   `affects`, `fixes`, `evidence`, `related`, `part_of` (a story chapter; a removed part, kept),
   `tracks` (a GitHub issue)
   and `mentions`. Cairn writes `mentions` itself from the links in the text.
5. **Links** name a file without its folder and `.md`: `"[[era5-global-surface]]"`. Links that
   Cairn writes to numbered items carry a short label: `"[[0012-ps-bias-in-era5|#12]]"`. You may
   also type `[[0012-ps-bias-in-era5]]`, `[[issues/0012-ps-bias-in-era5]]` or the older form
   `[[issue:12]]`; Cairn reads all of them and never rewrites what you typed. File names are
   unique in a project (ignoring case), so Obsidian always finds the right file. When you make a
   second file with a name that is already used (say `docs/satellite-snow.md` next to
   `datasets/satellite-snow.md`), Vault health warns you; rename one of them.
6. **Votes and reactions** are flat lists of handles: `upvotes: [lena]`, `downvotes: [tom]`,
   `reactions_like: [lena]`, `reactions_agree: [...]`, ... Reactions are a removed part: the app
   no longer shows them, but Cairn keeps the keys in the file. (Obsidian's Properties panel can edit
   lists, not nested maps). Nested maps are used only for machine data people rarely edit
   (pointers, board dot votes, review point links).
7. **Text sections:** the text before the first known `## Field` heading is the main text; other
   long fields are `## Motivation`, `## Hypothesis`, `## Context`, `## Alternatives`, `## How`,
   `## Workaround`, ... A heading Cairn does not know stays part of the text above it. Empty
   sections are not written.
8. **`id:` and `number:`** are Cairn's. Keep the `id:` line: it is how Cairn knows which item a
   file is. You may rename or move a file: the item stays the same.
9. **Your own keys stay.** Add any key you like (`aliases`, `cssclasses`, `mood`); Cairn keeps it,
   with your YAML comments and quoting, and shows it as "Extra properties".

### Allowed values

| Type | status | other choices |
|---|---|---|
| idea | raw, discussing, planned, testing, validated, rejected, parked | effort: s, m, l; risk: low, medium, high |
| task | backlog, todo, doing, review, done | priority: low, normal, high |
| decision | proposed, accepted, superseded, rejected | |
| issue | open, confirmed, fixed, wontfix, closed | severity: low, medium, high, critical; kind: data_bug, code_bug, question, erratum, other |
| result | draft, checked, published, retracted | |
| step | planned, running, done, failed, abandoned | stage: data, design, code, train, eval, write, submit, review, release, other |
| run | planned, running, done, failed, discarded | |
| dataset | active, legacy, deprecated | role: input, target, auxiliary, derived, output, other |
| paper | to_read, reading, read, relevant, used, not_relevant | |
| discussion | open, answered, resolved, closed | category: question, proposal, result, announcement, general, review |
| chapter (removed part) | planned, active, done | stage as for steps |
| submission | drafting, submitted, under_review, rebuttal, accepted, rejected, withdrawn, camera_ready, published | |
| board (removed part) | open, voting, closed | |

## Each file type, with an example

Only `title` (or a `# Heading`) is required in a new file; Cairn fills in the rest. The keys
`created`, `by`, `via`, `number` and `id` are left out below unless they matter.

### project.md

The name, description, time zone and "Start here" (the body). `members` is a **read-only copy**:
who may do what is set in the app (Settings › Members and sharing), never in a file.

```markdown
---
title: Alpine snow cover downscaling (demo)
slug: alpine-snow-demo
description: "A fictional example: downscaling Alpine snow cover from 25 km to 1 km."
timezone: Europe/Zurich
agent_rules: |         # "Rules for agents": every agent reads them at the start of a session
  Log every training run with register_run. Never close issues.
members:
  - handle: demo
    name: Demo User
    role: owner
  - handle: lena
    name: Lena Novak
    role: editor
people:                 # others named in files who are not members (past contributors)
  - handle: max
    name: Max Weber
created: 2026-11-05
by: demo
id: "01M7S1KVKH1J5X9GP3PRQKM43M"
---

Welcome! This is a **fictional demo project**. Nothing here is real data.
```

When someone presses **Ignore** on a Home "Loose ends" row, `project.md` gets
`settings: loose_ends_ignored: ["<rule> <type>:<id>", ...]`. The list is team-wide and comes
back when a rebuild has to create the project again. Like the other `settings`, a hand edit of it
is not read: use Undo right after Ignore, or the API
(`POST /api/projects/<slug>/loose-ends/ignore` with `undo: true`), to show a row again.

Safe to edit: `title`, `description`, `agent_rules`, `timezone` (a name such as `Europe/Zurich`; Cairn then
writes the times of all files again in the new zone), the text. Not used from the file:
`members`, `people`, and an added `visibility:` (Vault health says so).

### README.md

"How this folder works", for people who open the folder without Cairn. Cairn updates it when a
new version of Cairn has a better text, **until you edit it**: then it is yours.

### Idea (`ideas/0001-<slug>.md`)

See [the rules](#the-rules-of-every-item-file) above. Sections: `## Motivation`,
`## Hypothesis`, `## Expected outcome`. Votes: `upvotes` / `downvotes`.

### Task (`tasks/0001-<slug>.md`)

```markdown
---
title: Ask the data provider about the cloud flag
status: todo          # backlog, todo, doing, review, done
priority: high        # low, normal, high
assignee: tom         # or an agent: claude-code (for lena)
labels:
  - data
due: 2026-11-24
meeting: "[[2026-11-13-weekly-sync]]"
---

They should say if cloudy pixels are 0 or missing in 2019-2021.
```

### Decision (`decisions/0001-<slug>.md`)

The text is the decision; `## Context` and `## Alternatives` are optional.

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

### Issue (`issues/0001-<slug>.md`)

`affects` lists what the problem breaks (**What does this break?** on the issue page follows it); `## Workaround` is optional.

```markdown
---
title: Cloudy pixels are stored as 'no snow' in the satellite maps
status: confirmed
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

### Result (`results/<slug>.md`)

The claim is the title; `evidence` lists the runs or datasets behind it; `attachments` lists
figures (Cairn writes this list when you upload a figure in the app). A checked result also has
`checked_by` (a person other than the author), `checked_at` and `check_note`: a check is made in
the app, so the result page can show it and ask for a new check when the evidence gets a new
issue. Writing `status: checked` in the file does not check a result: the result keeps its
last status and Vault health says "status 'checked' needs a check in the app by a person other
than the author". `checked_by`, `checked_at` and `check_note` cannot be changed in the file.

A check also pins the version it approved: `checked_sha` (claim, text and outcome),
`checked_evidence_sha` (the evidence and its run metrics and dataset versions), `checked_commit`
(the project folder's git commit) and `check_items` (the tick boxes). They cannot be changed in
the file either. A later edit, in the app or in this file, shows "Needs a new check: edited
after check". `outcome: negative` (it did not work) or `outcome: inconclusive` is written when
the result is not `positive` (the default, not written).

An evidence link can have a **stance**: does the other item support, contradict (oppose) or
only inform this one? Without one, a link from a result to an idea or question takes the
result's outcome (positive supports, negative opposes, inconclusive informs). A stance set by a
person (or `set_stance`) is written by listing the link under `supports:`, `opposes:` or
`informs:` instead of `evidence:`; moving a line between these keys by hand changes the stance,
and moving it back under `evidence:` clears it. Old files with only `evidence:` keep working.

Known limit: the files do not say who made a link. A rebuild into an empty database (disaster
recovery) brings every link back as made by a person, so links an agent made and nobody
confirmed are no longer drawn dashed in Connections. A rebuild in place keeps the database rows
and loses nothing.

```yaml
evidence:
  - "[[unet-cloudmask]]"
opposes:
  - "[[0007-mask-cloudy-pixels-everywhere]]"
```

```markdown
---
title: Most remaining error is between 1,500 and 2,200 m
status: draft         # draft, checked, published, retracted
stage: eval
created: 2026-11-16
by: lena
via: claude-code
produced_by:
  - "[[2026-11-17-make-the-april-error-map]]"
evidence:
  - "[[unet-cloudmask]]"
part_of:
  - "[[04-evaluate-against-the-satellite-maps]]"
reactions_like:
  - tom
attachments:
  - file: attachments/2026-11-17-april-error-map.png
    caption: Absolute error of unet-cloudmask, April 2021 (fictional data).
    name: april-error-map.png
    type: image/png
    size: 81971
    sha256: c53d6646072657baabdafdfb5d414f9053f5f36741288401f15a756e88ce37ba
    created: 2026-11-17T08:34
    by: lena
    via: claude-code
    id: "01M7S1M0HVJWB5BEBS47DCT2VQ"
id: "01M7S1M0BKT4KJV25NJBVXBJ43"
---

Error map of unet-cloudmask for April 2021 (darker = larger error).
```

### Step (`steps/<YYYY-MM>/<date>-<slug>.md`)

One file per step, in a folder per month; no id in the name (a second step with the same title
on the same day is `...-2.md`). The text is the **why**, `## How` is the method, `## Outcome`
is what came out of it. `done_on` is the day the work was done, when it was logged later. `started` and
`ended` are local times. `env` holds only harmless variables (never a name with TOKEN, KEY,
SECRET, PASSWORD ... or a value that looks like a token).

```markdown
---
title: Train the U-Net baseline
status: done          # planned, running, done, failed, abandoned
stage: train
started: 2026-11-10T08:56
ended: 2026-11-10T12:51
exit_code: 0
command: python -m snowdemo.train +run=unet-baseline
git_commit: 4f1c2ab
run: "[[unet-baseline]]"
source: mcp
created: 2026-11-10
by: lena
via: claude-code
derived_from:
  - "[[training-tiles]]"
part_of:
  - "[[03-first-training-runs]]"
id: "01M7S1KXYW0S197W0ZBMH7CG9M"
---

First reference numbers for the paper.

## How

40 epochs, early stopping on val RMSE. One GPU, about 4 hours.

## Outcome

Val RMSE 0.212 after 31 epochs (early stop). These are the reference numbers for the paper.
```

### Run (`runs/<slug>.md`)

One training or evaluation job. The text is the intent; `config` and `metrics` are maps you may
edit; `pointers` (optional) say where its files are. `code` (repo, commit, branch, dirty),
`environment` (python, lockfile, container, CUDA, GPU, host), `seed` and `compute` (gpu_hours,
nodes, wall_s) make the run reproducible; `cairn run --run <id>` fills them.

```markdown
---
title: unet-cloudmask
status: done
group: unet
started: 2026-11-10T12:56
ended: 2026-11-10T16:56
model_summary: U-Net, 7.8 M parameters, 4 input channels
compare_to:
  - "[[unet-baseline]]"
config:
  data:
    cloud_mask: true
  optim:
    lr: 0.001
    epochs: 40
metrics:
  val_rmse: 0.174
  test_rmse: 0.181
code:
  repo: https://github.com/example-lab/snow-demo
  commit: 4f2c9e1a7b3d5e6f8091a2b3c4d5e6f708192a3b
  dirty: false
environment:
  python: 3.12.7
  lockfile: {name: uv.lock, sha256: 9b1e4c0f...}
seed: 42
derived_from:
  - "[[training-tiles]]"
data_used:
  - data: "[[training-tiles]]"
    version: v3
    files: 9c1d2e3f...
    at: 2026-11-10T12:56
---

Same as the baseline, but the cloud flag is an extra input.
```

`data_used` (runs and steps) keeps the version of each dataset (`data: "[[slug]]"`) or data file
(`data: pointer:<id>`) at first use: `version`, `files` (a fingerprint of its files),
`checksum`, `size`, `mtime` and `at`. Cairn compares it with the data now and shows "Data
changed since this run". `end_reason` says why a run ended early ("killed (time limit or
preempted)"). Two closing sections may follow the text: `## Output (end)` with the last lines
of the command's output in a ```` ```text ```` fence, and `## Uncommitted changes` with the
`git diff HEAD` that `cairn run` saw in a ```` ```diff ```` fence (it applies with
`git apply`). Secrets are masked in both.

More run keys (all optional, all read back on a rebuild):

- `tracker_url`: the W&B / MLflow page of the run (`cairn run` finds it in the output).
- `source`: where the record came from: `web`, `cli`, `mcp`, `import`, or `sync` (sent later
  from the local outbox of `cairn sync`, with its real start and end times).
- `rerun_of: "[[<run>]]"` and `rerun_kind: redo|reproduce`: this run redoes or reproduces
  another run (`cairn run --redo-of` / `--reproduces`). The `reruns` link is made from these two
  keys, so it is not written again under `links:`.
- Files the run made (`cairn run --save`, the upload URL of `get_upload_url`) are listed under
  `attachments:` with `name`, `type`, `size`, `sha256` and `produced_by: "[[<run>]]"`; the files
  are in `attachments/`.

### Dataset (`datasets/<slug>.md`)

`card:` describes the data (edit it freely); `pointers:` say where the files are. Each pointer is
machine data that Cairn and `cairn check` keep; the check result (status, last check, and in
`meta` the host that checked and the newest file time) stays in the database, so a check that
finds nothing new never changes the file. Short lists in `meta` and `config` (a shape, chunk
sizes, dimension names) are written on one line: `shape: [1059, 2760, 4800]`.

```markdown
---
title: Satellite snow maps (1 km)
status: active        # active, legacy, deprecated
role: target
slug: satellite-snow
version: "2.1"
license: Open data (fictional)
card:
  summary: Daily snow / no-snow maps at 1 km, with a cloud flag.
  resolution:
    spatial: "1 km"
    temporal: "1 day"
  known_limitations: "In spring, up to 40% of the pixels can be cloudy."
pointers:
  - path: snow_1km/2021/
    location: "[[open-bucket]]"
    kind: dir
    created: 2026-11-06T09:33
    by: lena
    id: "01M7S3BVPFTZ374K8M1YT3TWSH"
---

Daily binary snow maps at 1 km (fictional product).
```

### Location (`locations/<name>.md`)

```markdown
---
name: open-bucket
kind: s3              # hpc, s3, hf, http, share, git, local, other
root: "s3://example-open-data/alpine-snow"
---

Public and read-only. No account needed.
```

### Annotation (`annotations/<id>.md`)

A note on a part of a dataset (a region, a time range). No app page since 2026-11 (the file
is kept; see (*) above). Use a comment or a data issue instead.

```markdown
---
label: Cloudy spring scenes
target: "[[satellite-snow]]"
selector:
  time:
    - "2020-03-01"
    - "2020-04-30"
---

Most days in this box are more than half cloudy in March and April.
```

### Meeting (`meetings/<date>-<slug>.md`)

Plain Markdown notes. Lines under `## Action items` become tasks and lines that start with
`Decision:` become decisions when someone presses **Extract items** (`- [ ] tom: ...`,
`- [ ] Tom Berger: ...` and `@tom` all name the owner). A date in the line (`by 2026-11-24`)
becomes the task's due date. Tick a box (`- [x]`) to close the task that was made from that
line; Cairn does not untick boxes or reopen tasks. Attendees who are members are written by
handle. When you paste minutes in the app, the file holds the notes made from them once; the
pasted text stays in the app ("pasted minutes"). A `## Raw minutes` section is still read.

```markdown
---
title: Weekly sync
date: 2026-11-13
attendees:
  - lena
  - tom
---

## Action items
- [ ] tom: ask the data provider about the cloud flag by 2026-11-24

## Decisions
Decision: Treat cloudy pixels as missing, never as no-snow.
```

A follow-up meeting has `follow_up_of: "[[<earlier meeting file>]]"`. Its notes start with
`## Open from last time` (one checkbox line per task still open, with the task link: tick it
to close the task) and `## Since last time` (per attendee: results, decisions, data issues and
finished steps as links).

### Doc (`docs/<slug>.md`)

Plain Markdown. `kind` is one of note, report, paper, rebuttal, readme, other. Old versions are
in `.cairn/versions/<doc id>.jsonl` (and in git).

```markdown
---
title: Evaluation plan
kind: report
slug: evaluation-plan
version: 3
---

We test on 2021 and 2022. See [[0001-cloudy-pixels-are-stored-as-no-snow-in-the-satelli|#1]]
for the cloud problem.
```

**Handover doc** (0.2.0). A handover (a member leaves or is removed, see
[AGENTS.md](AGENTS.md) and `cairn handover` in [cli.md](cli.md)) writes one normal doc,
`kind: note`, titled "Handover: <person> to <person>" (with the date when that title is taken).
Its body lists the moved items as `[[type:key]]` links in sections (Tasks, Data issues, Ideas,
Running steps, Datasets, Results that still need a check, Agent tokens), then three empty
sections for the person who leaves: Known quirks, What I would do next, Who to ask. No new
front matter keys.

### Paper (`literature/papers/<slug>.md`)

The text is why the paper matters; `## Notes` and `## Abstract` are optional.

```markdown
---
title: Image Super-Resolution Using Deep Convolutional Networks
status: read
authors:
  - Chao Dong
  - Kaiming He
year: 2015
url: "https://arxiv.org/abs/1501.00092"
arxiv_id: "1501.00092"
citekey: dong2015image   # the BibTeX key (unique in the project); export.bib uses it
---

Downscaling is close to super-resolution. Good ideas for the loss.

## Notes

See how they compare with simple interpolation.
```

### Literature radar (`literature/radar.md`)

Removed in 2026-11: Cairn no longer runs these searches (the file is kept). Earlier: saved
searches that Cairn ran on a schedule. The papers they find are suggestions in the app
(not files); a suggestion you accept becomes a paper file.

```markdown
---
title: Literature radar
queries:
  - query: snow cover downscaling deep learning
    sources:
      - arxiv
      - openalex
    active: true
    interval_days: 7
    created: 2026-11-19T04:39:09
    by: lena
    id: "01M7S1KXD01P5SDVT3XRRXGYWM"
---

Saved literature searches. Cairn runs each search every `interval_days` days ...
```

### Discussion (`discussions/0001-<slug>.md`)

The first post is the text. Replies are sections `### lena · 2026-11-16 10:50` with a hidden
`<!-- post:ID -->` line under the heading. `posts:` holds who and when (machine data).

```markdown
---
title: "Should we move the target grid to 500 m?"
status: resolved
category: proposal
resolution: We keep 1 km. 500 m is a follow-up project.
decision: "[[0004-keep-the-1-km-target-grid-for-the-first-paper|#4]]"
posts:
  - id: "01M7S3BWWMVYMDZG1EBQCKYRY3"
    by: tom
    created: 2026-11-16T09:54
  - id: "01M7S3BWX0RTAC0145G4YRSXH9"
    by: lena
    created: 2026-11-16T10:50
---

<!-- post:01M7S3BWWMVYMDZG1EBQCKYRY3 -->

The satellite product also exists at 500 m. Finer maps would look much better.

### lena · 2026-11-16 10:50
<!-- post:01M7S3BWX0RTAC0145G4YRSXH9 -->

Storage is fine, but training time would go from 4 h to about 16 h.
```

Edit the text of a post freely; keep the hidden line. To reply by hand, add a heading in the
same form (`### tom · 2026-11-18 10:32`, your handle and the local time) and your text under it;
Cairn adds the hidden line later.

### Comments (`comments/<item path>.comments.md`)

All comments on one item, next to it in a mirror folder: the comments of
`ideas/0001-add-elevation-as-an-input-channel.md` are in
`comments/ideas/0001-add-elevation-as-an-input-channel.comments.md`. The `.comments` part keeps
every file name in the project unique, so the Obsidian link `[[0001-add-elevation-as-an-input-channel]]`
always opens the idea, never its comments. Older folders used the same name as the item; Cairn
still reads those files, replaces one with the new name when it next writes the comments, and
`cairn vault migrate-format` renames all of them at once. Deleting a comments file removes its
comments. The text is readable: the quoted
passage (`> ...`), then `**lena** · 2026-11-18 10:32: the comment`, each with a hidden
`<!-- comment:ID -->` line. `comments:` holds who, when, the anchor and the state (machine data).

```markdown
---
target: "[[0001-add-elevation-as-an-input-channel|#1]]"
comments:
  - id: "01M7S3BW6B3EMGXCB4FW64NB7K"
    by: lena
    created: 2026-11-10T12:39
  - id: "01M7S3BW6Q40FZE5P0GMR016B5"
    by: lena
    via: claude-code
    created: 2026-11-10T12:44
---

<!-- comment:01M7S3BW6B3EMGXCB4FW64NB7K -->
**lena** · 2026-11-10 12:39: Agree. We have a 1 km elevation map already.

<!-- comment:01M7S3BW6Q40FZE5P0GMR016B5 -->
**claude-code (for lena)** · 2026-11-10 12:44: Also report RMSE per elevation band.
```

A reply marked as the answer of its thread has `answer: true` in its entry of `comments:`.

To comment by hand, add a line in the same form (your handle, the time, `: ` and the text);
write `**lena** · 2026-11-18 10:32 (reply): ...` to reply to the comment above. A line in a
comment or post that looks like the start of another entry is written with a `\` in front, so
nobody can add an entry in someone else's name by typing it.

### Attachments (`attachments/<date>-<name>.<ext>`)

Figures and other files you upload, named by the day they were added and their file name
(`2026-11-17-april-error-map.png`; `-2` when the name is taken). Files with the same content are
kept once. The item that owns a figure lists it under `attachments:` (see the result above).
Uploads count toward the project's storage quota (`CAIRN_MAX_PROJECT_STORAGE_MB`).

### Board (`boards/<slug>.md` + `boards/<slug>.canvas`)

No app page since 2026-11 (the files are kept and open in Obsidian; use Ideas instead).

The notes and their layout are an [Obsidian Canvas](https://jsoncanvas.org/) file: text cards
are sticky notes, groups are clusters. Move a card into another group to change its cluster.
Cairn adds no extra keys to canvas nodes. Who wrote a note, when, its cluster, promotions to
ideas and the dot votes are in the `.md` file:

```markdown
---
title: "How do we deal with cloud gaps?"
status: voting
votes_per_person: 3
notes:
  "01M7S3BWJHPW6GYHCVT5P3T8DJ":
    by: demo
    created: 2026-11-12T14:25
    cluster: Masking
    promoted: "[[0006-mask-cloudy-pixels-everywhere|#6]]"
votes:
  "01M7S3BWJHPW6GYHCVT5P3T8DJ":
    demo: 1
    lena: 1
---

Clouds hide up to 40% of the snow maps in spring. What can we do? One idea per note.
```

A card you add in Obsidian keeps its id, size and edges; when its id is not Cairn's,
`notes:` lists it under that id with Cairn's id inside (`notes: {handnode01: {id: 01J...}}`).

### Story chapter (`story/<NN>-<slug>.md`)

No app page since 2026-11 (the files and the `part_of` links are kept).

The text is the summary. Items join a chapter with `part_of` in **their own** file:
`part_of: ["[[04-evaluate-against-the-satellite-maps]]"]`.

```markdown
---
title: Evaluate against the satellite maps
status: active          # planned, active, done
stage: eval
start: 2026-11-02       # optional
number: 4
position: 4
---

Test year 2021: RMSE 0.181 with the cloud mask (0.219 before).
```

### Repo (`repos/<owner>__<name>.md`)

Only the connection is in the file; issues, pull requests, commits and the README come from
GitHub and stay in the database. A hand-made file needs only `title: owner/name`.

```markdown
---
title: example-lab/snow-model
default_branch: main
connected_by: lena
url: "https://github.com/example-lab/snow-model"
---

The model code: data loaders, the U-Net and the evaluation scripts.
```

### Submission (`submissions/<slug>.md`)

The notes come first; each review point is a `### R1.2 · <category> · <status>` section with
the reviewer's text quoted (`> `) and our response under it. Keep the hidden
`<!-- point: ID -->` line; a new point you write by hand may leave it out. `point_links` lists
the links of the points (tasks or runs made for a point), by label.

```markdown
---
title: Downscaling Alpine snow cover with a small U-Net
status: rebuttal
venue: Workshop on Climate ML (fictional)
deadline: "2026-11-25"
paper: "[[paper-draft]]"
point_links:
  R1.3:
    related:
      - "[[0010-compare-with-other-downscaling-u-nets-r1-3|#10]]"
---

Rebuttal is due next week.

<!-- cairn:review-points -->
## Review points

### R1.1 · experiment · done
<!-- point: 01M7S3BXQY5FMB3TM9Z4K9Y8Z8 -->

> How does the model do on years with very little snow?

We added 2022, a year with little snow, as a hold-out test.
```

Review point categories: clarity, experiment, related_work, novelty, other. Point statuses:
todo, drafted, done, wont_address (plain words like "won't address" work too).

### Status (`status.md`)

The curation of Home "Where we stand" (the old Status page): pinned and hidden items per
section, the model metric, and text per section. Since 2026-11 the app edits only the summary
text and the baseline of a run group (run "…" › "Set as baseline" writes
`models.groups.<group>.baseline`); edit pins and hidden items by hand. It is a free Markdown file: Cairn changes only the key it needs
(round-trip YAML keeps your comments, unknown keys and list style) and never your text.

```markdown
---
title: Status
summary_updated: 2026-11-18      # Cairn writes this when the summary is changed in the app
data:
  - "[[satellite-snow]]"         # short form: a plain list of pins
models:
  metric: test_rmse              # the goal is guessed from the name; `goal: max` changes it
  groups:
    unet: { pin: "[[unet-cloudmask]]", baseline: "[[unet-baseline]]" }
results:
  pin: ["[[the-cloud-mask-cuts-test-rmse-by-17]]"]
  auto: fill                     # pins first, then automatic picks up to the limit
questions:
  hide: ["[[0007-which-loss]]"]  # never pick this one automatically
---

## Summary

The cloud mask cuts the test error by 17%. Data is final for chapter 3.

## Data now

Station data is used only to check the results.
```

Rules:
- A section key is either a plain list (the pins; the short form Cairn writes) or a map with
  `pin`, `hide` and `auto: fill`. Cairn keeps the form you chose. Sections: `data`, `models`,
  `results`, `decisions`, `questions`, `next`, `papers`.
- With pins, only the pins show, plus "N more" automatic picks behind a link; `auto: fill` shows
  the pins and then automatic picks.
- `models.metric` / `models.goal` choose the metric; `models.groups.<group>.pin` and `.baseline`
  choose the best and the baseline run of a group. The older top-level `metric` and
  `metric_goal` still work. `goal` is `min` (lower is better), `max` (higher is better) or
  `zero` (closest to 0 is better, for a signed error such as a bias). Without a setting, Cairn
  guesses it from the name (`bias` → `zero`, `acc`/`f1`/`skill`... → `max`, else `min`), and
  picks the most common metric, preferring RMSE/MAE/skill-like metrics and never a bias when
  there is another one.
- Home "Where we stand" flags a best run or a result when an open issue may affect it,
  when it was made before an issue was fixed, when a check needs to be done again, and when a
  published result was not checked by a teammate (`extra.warnings` in the API).
- The text under `## <Section>` shows at the top of that section. Cairn changes a section text
  only when someone edits it in the app, and only that section.
- A broken `status.md` does not break the page: the page says what is wrong, and writes from the
  app answer 409 until the file is fixed.

### Presentation (`presentations/<slug>.md`)

A Marp slide deck that opens in any editor (Obsidian, VS Code with Marp, `npx
@marp-team/marp-cli deck.md --pdf`). Since 2026-11 Cairn has no deck pages, no Present mode and
no refresh; the files are kept and show under Docs › All files.

```markdown
---
title: "Group meeting"
status: draft                 # draft | ready | presented
owner: lena
event: "Snow lab meeting"
date: 2026-11-20
duration: 15                  # minutes, for the presenter timer
marp: true
theme: cairn                  # Cairn's 16:9 theme (Marp uses `default` if it is missing)
paginate: true
size: "16:9"
math: katex
footer: "Snow lab"
sources: ["[[unet-cloudmask]]"]   # backlinks for Obsidian; Marp ignores unknown keys
freeze: false                 # true = "Refresh from data" is off
---

<!-- _class: lead -->

# Alpine snow downscaling

---

[//]: # (cairn:ref run:01JD...)

## The best model so far

[//]: # (cairn:data models sha:1a2b3c4d5e6f)

| Group | Best run | rmse | Baseline | rmse |
|---|---|---|---|---|
| unet | unet-cloudmask | 0.181 | unet-baseline | 0.219 |

[//]: # (cairn:end)

<!-- Say that the test set is 2021 only. -->
```

Rules:
- Slides are split by a `---` line with blank lines around it.
- Machine markers are hidden link lines `[//]: # (cairn:...)`, never HTML comments: Marp turns
  every HTML comment that is not a directive (`<!-- _class: lead -->`) into a speaker note.
- Generated tables and lists are data blocks `[//]: # (cairn:data <key> sha:<hex>)` ...
  `[//]: # (cairn:end)`, with a blank line around the body. **Refresh from data** replaces a
  block only when its text still matches the `sha` (nobody edited it). An edited block is kept
  unless you pick "take new"; "keep mine" adds `pinned` to the marker, so the next refresh does
  not ask again. Text outside blocks, notes and the slide order are never changed.
  `freeze: true` or `status: presented` turns refresh off.
- Speaker notes are HTML comments `<!-- ... -->`. "I gave this talk" adds an entry to the talk
  history (date, person, git commit).

A guest or a share link that sees the **Files** part does not see `status.md` and decks; share a
deck by its file to show it.

### Event log (`.cairn/events/YYYY-MM.jsonl`)

One JSON line per event, in a file per month (of the event's UTC time). Cairn only adds lines;
git merges the files of two clones by keeping the lines of both (`merge=union`). The files have
no hash chain: the database keeps the chain and makes it again on a rebuild (events sorted by
time and id). A line of a write that rolled back moves to `.cairn/events-dropped.jsonl`.
The event of an agent (or a CLI call) has `payload.session`: the work session it belongs to.
The Agents page rebuilds its session cards from these lines, so they survive a rebuild too.
The `session.wrapped_up` event keeps the whole wrap-up in its payload (`note`, `done`, `open`,
`check`, `next`, `for_agent`, and `auto: true` for an automatic note), so the handoff in the next
briefing also survives a rebuild. The first event of a session from each agent window has
`payload.session_window`.

**Handover events** (0.2.0). A handover changes the usual front matter of the moved items
(`assignee:` on tasks and issues, `owner:` on ideas; a step stopped at the handover gets
`status: abandoned` and a note in its outcome). Steps, datasets and results keep their `by:`.
Each moved item gets a `<type>.handed_over` event (payload `from_user_id`, `to_user_id`), and the
whole handover is one `member.handed_over` event (payload `counts`, `steps_stopped`, `tokens`,
`doc_id`). Who follows the taken-over items is database state, but a rebuild into a new
database makes those follows again from these events, so a rebuild loses nothing of a handover.

```json
{"id":"01M7S3BTMJK030QYATEBNAJ4XH","ts":"2026-11-05T09:08:00.000000Z","kind":"project.created","entity_type":"project","entity_id":"01M7S3BTMGSC0FPYSHQEP8JQ9A","stage":null,"summary":"Created project \"Alpine snow cover downscaling (demo)\"","payload":{},"actor_user_id":"01M7S3BTMD9QZ79W03QSWW402P","actor_agent_id":null,"actor":"Demo User","created_at":"2026-11-19T05:09:42.163002Z"}
```

### Helper files

- `.gitattributes`: `merge=union` for the event log and doc versions.
- `.gitignore`: editor and system files, and `.cairn/cache/`.
- `.obsidian/app.json` and `.obsidian/types.json`: only when the folder has no `.obsidian/`
  yet. They hide `.cairn/` in Obsidian and set the property types (`created` is a date,
  `upvotes` a list, ...).
- `.obsidian/graph.json`: only when the folder has none (a new folder, a rebuild or an export
  writes it when it is missing; Cairn never overwrites it). Six colour groups by folder (data,
  work, results, thinking, problems, sources) and `hideUnresolved: true`, so Obsidian's graph
  view matches the Connections colours.

### The global brain map in Obsidian

Cairn has no global map page: Connections on each item page always starts from one item. For
the whole picture, open the project folder in Obsidian:

1. Get the folder: `<CAIRN_VAULT_DIR>/<project-slug>/` on the server, or a clone of its git
   remote (see [Git](#git-sharing-and-merging)). Do not open the live server folder from a
   synced drive.
2. In Obsidian: **Open folder as vault** and choose the folder.
3. Open **Graph view** (Ctrl/Cmd-G). Each item file is a node. Typed links (front-matter keys
   such as `evidence:`, `supports:`, `derived_from:`) and `[[...]]` links in the text are the
   edges. The colours are the six groups of `.obsidian/graph.json`: data (teal), work (blue),
   results (violet), thinking (amber), problems (red), sources (slate).
4. For one item, use Obsidian's **local graph** of that file; it is closest to Connections.

Obsidian draws front-matter links in the graph on desktop; some mobile versions show them only
as backlinks. You can change the colours or filters in Obsidian: Cairn never overwrites
`graph.json` once it exists. To get Cairn's version again, delete the file and rebuild or export.
For a typed graph inside Obsidian (ExcaliBrain or Breadcrumbs), map parents to `derived_from`,
`produced_by`, `evidence`, `supports`, `opposes`, `informs` and `part_of`, and friends to
`related` and `mentions`.

## Edit files safely

1. Keep the two `---` lines and the `id:` line. Everything else in the header may change.
2. Use the allowed values (table above). A wrong value is not lost: the app keeps the last good
   value and **Settings › Advanced › Project folder** shows the line to fix.
3. Write people as handles (`lena`), as listed in `project.md`.
4. To link, type `[[file-name]]` (Obsidian completes it) or `[[issue:12]]`.
5. Save. Cairn reads the file within a few seconds and commits it in git. Undo any change from
   **History** (Restore).
6. Do not edit `.cairn/`.

You can also edit in the app: **Open file** on any item page, or **Docs → All files**. **New
note** there makes a free Markdown file (for example `notes/field-trip.md`).

**Cairn changes only what changed.** When Cairn writes a file that a person edited, it changes
only the keys whose value changed (one changed field = one changed line). Your key order, YAML
comments, quotes, list style (`- a` or `  - a`), your own keys and the links you typed stay.
A short file stays short: when the app changes an item whose file you wrote by hand, Cairn adds
or changes only the keys whose value changed. It does not add keys with a default or empty value
(`priority: normal`, `track: ""`, `deadline: null`), and not `created:`, `by:` or a task's
`position:` (the app keeps the board order). Changing `timezone:` in `project.md` or an export
does not touch such a file either.

**New items by hand.** Create `ideas/my-idea.md` with only a title (or only a `# Heading`).
Cairn makes it an idea with the next number and default values. It does not change your file
while you write: Cairn waits until nobody saved the file for 30 seconds, then adds only the
`id:` and `number:` lines. If you save again during those 30 seconds, your change and the app's
change are merged; neither is lost.

- **Rename or move** a file freely. A file with `id:` stays the same item. A new file without
  `id:` that has the same content as a file that just disappeared is the same item too. Its
  comments file moves with it, and Cairn updates the links it wrote in other files to the new
  name. Links you typed in a text are not changed.
- **Copies:** when two files have the same `id` or `number`, the older file keeps them (first
  added in git, else the older modification time); the copy gets a new id and number.
- **Deleting files:** Cairn waits 2 seconds before it deletes the item of a removed file. When
  many files go away at once (more than 20, or more than 10% of the folder), Cairn deletes
  nothing and shows a problem on Vault health: put the files back, or use **Rebuild index** if
  you really want to delete them.
- **Saving at the same moment as the app:** Cairn notices that the file changed on disk after it
  last wrote it. It reads your version first and merges per key: your change and the app's
  change both stay. Only when both changed the same key or the same text, the app's value wins
  and your version is saved in `.cairn/conflicts/`, with a note on Vault health.

## Git, sharing and merging

- **Commits:** Cairn stages only the files it wrote or read (never `git add -A`), never amends,
  rebases or force-pushes. Writes of different people never share a commit; the author is the
  person (`<handle>@users.cairn.local`, no real e-mails), the committer is "Cairn", and the
  message ends with `Cairn-Events: <first>..<last>`.
- **Remote:** set a git remote in Settings › Advanced › Project folder (an https GitHub URL). Cairn uses
  your GitHub token for each call only; it is never written into the URL or `.git/config`.
  **Push now** checks first that the GitHub repo is private and asks before it pushes to a public
  one. Auto-push is off.
- **Pull:** `POST /api/projects/<slug>/vault/pull` (owners; a "Pull now" button in Settings ›
  Advanced › Project folder uses it) gets the remote's commits and merges them with `git merge-tree`, so a file never gets conflict markers. The header is merged
  per key (both sides' changes stay); the event log keeps the lines of both sides; new and
  deleted files come in. When both sides changed the text of the same file, this server's text
  stays, the other text is saved in `.cairn/conflicts/`, and Vault health names the file.

## Safety

- A file that looks like it holds a secret (a GitHub, GitLab, Hugging Face, OpenAI/Anthropic,
  AWS, Slack or Google token, or a private key) is never committed; **Settings › Advanced ›
  Project folder** lists it, and Push is refused until the secret is gone. Before a push Cairn
  scans every file version in the commits the remote does not have yet (not only the newest
  commit), names the commit and path of a secret, and pushes exactly the commit it scanned. Tokens pasted into a text are
  removed from the event log (`[removed: looks like a secret]`).
- git never runs hooks or `core.fsmonitor` of a folder (also of a folder you import), uses no
  global git settings of the server user, and only talks to https remotes (`ext::` and `fd::`
  remotes are refused; local and ssh remotes only with `CAIRN_VAULT_LOCAL_REMOTES=true`).
- Cairn never reads through a symbolic link, never reads a Markdown file over 5 MB, and refuses
  headers over 64 KB and YAML aliases that expand to a huge tree ("alias bombs").
- **Import** refuses a folder with symbolic links, Markdown files over 5 MB or more than 50,000
  files; the git history comes along as a fresh copy (no hooks or settings of the source).
- **Permissions never come from files** (see [What is not in the files](#what-is-not-in-the-files)).

## When a file has a problem

A file Cairn cannot read (broken YAML, unknown status, a link to nothing) never blocks other
files. Cairn keeps the last good state of the item and lists the file under **Settings › Advanced ›
Project folder** with the line number, for example:

> This file has a problem: status 'doing-it' is unknown — use one of: backlog, todo, doing, review, done (line 3)

Two mistakes are common when you type YAML by hand:

- **A value with `: ` in it needs quotes.** `title: Idea: use snow depth` is not valid YAML;
  write `title: "Idea: use snow depth"`. Cairn says so, with the line.
- **The same key twice.** YAML tools keep only the last one, so the first list would be lost.
  Cairn refuses such a file and names both lines ("The key related appears twice (lines 11 and
  13)"). Put the values in one list.

A value Cairn cannot use never resets the item: the item keeps its last good value, and Cairn
keeps your text in the file when it writes the file again, until you fix it. A link to a name
that is not a file stays in the file too. `cairn vault lint` prints the same list, plus the
`[[links]]` in the text of items, `project.md`, comments and free notes that point to nothing
(links inside code are left out).

## Commands

On the server (the same actions are in **Settings › Advanced › Project folder**):

```bash
cairn vault export   [--project SLUG]   # write every file from the database (safe to repeat)
cairn vault rebuild  [--project SLUG]   # make the database match the folders (files win);
                                        # also reads folders whose project is not in the database
cairn vault status   [--project SLUG]   # folder, git state, files with problems
cairn vault lint     [--project SLUG]   # check every file, change nothing
cairn vault import   PATH [--slug S]    # copy a project folder (from another Cairn) and read it
cairn vault migrate-format [--project SLUG]   # move older folders to this format (once)
```

API (owners): `POST /api/projects/<slug>/vault/push`, `.../vault/pull`, `.../vault/rebuild`,
`.../vault/export`, `.../vault/migrate-format`; `GET .../vault/status`, `GET .../export.zip`.

## Export as .zip (with history)

**Settings › Advanced › Download .zip** (`GET /api/projects/<slug>/export.zip`, members) gives
the project folder without `.git/`; `[[issue:12]]`-style links become links Obsidian can open.
**Download with history** (`?history=1`, or `cairn export --history -o FILE.zip`, 0.2.0) adds
the git history, tables and BibTeX. The .zip then looks like this:

```text
<slug>/...            the project folder, as in the plain export
<slug>.bundle         the full git history of the folder (git bundle)
tables/runs.csv       one row per run: settings and metrics as columns, with the item URL
tables/results.csv    one row per result: status, outcome, trust chip, evidence
papers.bib            the library as BibTeX (the citekeys of the papers)
README.md             what is in the .zip, who downloaded it when, and how to restore it
```

When the project slug is `tables`, the tables folder is `tables-export/`. To restore with every
version: `git clone <slug>.bundle <slug>-git`, then `cairn vault import ./<slug>-git` (or
`cairn vault rebuild` on a server that has the folder). The .zip is streamed: the server never
holds it in memory, and `cairn export` writes a temp file and renames it at the end, so an error
leaves no half file.

## Move an older folder to this format

Folders written before this format (Cairn v2 before 2026-11-19) have `cairn_type:`,
`created_by:`, `votes:` / `reactions:` maps, one `.cairn/events.jsonl` with a hash chain,
`.cairn/links.yaml`, `literature/radar.yaml`, `literature/suggestions/`, step files with an id in
the name and attachments named `<id>-<name>`. Cairn still reads them, but move them once:

```bash
cairn vault migrate-format              # all projects (stop the server first), or, while the
                                        # server runs, as an owner of one project:
# POST /api/projects/<slug>/vault/migrate-format
```

It reads hand edits first, renames step files and attachments (comment files move along),
writes every file again in this format (your own keys, comments and typed links stay), makes the
monthly event files and removes the old ones, adds `.gitattributes` (the event files merge
with `merge=union`) and the `.obsidian/` settings when the folder has none, and makes **one git
commit "Migrate file format"** per project. Running it again changes nothing. Links that a person typed in a text to an old
step file name are not changed.

## What is not in the files

Users, passwords and sessions, API tokens, agents (their names are copied into events),
notifications, follows, the search index, encrypted secrets (GitHub and W&B tokens), share
links, invites, the GitHub cache, literature suggestions, and check results of
pointers. Since the pro round also: your own Inbox state (Done, Snooze, Save, sent by e-mail),
your "E-mail me" setting, a new member's first-week list, and a run's last sign of life
(`heartbeat_at`; "Lost?" is computed from it). They live only in the database: back up the
database too.

What the pro round adds to the files, in one list: `data_used`, `end_reason` and the sections
`## Output (end)` and `## Uncommitted changes` on runs (steps have `data_used` too); `outcome`,
`checked_sha`, `checked_evidence_sha`, `checked_commit` and `check_items` on results;
`follow_up_of` on meetings; `answer: true` on comment entries; and in the event log, the
`payload.session` of agent and CLI events, `session.wrapped_up` / `session.reviewed` events,
`task.agent_state` events (an agent's state on a task) and `finding.amended` events (with the
one-line reason). A rebuild brings them back; `tests/test_pro_rebuild.py` checks the data pins,
outcomes and pinned checks, follow-ups, answers and agent sessions.

**Permissions never come from files.** The `members` list in `project.md` is a copy for reading;
visibility, roles, guest scopes and share links are set only in the app. When you change them in
a file, nothing changes (also not with **Rebuild index**), and Vault health says that the file
and the app differ. Only when the project is not in the database at all (a lost database, or
`cairn vault import` of a folder from another server) does Cairn take members and their roles
from `project.md`, as a start; the project then starts as private.

So the database can be built again from the folders (`cairn vault rebuild`). People are not in
the files, so in a new, empty database Cairn makes a **placeholder account** for each person and
agent of the event log (same id and name, no password, email `<id>@restored.cairn.local`), and
matches the members of `project.md` to them by name (a member who never did anything gets a new
id). Authors, members, assignees, votes and reactions stay, and the files do not change. A
placeholder cannot log in. To give it back to the person, an admin sets a real email and a
password:

```bash
python -m cairn.manage set-email <id>@restored.cairn.local lena@example.org
python -m cairn.manage set-password lena@example.org
```

**Recover after losing the database**, step by step:

1. Stop Cairn. Keep the project folders as they are (make a copy first if you want to be safe).
2. Restore the database from a backup if you have one ([DEPLOY.md](DEPLOY.md)). Then start
   Cairn: it reads the files that changed after the backup by itself. Done.
3. No backup: point `CAIRN_DATABASE_URL` to a new, empty database and run
   `cairn vault rebuild`. It reads every folder in `CAIRN_VAULT_DIR` and prints one line per
   project (and the files with problems).
4. Start Cairn, log in with an admin account, give the placeholder accounts back to their people
   with `set-email` and `set-password`, and set visibility, guest scopes and share links again.
5. Make share links, invites and agent tokens again: they were only in the database.
