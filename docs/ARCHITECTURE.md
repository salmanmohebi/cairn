# Cairn architecture

Short guide for people and agents who change the code. The contract is [SPEC.md](SPEC.md).

## Layers

```
web/ (React SPA)  ──fetch /api──▶  FastAPI routers (src/cairn/api/*.py)
                                     │  permission check (permissions.py)
                                     │  change rows (models/*.py, SQLAlchemy 2)
                                     │  record_event (events.py) ──▶ notify.on_event (notify.py)
                                     │  index_entity (search.py)
                                     ▼
                                   SQLite (WAL) or Postgres
agents ──MCP /mcp──▶ mcp_server.py (same services, Bearer token)
CLI ──HTTP + token──▶ /api
```

- `config.py` settings (`CAIRN_*` env). `db.py` engine, sessions, `Base`, helpers.
- `models/` one file per module; `models/__init__.py` imports all (shared registry).
- `schemas/` pydantic v2; `schemas/core.py` has the base classes (`EntityOut`, `Page[T]`, `ActorOut`).
- `auth.py` passwords (argon2), sessions (cookie `cairn_session`), API tokens (`cairn_…`, sha256),
  `current_actor`. `permissions.py` roles. `events.py` hash-chained log. `links.py` links + impact.
  `entities.py` entity registry/resolver (type + key → row, title, URL). `search.py` FTS5 index.
  `attachments.py` small files on disk.
- `app.py` registers all routers, mounts `/mcp`, serves `web/dist` as an SPA.

## The write-path rule

Every API write: **permission check → change → `events.record_event` → `search.index_entity` → commit.**

```python
@router.post("", response_model=DatasetOut, status_code=201)
def create(slug: str, body: DatasetIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)):
    project = require_project_role(db, slug, actor, "editor")          # 1 permission
    ds = Dataset(project_id=project.id, **body.model_dump(), **actor.creator_fields())
    db.add(ds); db.flush()                                              # 2 change
    record_event(db, project.id, actor, "dataset.created", "dataset", ds.id,
                 f'Created dataset "{ds.name}"', {"stage": "data"})      # 3 event
    index_entity(db, project.id, "dataset", ds.id, ds.name, ds.description)  # 4 search
    db.commit()                                                         # 5 commit
    return ds
```

Write requests get a `BEGIN IMMEDIATE` transaction on SQLite (see `db.get_db`), so concurrent writers
wait instead of failing. Code outside requests (MCP tools, jobs) uses `db.session_scope(write=True)`.

Before that, write requests pass the **write gate** (`db.write_gate`): an asyncio lock that lets one
write request at a time use a worker thread. Waiting for the gate costs no thread, so many parallel
writes can never take all worker threads while the request that holds the SQLite lock waits for one.
MCP write tools pass the same gate. Login and register hash the password first, outside any
transaction and on a few threads only (`auth.hash_limiter`), and then do a short gated write.
Failed logins are throttled per email and per client address (`auth.LoginThrottle`, 429).
Never do slow work (password hashing, network calls) while you hold the write gate if you can avoid it.
Two rules keep one slow request from blocking every writer:

- A request body that the endpoint reads itself (not a JSON or form model that FastAPI parses
  first) is read in a dependency declared **before** the one that needs `get_db`, so the body is
  read before the gate is taken (see `api/imports.py`, `import_input`).
- Network calls inside a write request go in `with db.released_write_lock(db):`. It ends the
  transaction, gives the request's gate back, and takes both again afterwards. Check permissions
  again after the block (rows are reloaded).

## Public URL

`CAIRN_BASE_URL` is the public URL of the server. It is used for links in MCP tool results, the
"Connect your agent" info, and https there turns on secure cookies. When it is empty (the
default, also in the Docker image) the URL comes from each request: scheme and `Host` header
(`config.public_base_url()`; behind a proxy, uvicorn `--proxy-headers` gives the scheme). Set it
when the server is reached under a different name than the one in requests.

## Request body limits

`body_limit.BodyLimitMiddleware` is the outermost ASGI layer. It counts the bytes of every request
body while they stream in (also chunked bodies without `Content-Length`) and answers 413 as soon
as a body passes its limit, so nothing big is held in memory. Limits: imports, check reports and
bulk pointers 5 MB (the import text limit) + 64 KB; attachment uploads `CAIRN_MAX_ATTACHMENT_MB`
+ 64 KB; everything else `CAIRN_MAX_BODY_MB` (default 2). The import endpoint also checks the
editor role before it reads the body (`api/imports.import_access`), so anonymous callers and
unknown projects get 401/404 without sending anything.

## Issues that were fixed

"Mark fixed" can say what fixed the issue: `PATCH .../issues/{n}` takes
`fixed_by: [{type: "step"|"run", id, note}]` and adds a `fixes` link from each (MCP
`update_issue(fixed_by=...)` does the same). A fixed issue does not disappear from the work made
with the bug: runs, steps and results made before the fix (`started_at`, else `created_at`,
compared with the time of the "fixed" event) list it in `fixed_issues` (an `IssueHit` with
`fixed_at`), so pages can say "made before the fix, re-run needed". The steps and runs that fix
the issue are left out. `open_issues` keeps only unresolved issues.

## Home feed and steps

The Home feed is for ideas, results and discussions, not a log. In the default stream (no
`types` filter) only important steps get their own card: failed steps, steps written in the web
app, and steps that fix an issue. Routine steps (agents over MCP, the CLI) are grouped: one item
per actor and day with `group: {count, day, first_ts, last_ts, steps, url}` and
`key = "step-group:<user>:<agent>:<day>"`. `group_steps=true|false` overrides this.

## Duplicate issues

A data bug should be reported once. `GET /api/projects/{slug}/issues/similar?title=&affects=`
returns open issues with a close title or on the same data (a dataset or run with its pointers);
the issue form shows them before saving. The MCP tool `report_issue` runs the same check
(`api/data.similar_issues`): when an open issue is very likely the same, it does not create a new
one and returns `created: false` and `duplicate_of` (unless `allow_duplicate=true`).

## Conventions

- Ids: `ids.new_id()` (26 chars, sortable). Per-project numbers (issues, tasks, decisions, ideas,
  threads): `db.next_number(db, Model, project_id)`. Entities with a number are addressed by number
  in URLs (`/issues/12`); `db.get_in_project` / `db.get_or_404` accept id, number or slug.
- Every project-scoped model uses `ProjectScopedMixin` (id, project_id, created_at, updated_at,
  created_by_user_id, created_by_agent_id, `created_by` property) and every response extends
  `EntityOut`.
- Lists: `?q=&limit=&offset=` via `db.page_params`, response `Page[T]` via `db.paginate`.
- Errors: `HTTPException(status, "Simple sentence.")` → `{detail}`. 404 for private projects you
  cannot see. Read-only tokens get 403 on writes.
- Links between entities: `links.add_link(db, project_id, actor, (src_type, src_id), rel, (dst_type, dst_id))`.
- Event kinds: `<entity>.<verb>` (`dataset.created`, `task.moved`). Put `stage` in the payload when
  it applies. Summaries are one short sentence.
- Frontend: pages under `web/src/pages/<module>/`, API calls in `web/src/api/<module>.ts`, shared
  UI from `@/components`. Use the color tokens (`bg-surface`, `text-muted`, `border-line`,
  `bg-accent`…) so light and dark both work. Entity pages use `EntityPageShell`.
- UI text: simple, clear English.

## How modules plug in

Foundation created every shared registry with all modules already in it, so module agents only
fill their own files:

| Registry | File |
|---|---|
| routers + prefixes | `src/cairn/app.py` (`ROUTERS`) |
| models | `src/cairn/models/__init__.py` |
| entity types → title + URL | `src/cairn/entities.py` (`register_entity` to override) |
| routes | `web/src/routes.tsx` |
| sidebar | `web/src/layout/nav.ts` |

Hooks between modules:

- `notify.on_event(db, event)` is called by `record_event` (inside a savepoint) — module J.
- `CommentsPanel` (C), `Reactions`, `FollowButton`, `MentionTextarea`, `AttachmentUploader`,
  `NotificationsBell`, `pages/talk/DiscussionsAbout` (J) and `CommandPalette` (G) have fixed props
  and are used by `EntityPageShell` and the top bar.
- `mcp_server.build_mcp()` returns the FastMCP app (module F). Tools reuse module services where
  that keeps behaviour the same (threads and posts from `api/threads.py`, idea votes from
  `api/ideas.py`, board notes from `api/boards.py`, wikilinks from `wikilinks.py`).
- Module services that other modules call (they do not check permissions and do not commit):
  `api/data.py` (create_location, create_dataset, add_pointer, report_issue, ...),
  `api/tasks.py` and `api/decisions.py` (create_task, create_decision, ...), `api/papers.py`
  (create_paper, create_suggestion), `api/ideas.py`, `api/boards.py`, `api/threads.py`,
  `api/docs.py`, `api/comments.py`, `api/meetings.py`.
- The literature radar scheduler (`radar.scheduler`) runs in the app lifespan when
  `CAIRN_RADAR_ENABLED=true` and `CAIRN_BACKGROUND_JOBS=true`.

## Database schema

The schema is prepared when the app starts (`create_app`), and the same way by `cairn.demo`:

| `CAIRN_DB_INIT` | What happens on startup | Used by |
|---|---|---|
| `create_all` (default) | SQLAlchemy `create_all` + the search index. New tables are added; changed columns are not. A v1 database (no v2 columns) gets the migrations first. | dev, tests |
| `migrate` | `alembic upgrade head` (a database made by `create_all` is stamped first: `0001` if it has the v1 schema, else head), then `create_all` as a safety net | Docker image |
| `none` | nothing | special setups |

Migrations: `0001_initial_schema.py` (v1), `0002_v2_foundation.py` (all v2 tables and columns),
then one empty slot per v2 module, in a fixed chain: `0003_v2_s_vault`, `0004_v2_k_github`,
`0005_v2_l_sharing`, `0006_v2_m_story`, `0007_v2_n_document_view`, `0008_v2_o_extras`, and
`0009_v2_integration` (links.src_id / dst_id hold 200 characters, for keys like
`github_issue:owner/name#12`), `0010_v2_canvas_node_ids` (`notes.node_id`: the Obsidian Canvas
node id of a note made by hand; `app.LATE_COLUMNS` lets a create_all database get it too),
`0011_hardening` (the final round: account, token, agent, trail, result-check, citekey and
`client_key` columns, link indexes, and the `calendar_feeds` and `presentations` tables; the
docstring lists them all). A module that changes its own tables writes those ops by hand in
its own slot. `tests/test_migrations.py` also upgrades a database made by the v1 migration (with
content) to head and starts the app on it. Otherwise, when models change, add
a migration: `uv run alembic revision --autogenerate -m "what changed"`. `tests/test_migrations.py`
fails when the models and the migrations differ.

## v2 foundation (SPEC-V2)

Foundation registered every v2 module in the shared registries. Modules fill only their own files
(the ownership list is in the v2 task; the main points are here).

| What | Where |
|---|---|
| models | `models/vault.py` (S), `models/github.py` (K), `models/sharing.py` (L), `models/story.py` (M), `models/submissions.py` (O); new columns on `Project` (`vault_remote`, `settings`), `Membership` (`scopes`, `handle`, `prefs`), `Comment` (`guest_name`, `share_id`, `suggestion`, `suggestion_status`) |
| routers | `api/files.py`, `api/vault.py` (S); `api/github.py` (K); `api/invites.py`, `api/shares.py`, `api/share_public.py` (L); `api/story.py` (M); `api/presence.py` (N); `api/submissions.py`, `api/digest.py`, `api/templates.py`, `api/wandb.py` (O) — prefixes in `app.py` `ROUTERS` |
| vault | `vault/registry.py` (serializer registry), `vault/engine.py` (`install_hooks`, `flush_commits`, `ingest_path`, `project_dir`, `lifespan`), `vault/serializers_{v1,k,l,m,o}.py` |
| MCP | `mcp_tools/{vault,github,sharing,story,docs_v2,extras}.py`; `mcp_tools.register_all(mcp)` is called by `build_mcp()` |
| CLI | `cli_vault.py` (`cairn vault ...`), `cli_extras.py` (`cairn extras ...`, `cairn import wandb`) |
| secrets | `secrets.py`: `encrypt`, `decrypt`, `last4` (Fernet, key from `CAIRN_SECRET_KEY` via HKDF) |
| background | app lifespan runs `vault.engine.lifespan`, `github.scheduler`, `api.digest.scheduler` |

### Roles and sections

Role ladder: `guest < viewer < commenter < editor < owner` (`enums.ROLE_RANK`; a guest ranks like a
viewer, and module L limits guests to `Membership.scopes`). Every permission check names its
section: `require_project_role(db, slug, actor, role, section="ideas")` or
`Depends(project_dep("editor", "ideas"))`. Sections are `enums.SECTIONS` plus
`permissions.PROJECT_WIDE` ("project": settings, members, links, search, graph, events);
`permissions.section_for_entity(type)` maps an entity type to its section.
`permissions.can(actor, project, action, ref_or_section)` (actions `read`, `comment`, `write`,
`manage`) is the one helper module L extends for guests and share links.

Comment-like writes: idea votes and brainstorm notes need `commenter` (commenters may change only
their own notes). Comments, reactions and discussion posts use `require_comment_access`, which
needs `permissions.COMMENT_ROLE` (still `viewer`, because v1 lets every member comment).

### Frontend slots

`EntityPageShell` renders `ShareButton` (L), `GitHubIssueButton` (K) in the header and
`OpenFileLink` (S), `ChapterChip` (M), `GitHubChips` (K) in the side column (Full mode; in
Cairn Lite most of these are items of the one "…" menu), all with
`{projectSlug, targetType, targetId}` (`components/slots/types.ts`). `RunPage` renders
`WandbRunPanel {projectSlug, runId}` (O), `DocsPage` renders `TemplatePicker {projectSlug, onPick}`
(O), account settings render `GitHubTokenCard` (K) and `WandbKeyCard` (O), project settings render
`VaultCard {projectSlug}` (S) and a link to Members and sharing (L). `components/DocumentView.tsx`
(N) has a fixed props contract (see the file). Share links (`/s/:token`) use `layout/SharedLayout`
outside the app shell.

## Project folders: files are the truth (S)

Every project is a folder of Markdown files in `CAIRN_VAULT_DIR/<slug>/`, a git repository. The
database is an index: `cairn vault rebuild` makes it again from the folder. The file format for
people is in [VAULT.md](VAULT.md).

- **Write path (DB → files).** `vault/engine.py` installs session hooks. `after_flush` notes every
  changed project-content row and the file it lives in (child rows go to their owner's file:
  pointer → dataset, post → discussion, vote → idea, comment → `comments/<path>.comments.md`, link →
  source file). `before_commit` writes those files atomically and only when the bytes change,
  records `vault_files` (path, sha256, entity), and appends to `.cairn/events.jsonl`. A failed
  write rolls the transaction back. Routers do nothing extra: the normal write path (permission
  → change → event → search → commit) also writes the files.
- **Serializers.** `vault/registry.py` is the contract (`path_for`, `to_file`, `from_file` and the
  options `numbered`, `children`/`apply`, `keys`, `child_refs`, `search`). v1 types are in
  `serializers_v1.py`, the modules' types in `serializers_{k,l,m,o}.py`. People are written by
  handle and links as Obsidian wikilinks (`vault/context.py`: `person`, `parse_person`,
  `ref_link`, `parse_ref`). Links of child rows without an entry of their own (review points)
  live in `.cairn/links.yaml`.
- **Git.** `vault/gitops.py` (subprocess, one lock per folder) commits a burst of writes once, in
  a background thread. One pending commit per folder **and author**: writes of different people
  never share a commit. When another person writes in the same folder, the open burst is sealed
  (it takes no more writes), so a commit holds one person's consecutive writes. `engine._commit_plan`
  passes the bytes each write left in its files (`snap`) and the size of `.cairn/events.jsonl`
  after it (`events_end`); `gitops.commit` stages exactly those bytes (`git hash-object` +
  `update-index`) and the event log up to that size, so a later change by someone else never
  lands in the first author's commit. The message ends with `Cairn-Events: a..b`. Without
  events the message names the file (`gitops.update_message`), never "Update 1 file(s)". A steady stream of writes is still committed every `gitops.MAX_DELAY`
  (60 s). Author `<name> <handle@users.cairn.local>`, committer "Cairn". Only the paths that
  Cairn wrote or read (and `.cairn/`) are staged, never `git add -A`; a file that looks like it
  holds a secret (a token, a private key) is not committed. git runs without the server user's
  global git config. `vault.flush_commits()` waits for the commits. "Push now" sends the owner's
  GitHub token through an http header, only to an https GitHub host (`gitops.token_host_ok`),
  never stored in git config. Remotes must be https unless `CAIRN_VAULT_LOCAL_REMOTES` is on.
  Auto-push after each commit is off (`CAIRN_VAULT_AUTO_PUSH`).
- **Lost-update guard.** `engine.write_md` checks the file on disk first. When it changed after
  Cairn last wrote or read it (its sha256 differs from `vault_files`), Cairn merges per key with
  the last committed version as the base (`engine.three_way`): a key or the body that only the
  person changed keeps the person's value, and the file is read back after the commit
  (`edited_in_file`). When both changed the same key, the app's value wins and the person's
  version is saved in `.cairn/conflicts/` with a problem on Vault health.
- **Reconcile.** At startup and every 5 minutes while the watcher runs,
  `reader.reconcile_project` compares each folder with `vault_files`: changed and new files are
  read, items whose file is gone are deleted (unless many files are gone at once: then a problem
  is shown and nothing is deleted). Events in `.cairn/events.jsonl` that are newer than the
  database (a restored backup) are added back first, so numbers and the hash chain go on.
- **Quiet window.** A file the watcher saw a person save is not written by Cairn for 30 s
  (`engine.HAND_QUIET_SECONDS`): the write waits (`engine.defer_write`, which keeps the author
  and the event summaries for the later commit) and the watcher writes it later
  (`engine.flush_deferred`, every second). A second hand save in that time is merged per key
  with the first save as the base. A hand-made item file that only lacks `id:`/`number:` gets
  just these two lines (`engine.defer_stamp` → `engine.stamp_text`); the rest of the file stays
  byte for byte.
- **Bad values.** A value `from_file` cannot use (unknown status, bad date, ...) is not set:
  the row keeps its last good value. `reader._remember_bad_values` notes the key, and
  `engine.keep_bad_values` keeps the person's text when Cairn writes the file again, until the
  app changes that key (in `cairn vault export`: while the file has a problem). After Cairn
  writes a file with a problem, `reader.recheck_path` checks it again and clears the note.
- **Deletes.** The watcher applies a removed file after 2 s (`watcher.DELETE_DELAY`) and holds
  deletes when more than 20 files (or 10%) go in 2 minutes, like reconcile. A delete event keeps
  the links other items had to the item (`payload.inbound_links`); they come back with the file.
- **Rebuild.** Files are applied by age (git first-add time, else mtime): explicit ids and
  numbers first, so the older file keeps a duplicated one; files without a number come last.
  An existing project never takes members, visibility or settings from `project.md`; a project
  that is not in the database does, and unknown people and agents get placeholder accounts
  (`reader.restore_people`). The event log is only appended to (`engine._rewrite_events` keeps
  every old line as it is).
- **Search of child rows.** `reader.index_children` indexes posts (and the thread with its first
  post), board notes, review points, pointers, attachments, comments and the project the same
  way the API does: for the whole project in a rebuild, and for one item after a hand edit of
  its file or its comments file. A rebuild also turns `[[wikilinks]]` typed in bodies into
  `mentions` links (`reader.add_text_mentions`). When a file is renamed by hand,
  `reader._rewrite_inbound` writes the files that link to it again, so their wikilinks use the
  new file name.
- **Folder checks.** `engine.check_vault_dir` refuses a vault dir in iCloud Drive, Dropbox,
  OneDrive or Google Drive (`CAIRN_VAULT_ALLOW_SYNCED_DIR`). A new folder gets `.gitattributes`
  and, without `.obsidian/`, `app.json` and `types.json`.
- **Read path (files → DB).** `vault/watcher.py` (watchfiles, `CAIRN_VAULT_WATCH`) sees edits from
  Obsidian or any editor and calls `vault/reader.ingest_path`. It skips Cairn's own writes by
  sha256, updates the rows, records `<type>.edited_in_file` (actor "files", or the person who
  saved in the Files page), and syncs wikilink mentions. A bad file goes to Vault health
  (`vault_problems`) and never blocks other files. Untyped `[[file-name]]` wikilinks resolve
  through the folder too (`wikilinks.file_fallback`).
- **Only in the database** (instance state, back it up): users, sessions, tokens, agents,
  notifications, follows, the search index, encrypted secrets, share and invite secrets, share
  view counts, the GitHub cache (`gh_items`, `gh_commits`) and presence. Permissions never come
  from an edited file: members, roles, visibility and sharing settings in `project.md` are a
  mirror that only a rebuild reads back.
- On startup, every project without a folder is exported.

## GitHub (K)

All GitHub calls go through `cairn/github.py` (tests set `github.TRANSPORT` to an
`httpx.MockTransport`; the demo seed does the same with a fictional repo). Sync has three parts so
no DB lock is held during network calls: `snapshot` (DB) → `fetch_repo` (network) →
`apply_sync` (DB). Tokens are in `user_secrets` (kind `github`, encrypted). `tracks` links point
to `github_issue:<owner>/<name>#<n>` (the key, not the cache row id). Issues, commits and the
README of a repo that is private on GitHub are shown to project members only, also in a public
Cairn project and in the entity resolver.

## Guests and share links (L)

- A guest sees only `Membership.scopes`: sections (`ideas`, `results`, ...), single refs
  (`doc:<id>`, `file:<path>`) and the flag `comment`. `permissions.visibility_for(...)` gives a
  `Visibility` that filters mixed views (search, graph, events, feed, overview, timeline,
  resolver, notifications). `RequestContextMiddleware` (installed by `create_app`) lets a guest
  open a single item by URL; comments and reactions check the target from the body
  (`require_comment_access(..., ref=...)`).
- The limited `Visibility` of a request (a guest in a private project, a share link) is kept on
  the DB session (`permissions.remember_visibility`, `db.info["cairn_visibility"]`), and
  `entities.resolve_many` leaves out items it does not allow. So related items in detail and
  list answers (evidence, inputs, open issues, links, steps of a run) never name hidden items.
  `entities.visible(...)` is the same check for rows that are not resolved. MCP `search` and
  `get_notifications` without a project filter guest projects the same way.
- `status.md` and decks in `presentations/` are generated from items of many sections
  (`permissions.generated_file`): the `files` section does not show them; only a file ref to
  that exact file does. Guests get the commit message "Update" in file history and no last
  commit message or changed paths in the vault status (a commit may name hidden items). In a
  public project guest scopes limit nothing: members answers say `scopes_apply: false`, the
  sharing settings and the invite page say `project_public`, and a guest invite answers with a
  `warning`; the Members and sharing page and the invite page show these notes.
- `GET /api/projects/{slug}` has `can_contribute` (commenter or higher, write session, not
  archived): the web uses it for idea votes and brainstorm notes (`useCanContribute`).
  `can_comment` alone is not enough, because `COMMENT_ROLE` is still "viewer".
- Share links (`/s/<token>`, API `/api/share/<token>/...`) are a guest scope built from
  `Share.target`. Markdown in a share is rewritten on the server: links to items that are not
  shared become "private item". Tokens are stored only as sha256 hashes, passwords as argon2.
- The sidebar shows guests only their sections (`layout/nav.ts` `visibleNav`), and a guest lands
  on the first shared section.

## Story (M), document view (N), extras (O)

- Story: chapters are entities (`story/NN-slug.md`); items join with `part_of` links. The
  services in `api/story.py` (`build_story`, `stage_view`, `group_view`) take a `visible`
  filter and do not commit, so MCP and share views reuse them.
- Document view: `components/DocumentView.tsx` (props contract in the file) picks its layout
  from the container width. Comment helpers in `api/comments.py`: `add_comment(...,
  suggestion=, guest_name=, share_id=)`, `add_guest_comment`, `thread_payload`, `locate_quote`,
  `anchor_for_quote`. Accepting a suggestion goes through each entity's normal write path.
  Presence (`api/presence.py`) lives in memory only and never takes the write gate. A comment's
  URL is `<target>?tab=comments&comment=<root id>`.
- Weekly digest: built only from events (`api/digest.py`). The e-mail goes out only when
  `CAIRN_SMTP_HOST` is set and `CAIRN_BACKGROUND_JOBS` is true, on Mondays from 07:00 UTC, once
  per member and ISO week, to members who opted in on the "This week" page.

## Status page and presentations (P)

`api/status.py`: `GET /api/projects/{slug}/status` builds the current situation from the rows
(active datasets, the best run per run group by one metric with the baseline, checked results
with their first figure, accepted decisions not superseded, open discussions and issues, open
tasks, papers out), filtered with `visibility_for` for guests. Curation is the free file
`status.md`: front matter lists `data`, `models`, `results`, `decisions` (wikilinks), `metric`
and `metric_goal`, and text under `## Data now`, `## Models`, ... `POST /status/pins` edits it.
Decks are Marp Markdown files in `presentations/` (`POST /presentations`, `POST
/presentations/slides`); machine markers are `[//]: # (cairn:ref type:id)` lines. Generated
tables and lists are data blocks (`[//]: # (cairn:data <key> sha:<12 hex>)` ... `[//]: #
(cairn:end)`; keys `data`, `models`, `decisions`, `questions`, `next`, `item:<type>:<id>`).
`POST /presentations/refresh {deck, dry_run, take}` (MCP `refresh_presentation`) rebuilds each
block from the data, replaces it only when its sha shows nobody edited it (or the key is in
`take`), and returns the block statuses and a unified diff; a real refresh is one file write
(one event, one commit). All writes go
through `files.put_raw` (editor, event, git). MCP: `get_status`, `make_presentation`,
`add_slide` (`mcp_tools/status.py`).

Since the final round the logic lives in service modules: `cairn/status.py` (sections, pins,
hide lists, `auto: fill`, models per group with best vs baseline, summary age, dated copies) and
`cairn/presentations.py` (deck front matter, markers, the "From Status" template, refresh states
same/update/edited/take/keep/pinned/gone, add slide, lint, talk history, `sync_index`). The API
modules `api/status.py` and `api/presentations.py` are thin routes; MCP tools find the services
by name. Web: `pages/status/StatusPage.tsx` (one source of truth: `GET /status`) and
`pages/presentations/*`: decks are rendered with Marp core (loaded lazily, `html: false`, KaTeX,
remote images and `url()` filtered) inside a Shadow DOM per slide (`MarpSlide.tsx`); Present mode
is its own full-screen route `/p/:slug/presentations/:name/present` (audience view, `?view=
presenter` synced by BroadcastChannel, `?print=slides|handout`). `.pptx` export uses pptxgenjs.
`EntityPageShell` has one "…" menu in the header: "Add to presentation" (`useAddToDeckAction`
in `components/slots/AddToDeckButton.tsx`) and "Create a GitHub issue" (`useGitHubIssueAction`),
then the page's own items from the `moreItems` prop. Pages give one primary action plus Edit in
`actions` and draw no "…" menu of their own. Vite replaces Marp's MathJax import with an empty module (`src/stubs/`).

## Final round: hardening and new parts (2026-11)

Platform and ops
- `app.py`: production start checks (`ConfigError`: secret key, https base URL, `db_init`,
  CORS), the `SecurityHeaders` middleware (strict CSP, nosniff, frame DENY, HSTS with secure
  cookies; `no-referrer` + `no-store` on share, invite and calendar routes), token masking in the
  access log, `/api/health` (GET/HEAD, DB + writable folders). `GET /api/instance` tells the web
  app the sign-up mode.
- `ratelimit.py`: in-memory token buckets per route rule (429 with Retry-After) and a
  `rate_limit(kind)` dependency; `auth.LoginLimiter` for logins. One worker only (D3).
- `attachments.check_quota`: per project and per user storage limits (413);
  `GET /api/projects/{slug}/storage`.
- `secrets.py`: MultiFernet with `CAIRN_SECRET_KEY_PREVIOUS`; `manage rotate-secrets`.
- `backup.py`: `VACUUM INTO` + integrity check, tar of attachments and project folders (with
  `.git`), manifest with sha256, keep N, `restore` that never overwrites without `--force`.
  `deploy/` has the Caddy overlay, the Caddyfile (log filter that masks tokens) and
  `smoke-test.sh` (`make docker-smoke`).

Accounts and people
- Sign-up is `open` or `closed` (`CAIRN_SIGNUP_MODE`); in closed mode only invites, or
  `CAIRN_ADMIN_EMAIL` while there are no users. "Add member" always makes a one-use invite, with
  the same answer for known and unknown e-mails.
- `api/account.py`: sessions (list, end one, end all), data export, account deletion ("Former
  member"; events are kept), password reset by e-mail (signed 30-minute token, only with SMTP),
  `/api/legal/{privacy|terms}`. `api/calendar.py`: private `.ics` feeds (secret stored as
  sha256, revocable).
- `api/home.py`: `GET /home-summary` (Needs you, Since your last visit, first-run checklist).

Agents (see docs/AGENTS.md)
- Tokens have scopes `read`, `log`, `write`, an optional project list and an expiry.
  `permissions.LOG_ROUTES` (REST) and `mcp_server.LOG_TOOLS` (MCP) list what a `log` token may
  do. Agents can be paused. `/mcp` accepts only agent tokens.
- `agent_safety.py`: secret masking in every write tool, prompt-injection warnings on read text,
  per-token rate limits. `client_key` makes retries safe. `briefing` starts a session.
- `notify.py`: agent events give a person at most 5 follow/reply notifications per hour;
  mentions, assignments and check requests always come through.

Data and results
- `redact.py`: people outside the team (share links, anonymous readers, guests, non-members) never
  see location roots, access notes, absolute pointer paths, step `cwd`/`env`, or run host and
  Slurm job id. Location roots are not in events or the search index.
- `links.issue_impact(refs=...)`: one recursive CTE that walks up from the asked items only
  (A8). `tests/query_counter.py` and `tests/test_perf_budgets.py` keep query budgets.
- Results: only a person other than the author can mark a result checked, with a note
  (`checked_by`, `checked_at`, `check_note`); `POST /findings/{id}/request-check`;
  `needs_recheck` when an issue on the evidence was opened or fixed after the check.
- Steps have `outcome` and `done_on`; runs have `code`, `environment`, `seed` and `compute`
  (`cairn run --run <id>` fills them). `GET /trail-health` lists what is missing.
- Papers have a `citekey`; `GET /papers/export.bib`.

Project folders
- The frozen file format of SPEC-V2 S.5 (docs/VAULT.md): `by`/`via`, dates, the project time zone,
  `[[basename|#N]]` links, event shards `.cairn/events/YYYY-MM.jsonl` (+ `.cairn/cache/
  events.json`, gitignored), step files without id, attachments `<date>-<name>`.
  `cairn vault migrate-format` moves older folders. `POST /vault/pull` merges with `git
  merge-tree` (no conflict markers). `<vault>/.cairn-owner.lock` lets only one Cairn process use
  a vault folder. `vault/secretscan.py` blocks pushes while a file holds a secret.

Web
- Design tokens and rules: docs/DESIGN.md (`web/scripts/check-design.mjs` in `make check`).
  Route bundles are checked by `web/scripts/check-bundle.mjs` (doc read view under 450 KB on
  top of the shell).
- Shared parts: `FilterBar`, `PropertiesPanel`, `useFocusTrap`, `motion.ts`
  (reduced motion), `typeLabel()` (one name per type), `NewItemsBanner` ("N new — show").
- Browser tests (Playwright, opt-in with `CAIRN_UI_TESTS=1` and a built frontend):
  `tests/test_ui_shell.py`, `tests/test_ui_components.py`, `tests/test_ui_pages.py`.

## Cairn Lite: two views of the same app (2026-11)

Cairn has two UI modes. **Cairn Lite** (on by default) shows 8 sidebar rows and calm item pages
with notes in the margin; **Full Cairn** shows every part. The rules for building Lite pages are
in docs/DESIGN.md ("Cairn Lite").

The mode
- `web/src/layout/lite.ts`: `useLite()` returns `[lite, setLite]`. It is `useCollapsed(LITE_KEY,
  true)` (`components/collapse.ts`): stored in `localStorage` under `cairn-lite`, default `true`,
  and every component that calls it stays in sync. Do not change this API.
- The mode is a browser choice only. It is not sent to the server, not stored on the account and
  not in the project files. Two people on one project can use different modes.

What is the same in both modes
- The REST API, the MCP tools, the CLI, the Markdown files, the database and the events. No
  route, tool or file format knows about Lite.
- Notes are comments: a Lite "note" is a normal comment (`api/comments.py`, the `comments/`
  sidecar files, MCP `add_comment` / `add_anchored_comment` / `list_comments`). A note on the whole
  page is a comment with no anchor; a note on a passage has an anchor (quote + field). So every
  comment made before Lite, by a person or an agent, shows as a note, and the other way round.
- Every route. Pages that Lite does not list in the sidebar still open by URL. Lite adds one
  route, `/p/:slug/experiments` (results and runs on one page, `pages/experiments/`).

What changes (all in `web/src`)
- Shell: `layout/Sidebar.tsx` (Lite: `LITE_NAV` / `visibleLiteNav` from `layout/nav.ts`, flat
  rows; Full: `PROJECT_NAV` groups with tabs), `layout/TopBar.tsx` (Lite: the "+ New" menu,
  help and theme move to `layout/UserMenu.tsx`), `layout/ProjectLayout.tsx` (no tab strip in
  Lite; the first visible row is the landing page for guests), `layout/LiteSwitch.tsx` (one
  switch, used in the sidebar footer, the user menu and `pages/settings/UserSettingsPage.tsx`),
  `components/CommandPalette.tsx` (Lite pages and Lite create actions only).
- Create: `layout/newItem.ts` (`NEW_ITEMS`, `openNewItem(kind)`) and `layout/NewItemHost.tsx`.
- List pages: a page component picks its variant at the top, for example
  `lite ? <LiteDecisionsPage /> : <FullDecisionsPage />`. Lite variants use `layout/LiteParts.tsx`.
  `pages/data/DataTabs.tsx` hides itself in Lite.
- Item pages: `components/EntityPageShell.tsx` renders `LiteShell` or `FullShell` from the same
  props. Lite-only props: `liteActions` (the one main action), `liteMoreItems` (extra "…" items),
  and `inline` on `properties.rows` (`components/PropertiesPanel.tsx`; the rest go into
  "Details"). Full ignores them, so a page can add Lite props without changing Full.
- Status words: `liteStatusLabel()` in `components/StatusBadge.tsx`.
- Document view: `components/DocumentView.tsx` takes `lite`, `pageNotes`, `outline`,
  `editing`/`onEditingChange` and `sections` (several fields in one view, one margin). See the
  props contract at the top of the file.
  `components/docview/marginRegistry.ts` tracks which targets and fields have a view on screen
  and whether one lists the page notes; `docview/EntityNotes.tsx` is the fallback list the shell
  shows when no view does, so no comment is lost. `docview/NoteComposer.tsx` is "Add a note".

Rule for new work: a Lite change goes behind `lite` (or into a Lite-only prop), and Full mode must
look and work as before. Tests: `tests/test_margin_notes.py` (notes are comments: anchors, page
notes, sidecar files) and `tests/test_web_pages_static.py`.
