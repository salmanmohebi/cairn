# Roadmap

What Cairn does not do yet. The data model (append-only events; string ids; metadata only;
project folders of plain Markdown files) is built so that none of these needs a rewrite.

## Not in v2 (from SPEC-V2 "Not in v2" and SPEC §7)

- **Real-time co-editing** of docs (Yjs). Today: versions with conflict detection, margin
  comments and suggested edits, and a soft "Lena is editing" warning. When two people save the
  same version, the second one sees the difference and merges by hand.
- **Peer-to-peer sync** of project folders between Cairn servers (iroh), for example a laptop
  copy that syncs with the team server. Today: a git remote per project and **Push now**.
- **Desktop app** (Tauri) with offline use.
- **OAuth / single sign-on** login (GitHub, ORCID, SWITCH edu-ID, institutional SSO). Today:
  e-mail and password, invite links, and API tokens for agents and the CLI. GitHub login can reuse
  the GitHub client later.
- **Slack / Mattermost notifications.** Today: in-app notifications and an optional weekly e-mail.
- **Zotero sync** of the literature list.
- **End-to-end encryption** of project content.
- **DOI / Zenodo snapshot** of a project or a result, and **RO-Crate export** (datasets, runs,
  steps and their links as a research object). Today: download the project folder as .zip.
- **Launching compute** (Slurm jobs, cloud runs) from Cairn. Today Cairn records work that runs
  elsewhere (`cairn run`, MCP `start_step` / `finish_step`).

## File format (SPEC-V2 S.5): done in the final round

The frozen file format is in place (docs/VAULT.md), with `cairn vault migrate-format` for older
folders. Left over: board moves are not debounced yet (a position-only change rewrites the
`.canvas` file at once), there is no `vault_conflicts` table (conflicts are files in
`.cairn/conflicts/`; the background pull runs every `CAIRN_VAULT_PULL_MINUTES`), and front matter
with small YAML anchors is still read (alias bombs and front matter over 64 KB are refused).

## Known gaps after v2

Project folders
- After `cairn vault export` into an empty folder and a rebuild into a new database, review points
  lose who made them and when, and links, votes, reactions and memberships get new row ids (their
  content stays). A person's own extra keys exist only in the file, so an export into an empty
  folder (not the normal case) does not have them.
- The demo writes its step files before it moves the dates back, so demo step files are named
  after the day the demo was made, not the `created:` date.

Story and imports
- Imported v1 items (meetings, issues) carry the import date when the source had none, so the
  story can place an old issue in the month of the import. Meetings without a title show as
  "Meeting <date>".
- "Suggest chapters" groups by stage and time gaps only. After a git import, where most steps
  are `code`, the suggestions are big and need hand curation.
- The fictional demo shows every v2 feature; a project seeded by an older Cairn has no chapters,
  submission, share link or repo record until someone adds them (or the demo is seeded again).

Sharing
- Share links have one option for people outside the team: allow comments. They do not yet have
  "only checked or published results" or "hide team comments"; draft results and internal
  comments of a shared item are visible to the visitor. Share only what is ready.
- In a **public** project anyone can read everything, so guest scopes hide nothing there. The
  invite and member forms say so.

Accounts and admin
- No admin page: create users with `python -m cairn.manage add-user` when sign-up is closed and
  no invite is used ([DEPLOY.md](DEPLOY.md)). "Forgot password" e-mails work only when SMTP is
  set; without it an admin resets the password with `manage set-password`.
- Members have no nicknames or aliases (for matching a short name in meeting minutes to a member;
  handles such as `lena` and first names work).

Agents and MCP
- `get_notifications` is one tool for reading and for marking as read, so MCP clients see it as a
  write tool. Split it into a read-only tool and `mark_notifications_read`.
- Results have "Request a check" (REST and MCP `request_check`). Docs and tasks in "review" still
  have no reviewer field.

Feed, search and activity
- Feed snippets show `#12` or a short key for `[[type:key]]` links (no title lookup in the
  feed, to keep it to a few queries). Docs, discussions and search show titles.
- The Home feed is ordered by when something was logged. A step logged today for work done last
  month appears as new; ordering steps by `started_at`, or a "logged later" marker, would read
  better.
- Votes are still one row each on the Activity page (reactions are grouped and hidden by
  default since the final round).

Data and lineage
- Impact treats every step input as lineage, so a step that only read a run (a check) shows up in
  "what does this bug break?". Steps need a "used" relation besides "derived from".
- The manifest (`cairn.yaml`) cannot yet say `compare_to` for runs, `fixes` / `produced_by` links,
  or name a pointer by path in `affects`.
- The checker trusts location roots stored in the project. It should show new or changed roots
  and ask before it checks them, and refuse roots like `/` or `$HOME`.
- Folder and zarr pointers get no size (walking large stores is slow). An opt-in `--sizes` with a
  limit would help.

Storage and scale
- Postgres: supported through `CAIRN_DATABASE_URL`, but the Docker image does not include a
  Postgres driver yet, search falls back to `ILIKE` (no full-text index), and per-project write
  locks are not tested under load.
- Attachments are stored on local disk; S3-compatible storage is planned.

## Next after the final round (PLAN section D)

The final round (2026-11) made Cairn ready for a **small, closed group** behind Caddy: closed
sign-up with invites, safe production config, backups, least-privilege agent tokens, a calmer UI
and a few research features. These come next, highest value first:

- **Pin the data version at use**: `links.meta` with dataset version, pointer checksum and
  mtime; a `used` relation that is not lineage; impact skips items after the fix; opt-in
  `cairn check --hash`.
- **Issue postmortem fields** (root cause, how found, prevention, introduced_by), declarative data
  checks in `cairn.yaml`, and a "Gotchas" tab on datasets.
- **Review requests** for any item (a generic table, "Request review", "My reviews"), and a
  cross-project **My work** page.
- **Agent extras**: fewer tools (45 → about 25) with toolsets (`/mcp?tools=log`), undo of an
  agent session (compensating events), an upload URL for figures instead of base64,
  `end_session` handoff notes, `check_inputs` and `get_rerun` tools, an agent audit view, a
  `cairn agent setup` command and a Claude Code plugin, and agent attribution for edits made in
  files (commit trailer `Cairn-Agent:`).
- Sign-up **approval mode**, e-mail verification, an admin page (users, background jobs),
  report content / block user, locking a discussion.
- A session list per device; e-mails before API tokens expire.

Research features:
- Figure provenance (attachment → run, commit, script, data); seeds and error bars over run
  groups; a paper kit (Data, Methods, Setup and Compute drafts); a reproducibility checklist per
  submission (NeurIPS/ICML item lists as data files); a submission snapshot (vault tag + repo
  commits); contributors with ORCID, CRediT, an AI-use statement and CITATION.cff.
- RO-Crate / PROV-O in export.zip; a "Publish an open version" flow (leak check → clean repo →
  Zenodo DOI); dataset cards with Croissant / Datasheets fields; ADR fields on decisions
  (consequences, deciders, evidence, revisit_when); Story lessons and dead ends; model cards; a
  prediction log for runs.
- A paper watcher that links new papers to open ideas, citation alerts, reading state per person.
- Research templates (DMP, datasheet, model card, experiment report, postmortem); W&B import of
  code and environment fields; MLflow, DVC and Hugging Face importers; trusted timestamps
  (RFC 3161).

Integrations and platform:
- Outgoing webhooks (Slack / Mattermost / Matrix, HMAC); a PWA with share target and a capture
  inbox; meeting mode (append-only bullets); groups above projects (D8); per-project module
  switches and per-user sidebar hiding (D21); a curated public project page; routines (scheduled
  agent jobs picked up over MCP); propose-mode tokens with an Inbox; MCP OAuth 2.1 (D9).
- Postgres with a psycopg extra and CI on Postgres (D3); a shared SSE fan-out; an actor cache per
  request (fewer queries); virtual lists for Graph and Ideas; a one-column Kanban on phones and a
  floating "+ New"; Yjs co-editing later, with the file as the snapshot (D7); a GitHub push
  webhook for vault pulls; guest change proposals as branches; a `publish: true` property for
  public pages.

## Left open by the final round (lane notes)

Security and ops
- Rate limits and the login limiter are in memory and per process (one worker, D3); a restart
  resets them. "Register 5/h per IP" can block a group behind one NAT address (invites use the
  same limit).
- The `events/verify` cache is keyed on (last seq, event count): a change to an old event row
  without a new event shows only after the next event.
- The REST log-token rules (`permissions.LOG_ROUTES`) and the MCP rules (`LOG_TOOLS`) are two
  lists to keep in step. New write routes are refused for log tokens until they are listed.
- The Docker image is about 370 MB (the plan said about 300 MB): Debian's git needs perl.
- Caddy was checked with `caddy validate` and a log-masking test, not with real HTTPS.
- `katex` below 0.19 has a low-severity advisory (through mermaid, rehype-katex, remark-math);
  0.19 is a breaking change. Marp also brings its own KaTeX 0.17.
- No GitHub Actions CI (Dependabot only).
- A bad production config stops the server with a Python traceback; a one-line exit would read
  better in `docker compose logs`.
- An account can be deleted even when it is the last admin (an admin can be made again with the
  CLI). Password reset tokens are signed, not stored (single use through the password hash).

Data, results and agents
- `POST step` takes about 33 queries (47 with the file write); the plan's budget was 20. Most of
  the rest are vault hooks, permissions and `created_by` loading.
- `needs_recheck` looks at when an issue was opened or fixed; an `affects` link added later to an
  old issue, or a changed evidence list, does not trigger a re-check.
- Redaction hides machine details (cwd, env, host, roots) but not a step `command` or a run
  `config`, which can also hold paths.
- REST create routes with a repeated `client_key` return the old row without `duplicate: true`
  (MCP has the flag).
- The prompt-injection detector is a simple pattern match: it warns, it blocks nothing.
- "Since your last session" in `briefing` counts from the agent's own last event; an agent that
  only read sees everything since the start.
- MCP extras not built yet: `lint_deck`, `hide_from_status`, `set_status_text`,
  `get_status(format="md")`, and the `event`, `duration`, `figure`, `after` and `keep` options of
  the deck tools. The aliases `comment_on` and `list_doc_comments` were not added (the tools are
  `add_anchored_comment` and `list_comments`).

Interface
- Docs and meetings do not use the new properties panel yet (results and runs use it since
  Cairn Lite; tasks, decisions, ideas, issues, datasets, discussions, papers, submissions and
  steps did already).
- The bell menu shows the project slug, not its name (the Inbox shows the name).
- Inbox Unread / All still uses underline tabs.
- Marking a talk as given is a button, not automatic. Not built: putting the audience window on
  the second screen, "follow the presenter", a Beamer export, a server-side Marp CLI, a "since
  last meeting" deck, and an unhide button per hidden Status item.
- The deck editor's live preview is off by default; the presenter view reads the saved file.
- The .pptx export rebuilds slides from the Markdown, not from the theme.
- Shared decks cannot show images written as relative paths yet (the share API has no image map).
- Weekly digest lines for trail health and results that need a re-check (PLAN E22) are not in yet.
- The calendar feed has no rebuttal dates (submissions have only a deadline and a decision date).

## Ideas and open findings from the last review (2026-11-19)

Fixed in the last round: wrapped first sentences on slides and status lines, ragged lines on the
Goal slide (it now shows the project goal, then "Where we stand"), a difference instead of a %
change for signed metrics such as a bias, group tables that keep the chosen variable first and
skip `*_baseline` reference values, `a/b` time ranges on dataset cards, present mode following
the URL `#slide`, the overflow check on slides with a split background, `migrate-format` adding
`.gitattributes` and `.obsidian/`, MCP `get_status` `can_edit`, dry-run refresh for log and read
tokens, handles in `request_check`, "compared to" for a baseline picked automatically, backup
tables without empty rows, the auto-push text in Settings, fullscreen only after a click, the
drawer focus trap, axe fixes (roles, keyboard-scrollable code blocks, contrast), draft and
"won't address" labels in the rebuttal export, figure captions in share views, "someone (in a
file)" for items made by hand, the Reproduce card using steps linked by `produced_by`, the Mark
fixed dialog showing the fix already linked, "Report an issue" in the dataset header, title and
date from a plain first line of pasted minutes, duplicate YAML keys refused with both lines,
and a hint for values with `: ` that need quotes.

Still open (small):
- Links Cairn writes in v1 form (`[[pointer:<id>]]`, `[[board:<id>]]`, `[[issue:5]]` in
  generated text) do not resolve in Obsidian. Write `[[<board-slug>|board]]` and a readable
  pointer form, and offer "convert v1 links" in `migrate-format`.
- Discussion files keep `last_activity:` (a churn field, S.5.11) and a `posts:` list that
  repeats the body; tasks keep `position:`. Drop or move machine-only keys to the end.
- Link notes are written inside the wikilink value (`"[[x]] discussion about"`); keep notes in
  a separate key.
- Cairn moves a key a person added in their own place on the next write (new keys are not kept
  in place), and YAML error lines can point past the real error (a broken quote). A bad date
  (`due: 2026-13-45`) gives no key name or line and refuses the whole file. The `project.md`
  role warning names the `members:` line.
- Changing `timezone:` in `project.md` rewrites front-matter times but not the readable times in
  bodies, new comment lines use UTC, and the commit message does not say so. No UI sets the
  project time zone.
- Git messages: a hand rename reads as "Edited", a change in the 30 s quiet window becomes two
  commits with the same message, "Refresh from data" reads as "Edited the file", hand edits do
  not say what changed.
- `status.md`: an unresolved pin or a misspelled key is ignored without a problem, and an app
  pin can replace a hand-typed pin line.
- After a rename, the comment file's `target:` keeps the old name until the next full write.
- Deleting `boards/<x>.md` leaves the `.canvas`; the "copy of a file" health note stays after it
  is resolved; numbers of deleted items are given again.
- Readability of some files: `## Raw minutes` repeats the note, annotation files are named by
  id, board files list notes by id only, empty keys on submissions, file names cut mid-word,
  overlapping demo canvas groups, hand-made files get `id:` before `number:`.
- Story path: a chapter's stage overrides its steps' own stage, several stages are "active" at
  once, and a stage before a done stage can show "not started". Mark a stage done when a later
  one is done, and use each step's own stage.
- MCP: unknown arguments are dropped without a hint (`what=` for `title=`), "did you mean"
  suggests ids instead of slugs, a step that fixes issue #1 is warned about issue #1, `impact`
  answers are large, and a first-session `briefing` lists everything since the start.
- Navigation: the project name shows three times on Home; Settings and Agents are in the footer
  and in the header menu; a deck page highlights Docs, not Status.
- Start here can be read only in the narrow Home column; editing it is under Story → Numbers.
- The sidebar project name can run under the header icon at 1280 px, and the sidebar
  background stops at the window height on long pages. Header buttons squeeze long titles on
  result and issue pages.
- Status rounds 0.9996 to "1" in some places.

Ideas:
- One trust chip per result and run (checked / not checked / affected by an open issue / made
  before a fix) on Results, Status, Story, slides and MCP; require "checked" before "published".
- Serve each project folder as a git remote from Cairn (smart HTTP with Cairn tokens), so
  `git clone` and the Obsidian Git plugin work without GitHub.
- Two-way link between meeting action items and tasks (checkbox and task status in sync).
- "Freeze this status" for a talk or paper (git tag + deck + status.md, read-only link), and
  simple SVG charts from run metrics on Status and slides.
- Smaller MCP tool sets per scope (`/mcp?tools=log`, about 15 tools).
- Type-aware labels in `status.md` (`issue #5`, `discussion #5`, `D11`) instead of `#5`.
- Share links: "show team comments" off by default for people outside the team.
- Notify a result's author (and the person behind an agent) when it is checked or needs a new
  check.
- A Share button on the deck page, and generated speaker notes (evidence, check status, who
  checked).
- The invite "link ready" dialog should show role, e-mail and end date next to the link.
- Conflict copies in a visible `conflicts/` folder (Obsidian hides `.cairn/`), relation keys as
  `multitext` in `.obsidian/types.json`, and the changed keys in `edited_in_file` events.

## Cairn Lite: left open (2026-11-24)

Small findings from the Lite review that were not fixed. Full mode is not affected unless said.

- Lite Tasks has no "Assigned to me" filter any more (only search). It can still be set by URL
  (`?assignee=me`) and shows as a removable chip, and Full keeps all filters.
- Full mode still has one DocumentView per field on Decision, Idea, Issue and Step, with separate
  margins. This was left on purpose so Full stays as it is today; switching Full to `sections` is
  a one-line change per page if the owner wants it.
- The Issue page in Lite still shows the "Affects" box with its "+ Add" button and an
  always-visible ×. It is less calm than the rest of Lite.
- The Decision edit form still shows raw `[[wikilink]]` text, with no hint. This was judged
  acceptable; a hint would also change Full.
- Full-mode notes on a field in a narrow box (the Issue workaround) open in their own Comments
  sheet. This is not new. A test script could not reopen resolved notes there; the note itself
  was saved correctly.
- In Lite the reproduce checklist (opened with Show) still uses red X icons for the missing
  checks; a neutral "missing" mark would be calmer.
- The sidebar top in Lite now holds only the collapse button, so there is a little empty space
  above the 8 rows.
