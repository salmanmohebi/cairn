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

## File format: the rest of SPEC-V2 S.5

SPEC-V2 S.5 fixes a newer file format. These points are planned as **one** format change with a
migration of existing folders and a round-trip test (docs/VAULT.md describes the format of today):

- no `cairn_type:` key (the folder says the type); `by:` / `via:` instead of `created_by:`;
  `created:` as a date (times only on steps and meetings, in the project time zone);
- votes and reactions as flat lists (`upvotes: [lena]`, `reactions_like: [tom]`);
- events in `.cairn/events/YYYY-MM.jsonl` without the hash chain in files;
- step files without the id suffix; attachments named `<date>-<name>`;
- `literature/radar.md` instead of `radar.yaml`, and radar suggestions not as files;
- no `user_id` in the members of `project.md`;
- merge after `git pull` with `git merge-tree`.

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
  no invite is used ([DEPLOY.md](DEPLOY.md)). No "forgot password" e-mail.
- Members have no nicknames or aliases (for matching a short name in meeting minutes to a member;
  handles such as `lena` and first names work).

Agents and MCP
- `get_notifications` is one tool for reading and for marking as read, so MCP clients see it as a
  write tool. Split it into a read-only tool and `mark_notifications_read`.
- Nobody can ask a teammate for a review yet: the `review_requested` notification reason exists,
  but no route or tool sets a reviewer (results, docs, tasks in "review").

Feed, search and activity
- Feed cards and search snippets can still show raw Markdown (`**`, tables).
- The Home feed is ordered by when something was logged. A step logged today for work done last
  month appears as new; ordering steps by `started_at`, or a "logged later" marker, would read
  better.
- The Activity page shows every reaction and vote as its own row. It needs a filter by kind and
  grouping of small events.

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
