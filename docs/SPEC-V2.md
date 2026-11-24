# Cairn — specification v2 (additions to SPEC.md)

> **2026-11 simplification.** Some parts below were later removed from the app (their files and
> DB rows are kept): Story, the Status page, presentations, brainstorm boards, the weekly digest,
> the literature radar, the live log and stages view, reactions, presence, annotations, calendar
> feeds and Explore. Lite and Full now share one page design. See docs/ARCHITECTURE.md ("Removed
> parts") and docs/ROADMAP.md.

v1 (docs/SPEC.md) is built and works. v2 **adds** to it; it does not replace anything. Every v1
feature, page, API route, MCP tool and test must keep working. Where v2 says something different
from v1, v2 wins.

v2 goals, from the owner:
1. **Everything is saved in Markdown files.** The project folder is the source of truth.
2. Many projects per user (exists) with **collaborators** (invites, more roles) and **sharing parts
   with external people** (share links, guests).
3. **GitHub**: connect several repos per project, read repos/issues/PRs/commits, create GitHub issues
   from Cairn, import GitHub issues.
4. **Story**: an abstract overview of the steps so far, with zoom from the big picture down to every
   step.
5. **Google-Docs-like reading** of every Markdown file with **comments in the right margin**.
6. Important missing pieces: paper submission + review/rebuttal tracker, weekly digest, templates,
   W&B link, version history, project export/backup.

Principles added:
- **P8 Files are the truth.** A project is a folder of plain `.md` files (YAML front matter + Markdown
  body) in a git repo. The SQL database is an index and cache that can be deleted and rebuilt from the
  folders. People can edit the files with any editor (Obsidian, VS Code); Cairn picks the change up.
- **P9 Least exposure.** External viewers see only what was shared with them. A link to anything not
  shared renders as plain text "private item" (no title leak).

---

## S. Project folders ("vault") — files are the truth

### S.0 Easy to edit by hand (owner priority — this section wins over S.1–S.3 where they differ)
The owner wants "everything in md files and easy to edit". A person must be able to open the project
folder in **Obsidian** or VS Code, read every file without knowing Cairn, and change it safely.
1. **Obsidian-compatible.** The project folder is a valid Obsidian vault. File names are unique
   human slugs (`0001-ps-vs-sea-level-pressure.md`), so Obsidian links resolve. References that
   Cairn writes use Obsidian wikilinks: `derived_from: ["[[era5-global-surface]]"]`,
   `chapter: "[[03-global-dataset]]"`. Cairn understands both `[[file-name]]`/`[[file-name|label]]`
   and the v1 form `[[issue:12]]` everywhere (front matter and body) and never rewrites what a
   person typed. Folders `.obsidian/`, `.trash/`, `.git/` and `.cairn/` are ignored by the watcher.
2. **Human front matter first.** Order keys by meaning: `title`, `status`, `stage`, `owner` /
   `assignee`, `tags`, dates, then relations, then machine keys (`id`, `cairn_type`). People are
   written by **handle** (e.g. `lena`, from `project.md` members: `handle`, `name`, `role`), agents as
   `claude-code (for lena)`; never raw user ids in entity files. Dates as `2026-11-18`, times only
   where they matter (steps). No `updated_at` churn in files: `created` is written once; "last
   updated" comes from git/mtime.
3. **Readable bodies, not YAML blobs.** Discussions: first post is the body, replies are sections
   `### lena · 2026-11-18 10:32` with a hidden marker `<!-- post:01ABC -->` on the line after. Meeting
   notes, docs, Start here: plain Markdown. Idea/decision/issue extra fields: `## Motivation`,
   `## Hypothesis`, `## Context`, `## Alternatives`, `## Workaround` sections. Votes and reactions are
   small maps by handle (`votes: {lena: 1, tom: -1}`). Comments live in a sidecar
   `comments/<same-path>.md` whose body is readable (`> quoted text` then `**lena** · date: comment`)
   with markers, and machine anchors in front matter.
4. **Brainstorm boards are Obsidian Canvas files** (`boards/<slug>.canvas`, JSON Canvas 1.0: text
   nodes = sticky notes, group nodes = clusters, colors mapped) plus `boards/<slug>.md` for the prompt,
   status and dot votes (`votes: {<node-id>: {lena: 2}}`). Moving a note in Obsidian moves it in Cairn.
5. **Never reformat a person's file.** When Cairn updates a file it changes only the fields that
   changed: round-trip YAML (`ruamel.yaml`, installed) keeps key order, comments, quoting and
   **unknown extra keys** (people may add their own properties; Cairn keeps them, shows them as
   "Extra properties" and never drops them). The body is only touched in the section that changed.
6. **Hand-created files just work.** A new `ideas/my-idea.md` with only `title:` (or even only a
   heading) becomes an idea; id/number are assigned in the DB and written into the file **later**,
   only when Cairn next writes that file (never while the person is typing; skip files modified in the
   last 30 s). Missing fields get defaults. Rename/move in Obsidian is detected (same `id`, or same
   content hash) and kept as the same entity; links still resolve because Cairn stores ids, not paths.
7. **Friendly validation.** Each type has a small schema; problems (unknown status, bad date, broken
   link) are shown on Vault health and on the entity page as "This file has a problem: status 'doing'
   is unknown — use one of: …" with the line number. `cairn vault lint` prints the same. A bad file
   never blocks other files.
8. **Edit as file, everywhere.** Every entity page has "Open file" (shows the path, opens the raw
   Markdown in the in-app editor with front-matter validation before saving). The in-app editor is a
   **live-preview** Markdown editor (CodeMirror 6 with decorations, like Obsidian's live preview:
   headings, bold, links, checkboxes, images rendered, syntax shown only on the active line), used
   in place inside the document view (module N) — no separate edit page needed.
9. **Docs for humans.** `docs/VAULT.md` shows each file type with a real-looking example, which
   fields are required, and what is safe to edit; each project folder gets a short generated
   `README.md` ("How this folder works") that Cairn keeps up to date (marked as generated).

### S.1 Location and layout
- `CAIRN_VAULT_DIR` (default `./data/vault`; in tests a temp dir). One folder per project:
  `<vault>/<project-slug>/`, each a **git repository** (`git init` on creation; git is called with
  `subprocess`, no GitPython). If `git` is missing, files are still written; history features say
  "git not available".
- Layout (folder per entity type; file names are stable after creation, a title change does **not**
  rename the file, so git history stays clean):

```
<slug>/
  project.md                    # front matter: id, slug, name, description, visibility, members
                                #   [{user_id, name, role, scopes}]; body = "Start here"
  locations/<name>.md
  datasets/<slug>.md            # front matter incl. card + pointers: [ {id, location, path, kind, ...} ]
  issues/0001-<slug>.md         # number-prefixed (4 digits) for numbered types
  annotations/<id>.md
  steps/<YYYY-MM>/<YYYY-MM-DD>-<slug>-<id8>.md
  runs/<slug>.md
  results/<slug>.md             # findings
  tasks/0001-<slug>.md
  decisions/0001-<slug>.md
  meetings/<YYYY-MM-DD>-<slug>.md
  docs/<slug>.md
  literature/papers/<slug>.md
  literature/suggestions/<id>.md
  literature/radar.yaml
  ideas/0001-<slug>.md          # votes in front matter: votes: {<user_id>: 1 | -1}
  boards/<slug>.md              # prompt in body; notes: [ {id, text, color, x, y, cluster, votes, ...} ]
  discussions/0001-<slug>.md    # first post = body; replies: posts: [ {id, author, parent, body, ...} ]
  story/<NN>-<slug>.md          # chapters (module M)
  repos/<owner>__<name>.md      # connected GitHub repos (module K)
  submissions/<slug>.md         # paper submissions + review points (module O)
  shares/<id>.md                # share-link settings, never the secret (module L)
  comments/<entity_type>/<entity_id>.md   # all comments on one entity (front matter list)
  attachments/<id>-<filename>   # figures (binary files; front matter of the owner lists them)
  .cairn/events.jsonl           # the append-only, hash-chained event log (one JSON per line)
  .cairn/links.jsonl            # optional; links may instead live in the source entity's front matter
```
- Every entity file has front matter with at least: `id`, `type`, `created_at`, `updated_at`,
  `created_by: {user: <id|null>, agent: <id|null>}`, and the entity's fields. The **main Markdown
  field** (body / notes / why / intent / description / start_here / prompt) is the file body. Other
  long Markdown fields (e.g. idea `motivation`, `hypothesis`; decision `context`, `alternatives`; step
  `how`) go in the body as `## <Field name>` sections that the parser splits back exactly.
- Links (`links` table) are stored in the **source** entity's front matter:
  `links: [{rel: derived_from, to: "dataset:01ABC…", note: ""}]`.
- Reactions are stored in the target's front matter (`reactions: {like: [<user_id>|<user>/<agent>]}`).
- Comments are stored in `comments/<type>/<id>.md` (front matter list incl. anchors, resolved,
  suggestions, guest names).
- **Not in files (instance state, DB only):** users, sessions, api_tokens, agents (names are copied
  into events), notifications, follows, search index, encrypted secrets (GitHub/W&B tokens), share and
  invite secret hashes, GitHub cache tables, presence. These are backed up with the DB, and docs say so.

### S.2 Write path (DB → files)
- A serializer registry: `cairn/vault/registry.py` with
  `register_serializer(entity_type, folder, path_for(obj)->str, to_file(db, obj)->(front_matter: dict,
  body: str), from_file(db, project, front_matter, body)->dict_of_column_values)`.
  Module S writes serializers for **all v1 entity types**; modules K/L/M/O register their own in
  `cairn/vault/serializers_<module>.py` (foundation creates the empty files and imports them).
- A SQLAlchemy session hook (`before_commit`): collect new/changed/deleted project-content objects of
  this transaction (including children: pointers → dataset file, notes → board file, posts → thread
  file, votes → idea file, comments → comments file, links → source file, reactions → target file),
  write each affected file **atomically** (temp file + rename) with stable formatting (sorted keys
  where order does not matter, block-style YAML, LF, trailing newline), append new events to
  `.cairn/events.jsonl`, and record `(project_id, path, sha256, entity_type, entity_id)` in table
  `vault_files`. A failure to write raises and rolls the transaction back.
- Git: per-project debounced auto-commit (default 3 s, `CAIRN_VAULT_GIT_COMMIT_SECONDS`), one commit
  for a burst of writes, message = the event summaries (first line = first summary, `+N more`),
  author = actor name + `<user-id@users.cairn.local>` (no real emails in git), agent actions as
  `"claude-code (for Lena)"`. Runs in a background thread with a per-project lock; tests can call
  `vault.flush_commits()`.
- Optional remote: project setting `vault_remote` (e.g. a private GitHub repo URL) + "Push now" and
  auto-push after commits; uses the owner's GitHub token (module K helper) for https remotes.

### S.3 Read path (files → DB)
- `cairn vault rebuild [--project slug]`: parse every file and **rebuild** the project-content tables
  and the search index from the folder (instance tables untouched). Events come from
  `.cairn/events.jsonl` (verify the hash chain; report breaks, never rewrite history).
- `cairn vault export [--project slug]`: write all files from the DB (migration for existing
  installs; idempotent). On startup, any project without a folder is exported automatically.
- **Watcher**: a background task (watchfiles) on `CAIRN_VAULT_DIR` (enabled by `CAIRN_VAULT_WATCH`,
  default true, false in tests; tests call `vault.ingest_path(...)` directly). For a changed file
  whose sha256 differs from `vault_files`, parse it and update the DB row(s); record an event
  `<type>.edited_in_file` (actor = the git author if a pull, else the system actor "files"). New file
  in a known folder → new entity (assign id/number if missing and write the id back). Deleted file →
  entity deleted (event). Unparsable file → keep the DB as is and show it on the **Vault health** list
  (path, error); never crash.
- Conflict rule: last writer wins, but nothing is lost: git has every version, and the event says what
  happened.
- Round-trip guarantee (tested): export(demo) → rebuild into an empty DB → export again gives
  **byte-identical** files, and all content rows are equal (ids, numbers, links, votes, comments,
  events and hashes).

### S.4 API and UI
- `GET /api/projects/{slug}/files/tree` (folders + files with titles/entity refs),
  `GET .../files/raw?path=` (text files only; path must stay inside the project folder; reject `..`,
  absolute paths, symlinks out, `.git`), `PUT .../files/raw` (edit a free Markdown file; editors only;
  optimistic `base_sha`), `GET .../files/history?path=` (git log for the file: sha, author, date,
  message), `GET .../files/at?path=&sha=` (content at a commit), `GET .../files/diff?path=&from=&to=`
  (unified diff + a JSON line diff for side-by-side view), `POST .../files/restore` (restore a version
  as a new commit, editors only), `GET .../vault/status` (git status, last commit, remote, unparsable
  files), `POST .../vault/push`, `GET .../export.zip` (the folder without `.git`; members only).
- Free Markdown files (any `.md` the user adds outside the known folders, e.g. `notes/ideas.md`) are
  allowed: they show in Files, can be read/commented (module N), and are indexed for search, but are
  not entities.
- UI: project sidebar gets **Files** (under Work): a tree, open any file in the document view (module
  N), a **History** tab with side-by-side diff and Restore, "Open folder path" shown for local
  installs, and a Vault card in Settings (path, git status, remote, Push now, Rebuild index, Download
  .zip, health list).
- "Open an existing folder as a project" (`POST /api/projects/import-folder` admin-only, and
  `cairn vault import <path>`): copies a vault folder (e.g. from another instance) and rebuilds it.

---

## K. GitHub

- **Per-user token**: user settings → GitHub: paste a fine-grained or classic token; stored
  **encrypted** (Fernet with a key derived from `CAIRN_SECRET_KEY`, helper `cairn/secrets.py`:
  `encrypt(str)->str`, `decrypt(str)->str`), never returned by any API (only `login`, `scopes`,
  `last4`, `checked_at`). "Test" calls `GET /user`. Delete button.
- **Connected repos** per project (editors): add by `owner/name` or URL; many repos per project;
  each has `why` (Markdown), default branch, `connected_by_user_id` (whose token is used for reads);
  stored in the vault (`repos/`). Public repos work without a token.
- **Sync** (pull): issues and PRs (number, title, state, labels, assignees, author, body, comment
  count, url, created/updated/closed), recent commits on the default branch (last 100: sha, message,
  author, date, url), README, latest releases. Cached in DB tables `gh_items` and `gh_commits`
  (a cache, rebuildable from GitHub, not in the vault). Background sync every
  `CAIRN_GITHUB_SYNC_MINUTES` (default 10; off in tests) with ETag/`If-None-Match`, "Sync now"
  button, rate-limit and auth errors shown clearly on the repo page.
- **Repo page** (`/p/:slug/repos/:owner/:name`): tabs Issues, Pull requests, Commits (Cairn steps
  whose `git_commit` matches show a "logged as step" chip, and vice versa the step shows the commit
  link), README (rendered), Settings. **Repos** list page under Work.
- **Create GitHub issue** from a Cairn issue, task, idea, decision, result or comment: modal (repo,
  title, body prefilled with the Cairn text + a back-link URL), created with the **acting user's**
  token; stored as link `tracks` from the Cairn entity to `github_issue:<owner>/<name>#<number>`; the
  Cairn page shows a GitHub chip with live state (open/closed) from the cache.
- **Import**: on a GitHub issue row, "Import as Cairn issue/task" (keeps a `tracks` link; idempotent).
  Optional per-repo setting "auto-import issues with label `cairn`".
- Wikilink `[[gh:owner/name#12]]` renders a chip with the title and state; entity resolver supports
  `github_issue` refs.
- MCP tools: `list_repos, list_github_issues(repo, state, q), get_github_issue, create_github_issue
  (repo, title, body, link_to?), import_github_issue, list_commits(repo), sync_repo`.
- One HTTP client (`cairn/github.py`) that tests mock (httpx MockTransport); only `api.github.com`
  (and an optional `CAIRN_GITHUB_API_URL` for GitHub Enterprise); timeouts; no network in tests.

## L. Collaborators and sharing

- Roles become: `owner` (everything), `editor` (write), `commenter` (read + comment, react, vote,
  brainstorm notes, discussion posts; no edits), `viewer` (read), `guest` (read — and comment if
  allowed — **only** the parts listed in the membership's `scopes`). Scopes are a list of sections
  (`home, ideas, boards, discussions, literature, results, tasks, meetings, decisions, docs, files,
  data, issues, runs, steps, story, repos, submissions`) and/or entity refs. One permission helper:
  `can(actor, project, action, ref_or_section)` used by every router, the feed, search, graph,
  overview, activity stream, entity resolver, impact and MCP. Guests never see members' emails.
- **Invites**: owner (or editor if the project allows) creates an invite: role, optional email,
  scopes for guests, expiry (default 14 days), max uses. Link `/invite/<token>` (token shown once,
  stored hashed). Opening it: log in or **register even when sign-up is closed**, then join. Pending
  invites list, revoke. If `CAIRN_SMTP_*` is set, send the email; otherwise copy the link.
- **Share links** (no account needed): owner/editor shares a single entity (doc, meeting, result,
  idea, board, decision, issue, run, dataset, any vault Markdown file), a section (e.g. `results`,
  `story`), or a hand-picked **collection** of refs. Options: allow comments (visitor types a name;
  comment marked "external", rate-limited, max length), expiry, optional password (argon2), revoke.
  Shows views count and last viewed. URL `/s/<token>`; token stored hashed. Shared view = minimal
  read-only layout with the project name, the shared items, the doc view of module N (comments if
  allowed); wikilinks/links to non-shared entities render as "private item"; no sidebar, no search,
  no feed. API under `/api/share/<token>/...` (separate router; never accepts session cookies for
  writes except guest comments).
- Settings → **Members & sharing** page: members with roles, pending invites, share links (status,
  views, revoke), and a "Share" button on every shareable page.
- Project list improvements: search, pin/star projects, archived filter, project cards show my role.

## M. Story (abstract overview with zoom)

- Entity `chapter`: `project_id, number, title, stage, summary (md), status
  (planned/active/done), start_date, end_date, position`; vault `story/<NN>-<slug>.md`. Items join a
  chapter by a link `part_of` (any of: step, run, result, decision, issue, meeting, task, idea, doc,
  submission). New link rel `part_of`.
- **Story page** (sidebar: first item under Home, "Story"):
  - Level 1 — **the path**: the stages data → design → code → train → eval → write → submit →
    review → release as a horizontal path (vertical on phones) with, per stage: status (not
    started / active / done), a one-line abstract (from the chapters' summaries, or an automatic
    line like "9 steps, 2 decisions, 1 open issue since Sep"), dates, a "you are here" marker on the
    latest active stage.
  - Level 2 — **chapters** of a stage: cards with title, dates, summary, key decisions/results/issues
    as chips, counts.
  - Level 3 — **items** of a chapter in time order (steps grouped by day, compact rows; decisions,
    results, issues, meetings as highlighted rows).
  - Level 4 — the entity page. Breadcrumbs `Story › eval › Global evaluation › step …`; zoom state in
    the URL; expand/collapse inline, keyboard friendly.
  - **Automatic mode**: steps/items without a chapter are grouped per stage and per month in
    "Unsorted" groups, so the story works with zero manual work.
- Curating: create/edit chapters, drag or bulk-select items (from Steps and the story) into a
  chapter, "suggest chapters" (deterministic: cluster by stage + time gaps > 10 days) the user can
  accept. Agents write summaries via MCP: `get_story(level, stage?, chapter?)`, `create_chapter`,
  `update_chapter`, `assign_to_chapter(refs, chapter)`.
- The story is shareable (module L section `story`) and is on the Overview as a compact strip.

## N. Document view (Google-Docs-like) with margin comments

- One reusable **DocumentView** component used for docs, meeting notes, Start here, idea/decision/
  issue/result bodies (read mode), discussion first posts, and any vault Markdown file (Files page),
  plus the shared view (module L).
- Layout: a centered "page" (max ~780 px, comfortable type, white page on a soft background in light
  mode; proper dark mode), a left outline (headings, sticky; hidden on small screens), and a **right
  margin with comment cards aligned to their anchor** in the text (cards stack without overlapping;
  the active card moves next to its highlight). Highlights in the text for anchored comments; hover or
  click links the highlight and the card. Mobile: comments as a bottom sheet with a count badge.
- Select text → floating toolbar: **Comment**, **Suggest edit** (proposed replacement for the
  selected text), **Copy link to here**. Comment cards: author (person, agent or external), time,
  Markdown body, replies, @mentions (notifications), reactions, **Resolve/Reopen**, "show resolved".
  Suggestions show old → new; **Accept** applies the edit through the normal write path (optimistic
  concurrency; creates a new version / git commit; event `doc.suggestion_accepted`), **Reject**.
  Comments whose text no longer exists go to a "Detached comments" group at the end.
- Rendering: GFM, KaTeX math (`$…$`, `$$…$$`), code highlighting, Mermaid diagrams (lazy-loaded),
  images from attachments, wikilink chips, task-list checkboxes (toggle = edit for editors), heading
  anchors. Print CSS so "Print / Save as PDF" gives a clean document.
- **Edit** switches the page in place to a **live-preview** Markdown editor (see S.0.8; CodeMirror 6
  decorations, Obsidian-like; the v1 split editor stays available as "Source mode"); **History**
  opens the git history from module S (side-by-side diff, restore). **Presence**: avatars of people
  viewing the document now and a soft warning "Lena is editing" (heartbeat endpoint, 20 s TTL, in
  memory).
- Anchors use `{quote, prefix, suffix}` (v1 format) plus optional `{heading_path}`; re-anchoring by
  fuzzy match after edits.

## O. Things that were missing

- **O1 Paper submission and review tracker.** Entity `submission`: title, venue, track, deadline,
  status (`drafting/submitted/under_review/rebuttal/accepted/rejected/withdrawn/camera_ready/
  published`), links to the paper doc, repos, arXiv/OpenReview URL, decision date. **Review points**
  inside a submission: reviewer (R1…), the point (quote), category (`clarity/experiment/related_work/
  novelty/other`), our response (Markdown), status (`todo/drafted/done/wont_address`), linked
  tasks/runs. Rebuttal view: one page with all points grouped by reviewer, progress bar, "Export
  rebuttal as Markdown". Vault `submissions/<slug>.md` (points as `## R1.3 …` sections or a front
  matter list — must round-trip). Pages under Work → **Papers out** (name in UI: "Submissions").
  MCP: `list_submissions, add_review_point, draft_response, update_review_point`.
- **O2 Weekly digest.** Page "This week" (and any date range) per project: new results, decisions,
  issues opened/fixed, ideas, steps per stage, who did what (people and agents), upcoming deadlines
  (tasks, submissions). Generated deterministically from events. Optional email to members who opt in
  (`CAIRN_SMTP_*`, weekly, off by default). MCP `get_digest(since)` so agents can write a narrative
  version, which can be saved as a doc.
- **O3 Templates.** Project templates on "New project": Empty, ML research (chapters for each stage,
  a Start here skeleton, doc templates). Doc templates on "New doc": Meeting notes, Experiment
  report, Paper draft, Rebuttal, Dataset card, Onboarding guide. Templates are Markdown files in
  `src/cairn/templates/`.
- **O4 Weights & Biases link.** Per-user W&B API key (encrypted, like GitHub). On a run with a W&B
  `tracker_url`, "Fetch from W&B" pulls summary metrics + config into the run (read-only).
  `cairn import wandb <entity>/<project> [--group G]` creates/updates runs (idempotent by run id).
  HTTP via one client that tests mock (`api.wandb.ai` GraphQL); no network in tests.
- **O5 Export.** Download the project folder as .zip (module S), and print/PDF of documents (module N).

## Not in v2 (stay on docs/ROADMAP.md)
Real-time co-editing (Yjs), iroh P2P sync of project folders, desktop app (Tauri), OAuth/SSO login
(GitHub login can reuse module K later), Slack/Mattermost notifications, Zotero sync, E2E
encryption, DOI/Zenodo snapshots, compute launching.

## Quality bar (v2)
- All v1 tests still pass, plus tests for every v2 module (happy path, permissions incl. commenter
  and guest and share links, private isolation, agent actor, vault round-trip).
- `make test` and `make check` green. UI works at 1280 px and 390 px, light and dark, no console
  errors. Simple English in all UI text.
- No real project data in the repo; the demo seed stays fictional and gains v2 content (chapters,
  a submission with review points, a share link, a fictional repo record without network).

## U. UI rules from the owner (apply to v1 and v2 pages)
1. **Collapsible sidebars.** The left project navigation can collapse to an icon rail (tooltips on
   hover; toggle button + keyboard shortcut `[`), and right-side columns can collapse too: the Home
   feed side column (Start here, active discussions…), the side column of `EntityPageShell`, and the
   comment margin of the document view (collapsed = a thin bar with a comment count). The state is
   remembered per user in localStorage (wrapped in try/catch). On phones the left nav stays a drawer.
2. **No duplicate navigation.** Every destination has one obvious way to reach it on a page. Remove
   the Home/Overview tabs at the top of the project pages (`HomeTabs`) — the sidebar already has
   both — and remove any other button, tab or link that goes to the same page as a control right
   next to it (e.g. page-header buttons that repeat a sidebar item). Keep contextual links that go to
   a specific filtered view or item. Hide "Sign up" when sign-up is off (show "Have an invite link?
   Open it to join." on the login page instead).

## P. Status and presentations (owner request)
Goal: one clean page that shows the **current situation** — the data we use now, the models we
tried and which is best, the main results — without the history noise, and a way to turn it (and
any picked items) into a **presentation**.
1. **Status page** (`/p/:slug/status`, sidebar under Share as "Status"; replaces nothing): sections
   - **Data now**: active datasets only (legacy/deprecated hidden behind "show old"), one line each
     (what, resolution, coverage, where), with open data issues as warnings.
   - **Models**: runs grouped by `group`/chapter; per group the best run by a chosen metric, a small
     metrics table (best vs baseline), status, link to config; failed/discarded hidden by default.
   - **Results**: findings with status `checked`/`published` (drafts behind a toggle), each with
     claim, key figure thumbnail, evidence links.
   - **Decisions in force** (accepted, not superseded), **Open questions** (open discussions,
     open issues), **Next steps** (top tasks), **Paper status** (submissions).
   - Each section can be pinned/curated: "pin to status" on any dataset/run/result/decision; when
     nothing is pinned, sensible automatic picks are shown. Curation lives in the vault as
     `status.md` (front matter lists of pinned refs + optional text per section), easy to edit.
2. **Presentations are Markdown files** in `presentations/<slug>.md`, Marp-compatible (`---` slide
   separators, front matter `marp: true`, `theme`, `paginate`), so they are readable and editable in
   any editor and can be exported with Marp too.
   - "Make presentation from Status" generates a draft deck: title slide, Goal, Data now, Models
     (table), one slide per pinned result (claim + figure + evidence), Decisions, Open questions,
     Next steps. Machine markers use hidden Markdown link-reference lines `[//]: # (cairn:ref run:…)`;
     data blocks are `[//]: # (cairn:data <key> sha:<hex>[ pinned])` … `[//]: # (cairn:end)` with a
     blank line around the body (not the `id=… hash=…` form of the research notes), NEVER
     HTML comments (Marp turns every non-directive HTML comment into a presenter note). Generated
     tables/numbers live in hashed data blocks; "Refresh from data" replaces a block only when its hash
     shows nobody edited it, otherwise offers "take new / keep mine"; text outside blocks, notes and
     slide order are never touched; one git commit per refresh after a dry-run diff.
   - **Add to presentation** action on results, runs, datasets, decisions, figures, story chapters
     (slot button in EntityPageShell): appends a slide to a chosen deck.
   - Deck editor: the live-preview Markdown editor (S.0.8) next to a slide preview; reorder slides by
     drag in a thumbnail strip; speaker notes = plain HTML comments `<!-- … -->` (Marp convention).
   - **Present mode**: full screen, arrow keys/space, slide counter, presenter view with notes
     (second window), clean 16:9 theme matching Cairn (light and dark), figures from attachments,
     KaTeX math and tables.
   - Export: **PDF** (print CSS, one slide per page, 16:9) and **download .md**; if Marp CLI is not
     available on the server, PDF is browser print only. Share a deck with external people via a
     share link (module L) in present mode.
   - Rendering: `@marp-team/marp-core` (MIT) loaded only on deck pages, `html: false`, `script: false`,
     rendered into a Shadow DOM, CSS filtered (no remote `url()`), KaTeX instead of MathJax, fonts and
     emoji served locally; PDF via print CSS (`@page` 1280×720); editable PPTX via `pptxgenjs` in the
     browser (optional). Details and examples: research notes in the final-round brief.
   - MCP tools: `get_status`, `make_presentation(from: status|refs, title)`,
     `add_slide(deck, ref|markdown)`, so an agent can draft a talk.

## S.5 Frozen file format decisions (from the overnight audit; these WIN over S.0–S.4)
1. No `type`/`cairn_type` key: the folder decides the type (`type` stays free for people).
2. People: `by: lena`, `via: claude-code` (agent), never ids or nested `created_by` maps. `created:` once;
   no `created_at`/`updated_at` in files. Dates `2026-11-18`; times only on steps/meetings as
   `2026-11-18T10:32` in the project time zone (`timezone:` in project.md); DB stays UTC.
3. Relations are their own list keys with quoted wikilinks: `derived_from: ["[[era5-global-surface]]"]`,
   `part_of`, `related`, `run`, `affects`, `evidence` — no `links: [{rel,to}]`, no `.cairn/links.jsonl`.
   Links Cairn writes: `[[<basename>|<label>]]` (e.g. `[[0012-ps-bias-in-era5|#12]]`); base names are
   unique per project (case-insensitive); `[[issue:12]]` is still read, never rewritten.
4. Votes/reactions as flat lists: `upvotes: [lena]`, `downvotes: [tom]`, `reactions_like: [lena]`.
   Nested maps only for machine data people rarely edit (pointers, board dot votes).
5. Events: `.cairn/events/YYYY-MM.jsonl` with `merge=union` in `.gitattributes`, **no hash chain in
   files**; rebuild dedupes by id, sorts by (ts, id) and recomputes the chain in the DB.
6. Steps: `steps/2026-11/2026-11-18-regrid-era5.md` (no id suffix; `-2` on a clash).
7. Comments: `comments/<same path as target, without .md>.comments.md` (changed in the final review:
   the `.comments` part keeps base names unique, S.5.3; the old `comments/<same path>.md` is still
   read and replaced on the next write), one `## Thread` per root comment, readable bodies,
   machine data in HTML comments.
8. Attachments: `attachments/<date>-<name>.<ext>`, dedupe by sha256, listed in the owner's front matter.
9. Boards: text + layout editable in `boards/<slug>.canvas` (no extra keys on canvas nodes); votes,
   authors, promotions in `boards/<slug>.md`.
10. Not in files (security): members (project.md may hold a READ-ONLY mirror: handle, name, role —
    ignored on ingest), visibility, shares (no `shares/` folder), anything secret. Permissions never
    come from files.
11. `literature/radar.md` (not .yaml); radar suggestions are not files, only accepted papers are. No
    churn fields in files (pointer status/last_checked_at, share views, presence, caches); board moves
    debounced 10 s.
12. Round-trip: byte-identical for files Cairn wrote; for hand-written files "minimal diff" (change
    one field → one line changes). YAML writer: ruamel width 4096, preserve quotes, keep list indent,
    always quote wikilinks and YAML-1.1-ambiguous strings (`no`, `on`, `0012`, `1.10`, `10:32`);
    lenient reader (BOM, CRLF, `[[x]]` parsed as nested list).
13. Write path: lost-update guard (disk sha ≠ vault_files sha → ingest disk first, merge per key;
    body conflict → conflict record on Vault health); stage only written paths (never `git add -A`),
    never amend/rebase/force-push; commit within 60 s max; author `<handle>@users.cairn.local`,
    committer "Cairn", trailer `Cairn-Events: a..b`; secret scan before commit (a file with a secret is
    not committed); auto-push OFF until the remote is verified private.
14. Read path: merge after pull with `git merge-tree` (no conflict markers ever); watcher ignores
    editor temp files, settle window, delete delay 2 s, reconcile scan every 5 min, one
    `edited_in_file` event per batch; mass-delete guard (>20 files or >10% → pause and ask); duplicate
    ids/numbers: the older file keeps it.
15. Body sections: main field = text before the first known `## Field`; unknown headings stay inside
    the current field; no empty sections written.
16. On init: `.gitattributes`, `.gitignore` (`.cairn/cache/`), `.obsidian/app.json` + `types.json` only
    when `.obsidian/` is missing; generated README not regenerated after a person edits it. Refuse a
    vault dir inside iCloud/Dropbox/OneDrive folders.

**Implementation status of S.5 (updated after the final round, 2026-11-19).** The format that
Cairn writes is described in docs/VAULT.md; `cairn vault migrate-format` moves an older folder to it
(idempotent, one git commit per project).
- Done: 1, 2 (`by`/`via`, dates, the project `timezone:`), 3 (relation lists with quoted
  wikilinks, `[[basename|#N]]` labels, `point_links:` in submission files instead of
  `.cairn/links.yaml`), 4, 5, 6, 7, 8, 9, 10, 12, 13, 14 (`git merge-tree` pull; folders in a
  merge, rebase or detached HEAD are not read), 15, 16; 11 except the board-move debounce.
- Later: the 10 s debounce of board position changes (11), a `vault_conflicts` table and a 5-minute
  pull poll (conflicts are files in `.cairn/conflicts/` shown on Vault health; pull is on request).
- The files also hold the final-round fields: result `checked_by`/`checked_at`/`check_note`, step
  `done_on` and an `## Outcome` section, run `code`/`environment`/`seed`/`compute`, paper
  `citekey`, and `agent_rules` in project.md.

## U.3 Navigation decision (D4 from the audit)
Sidebar (17 rows): top **Home** (tabs Feed / This week), **Status**, **Story** (tabs Path / Map = old
Graph / Numbers = old Overview widgets), **Results**; THINK **Ideas** (tabs Ideas / Boards),
**Discussions**, **Literature**; WORK **Tasks**, **Meetings**, **Decisions**, **Docs** (tabs Docs / All
files / Presentations), **Submissions**; TRACE **Data**, **Issues**, **Runs** (Runs / Steps), **Log**
(By day / Live / Stages), **Code** (= Repos); footer icons **Settings**, **Agents**. Old URLs redirect
to the right tab.
