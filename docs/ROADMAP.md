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
`.canvas` file at once), there is no `vault_conflicts` table and no 5-minute pull poll (pull is
"Pull now" or `POST /vault/pull`; conflicts are files in `.cairn/conflicts/`), and front matter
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
- Results, runs, docs and meetings do not use the new properties panel yet (tasks, decisions,
  ideas, issues, datasets, discussions, papers, submissions and steps do).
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
