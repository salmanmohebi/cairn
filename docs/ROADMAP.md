# Roadmap

What Cairn v1 does not do yet. The data model (append-only, hash-chained events; string ids;
metadata only) is built so that none of these needs a rewrite.

## Not in v1 (from SPEC §7)

- **Real-time co-editing** of docs (Yjs). Today docs use versions with conflict detection: when
  two people save the same version, the second one sees the difference and merges by hand.
- **Peer-to-peer sync** between Cairn servers (iroh tickets), for example a laptop copy that syncs
  with the team server.
- **Desktop app** (Tauri) with offline use.
- **End-to-end encryption** of project content.
- **OAuth / single sign-on** login (GitHub, ORCID, SWITCH edu-ID, institutional SSO). Today: email
  and password, plus API tokens for agents and the CLI.
- **RO-Crate export** of a project (datasets, runs, steps and their links as a research object).
- **DOI / Zenodo snapshot** of a project or a result.
- **Launching compute** (Slurm jobs, cloud runs) from Cairn. Today Cairn records work that runs
  elsewhere (`cairn run`, MCP `start_step` / `finish_step`).

## Known gaps after v1

Accounts and admin
- No admin page: create users with `python -m cairn.manage add-user` when sign-up is closed
  ([DEPLOY.md](DEPLOY.md)). No email invites and no "forgot password" email.
- Members have no nicknames or aliases (for matching a short name in meeting minutes to a member).

Agents and MCP
- `get_notifications` is one tool for reading and for marking as read, so MCP clients see it as a
  write tool. Split it into a read-only tool and `mark_notifications_read`.
- Nobody can ask a teammate for a review yet: the `review_requested` notification reason exists,
  but no route or tool sets a reviewer (results, docs, tasks in "review").

Feed, search and activity
- Feed cards, idea cards and search snippets show raw refs (`run:unet-b`) and Markdown (`**`,
  tables) instead of titles and plain text.
- The Home feed is ordered by when something was logged. A step logged today for work done last
  month appears as new; ordering steps by `started_at`, or a "logged later" marker, would read
  better.
- The Activity page shows every reaction and vote as its own row. It needs a filter by kind,
  grouping of small events, and a "running now" list of steps.

Data and lineage
- Impact treats every step input as lineage, so a step that only read a run (a check) shows up in
  "what does this bug break?". Steps need a "used" relation besides "derived from".
- The manifest (`cairn.yaml`) cannot yet say `compare_to` for runs, `fixes` / `produced_by` links,
  or name a pointer by path in `affects`.
- The checker trusts location roots stored in the project. It should show new or changed roots
  and ask before it checks them, and refuse roots like `/` or `$HOME`.
- Folder and zarr pointers get no size (walking large stores is slow). An opt-in `--sizes` with a
  limit would help.

Importers
- The import page is only in project Settings, not on the Literature and Meetings pages.
- Imports through the API accept plain text and multipart bodies; a custom header (or JSON only)
  for cookie sessions would add one more CSRF guard.

Storage and scale
- Postgres: supported through `CAIRN_DATABASE_URL`, but the Docker image does not include a
  Postgres driver yet, search falls back to `ILIKE` (no full-text index), and per-project write
  locks (advisory locks) are not tested under load.
- Attachments are stored on local disk; S3-compatible storage is planned.
