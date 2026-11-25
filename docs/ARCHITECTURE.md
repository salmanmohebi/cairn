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
  `current_actor`. `permissions.py` roles. `events.py` hash-chained log. `links.py` links, `walk` / `trace` (up and down),
  impact and stance. `connections.py` the Connections answer, `suspect.py` "Needs a new check"
  spread, `loose_ends.py` Home loose ends.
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

## Feed API and steps

The web Home no longer shows a feed (it shows "Where we stand" and "What changed"); the feed API
stays for clients that use it. The feed is for ideas, results and discussions, not a log. In the default stream (no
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
- `FollowButton` (the "Follow" item of the "…" menu), `MentionTextarea`, `AttachmentUploader`,
  `NotificationsBell` and `CommandPalette` (G) have fixed props and are used by `EntityPageShell`
  and the top bar.
- `mcp_server.build_mcp()` returns the FastMCP app (module F). Tools reuse module services where
  that keeps behaviour the same (threads and posts from `api/threads.py`, idea votes from
  `api/ideas.py`, wikilinks from `wikilinks.py`).
- Module services that other modules call (they do not check permissions and do not commit):
  `api/data.py` (create_location, create_dataset, add_pointer, report_issue, ...),
  `api/tasks.py` and `api/decisions.py` (create_task, create_decision, ...), `api/papers.py`
  (create_paper, create_suggestion), `api/ideas.py`, `api/threads.py`,
  `api/docs.py`, `api/comments.py`, `api/meetings.py`.
- The literature radar and the weekly digest e-mail were removed (2026-11, "simplify"); their
  background jobs no longer run. Agents suggest papers with MCP `add_paper(suggest=true)`.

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
docstring lists them all), `0012_client_keys` (a nullable `client_key` column and a unique index
on datasets, meetings, pointers and threads; nothing is dropped), then the pro and connections
rounds (`pro_lane1_experiments` ... `conn_A_stance`) and the night build: `night_b3_run_source`
(`runs.source`), `night_b8_run_files` (`attachments.produced_by_run_id`), `night_b9_reruns`
(`runs.rerun_of_id`, `runs.rerun_kind`); all add-only, one linear chain, each listed in
`app.LATE_COLUMNS`. A module that changes its own tables writes those ops by hand in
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
| routers | `api/files.py`, `api/vault.py` (S); `api/github.py` (K); `api/invites.py`, `api/shares.py`, `api/share_public.py` (L); `api/submissions.py`, `api/templates.py`, `api/wandb.py` (O) — prefixes in `app.py` `ROUTERS`. Removed in 2026-11: `api/story.py` (M), `api/presence.py` (N), `api/digest.py` (O) |
| vault | `vault/registry.py` (serializer registry), `vault/engine.py` (`install_hooks`, `flush_commits`, `ingest_path`, `project_dir`, `lifespan`), `vault/serializers_{v1,k,l,m,o}.py` |
| MCP | `mcp_tools/{vault,github,sharing,docs_v2,extras,connections,loose_ends}.py` and `mcp_tools/pro_*.py`; `mcp_tools.register_all(mcp)` is called by `build_mcp()` |
| CLI | `cli.py` (core commands; `_register_optional` loads `cli_daily`, `cli_runs`, `cli_agent`, `cli_paper` when present), `outbox.py` (offline outbox, `cairn sync`), `cli_daily.py` (`note`, `search`, `task`, `result add`, `decide`, `step start/finish`, `open`), `cli_runs.py` (`cairn runs`), `cli_agent.py` (`brief`, `wrap-up`, `agent setup/check/remove/headers`, `hook ...`), `cli_paper.py` (`cairn numbers`), `cli_vault.py` (`cairn vault ...`), `cli_extras.py` (`cairn import wandb`) |
| secrets | `secrets.py`: `encrypt`, `decrypt`, `last4` (Fernet, key from `CAIRN_SECRET_KEY` via HKDF) |
| background | app lifespan runs `vault.engine.lifespan` and `github.scheduler` |

### Roles and sections

Role ladder: `guest < viewer < commenter < editor < owner` (`enums.ROLE_RANK`; a guest ranks like a
viewer, and module L limits guests to `Membership.scopes`). Every permission check names its
section: `require_project_role(db, slug, actor, role, section="ideas")` or
`Depends(project_dep("editor", "ideas"))`. Sections are `enums.SECTIONS` plus
`permissions.PROJECT_WIDE` ("project": settings, members, links, search, graph, events);
`permissions.section_for_entity(type)` maps an entity type to its section.
`permissions.can(actor, project, action, ref_or_section)` (actions `read`, `comment`, `write`,
`manage`) is the one helper module L extends for guests and share links.

Comment-like writes: idea votes need `commenter`. Comments and discussion posts use `require_comment_access`, which
needs `permissions.COMMENT_ROLE` (still `viewer`, because v1 lets every member comment).

### Frontend slots

`EntityPageShell` puts "Share with a link…" (L) and "Create a GitHub issue" (K) in its one "…"
menu, and "Open file" (S) and `GitHubChips` (K) in the closed "Details" section, all with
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
  holds a secret (a token, a private key) is not committed. A folder is never staged by name
  (the watcher reports folders too; `git add -A <folder>` would take other people's files and
  unscanned files). The list of files left out for a secret lives in memory, so "Push now" and
  the vault status scan the new or changed files and the last commit again
  (`gitops.rescan_secrets`); a push also scans every blob of the commits the remote lacks
  (`rev-list --objects HEAD --not refs/cairn/remote/<hash>`); a refused push answers 409. Doc version logs
  (`.cairn/versions/`) never hold token-like text (`secretscan.scrub`). At startup Cairn commits
  what git does not hold yet (files written just before a kill, a crash or a backup;
  `engine.commit_leftovers`). git runs without the server user's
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
  view counts and the GitHub cache (`gh_items`, `gh_commits`). Permissions never come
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
  `Visibility` that filters mixed views (search, events, feed, Home, the Log, the resolver,
  notifications). `RequestContextMiddleware` (installed by `create_app`) lets a guest
  open a single item by URL; comments check the target from the body
  (`require_comment_access(..., ref=...)`).
- The limited `Visibility` of a request (a guest in a private project, a share link) is kept on
  the DB session (`permissions.remember_visibility`, `db.info["cairn_visibility"]`), and
  `entities.resolve_many` leaves out items it does not allow. So related items in detail and
  list answers (evidence, inputs, open issues, links, steps of a run) never name hidden items.
  Guests never see agent work sessions (REST `agent-sessions`, MCP `list_sessions` and
  `get_session` answer 404 / refuse).
  One planned exception: the "Evidence" summary of a result opened through a share link names
  each evidence run and dataset as plain text (name, status, main metrics, commit; no link),
  because an outside reviewer needs it to judge the claim (`share_public._evidence_md`). The
  run itself stays closed (404) unless it is part of the link.
  `entities.visible(...)` is the same check for rows that are not resolved. MCP `search` and
  `get_notifications` without a project filter guest projects the same way.
- `status.md` and decks in `presentations/` (old files) were generated from items of many sections
  (`permissions.generated_file`): the `files` section does not show them; only a file ref to
  that exact file does. Guests get the commit message "Update" in file history and no last
  commit message or changed paths in the vault status (a commit may name hidden items). In a
  public project guest scopes limit nothing: members answers say `scopes_apply: false`, the
  sharing settings and the invite page say `project_public`, and a guest invite answers with a
  `warning`; the Members and sharing page and the invite page show these notes.
- `GET /api/projects/{slug}` has `can_contribute` (commenter or higher, write session, not
  archived): the web uses it for idea votes (`useCanContribute`).
  `can_comment` alone is not enough, because `COMMENT_ROLE` is still "viewer".
- Share links (`/s/<token>`, API `/api/share/<token>/...`) are a guest scope built from
  `Share.target`. Markdown in a share is rewritten on the server: links to items that are not
  shared become "private item". Tokens are stored only as sha256 hashes, passwords as argon2.
- The sidebar shows guests only their sections (`layout/nav.ts` `visibleNav`), and a guest lands
  on the first shared section.

## Document view (N)

- Document view: `components/DocumentView.tsx` (props contract in the file) picks its layout
  from the container width. Comment helpers in `api/comments.py`: `add_comment(...,
  suggestion=, guest_name=, share_id=)`, `add_guest_comment`, `thread_payload`, `locate_quote`,
  `anchor_for_quote`. Accepting a suggestion goes through each entity's normal write path. A
  comment's URL is `<target>?tab=comments&comment=<root id>`.

## Home "Where we stand" (the old Status page)

`GET /api/projects/{slug}/status` (`cairn/status.py`) builds the current situation from the rows
(active datasets, the best run per run group by one metric with the baseline, checked results
with their first figure, accepted decisions not superseded, open questions = discussion threads,
open tasks), filtered with `visibility_for` for guests. Home shows it as "Where we stand";
"Edit summary" writes `PUT /status/text`. The free file `status.md` is still read (front matter
`data`, `models`, `results`, `decisions`, `metric`, `metric_goal`), but the pins, hide lists and
snapshots have no UI any more: people edit the file by hand.

## Removed parts (2026-11, "simplify"): data is kept

Story (chapters, path, map, numbers), the Status page, presentations (decks, Present mode,
.pptx), brainstorm boards, the weekly digest, the literature radar, the live log and the stages
view, reactions, presence, annotations and calendar feeds were removed from the web app, the API
routes and the MCP tools. The Explore page became the "Public projects" section of the Projects
page (`/explore` redirects to `/`). Nothing is deleted from the data:

- The DB tables (`chapters`, `boards`, `notes` (board notes), `presentations`,
  `radar_queries`, `reactions`, `follows`, `annotations`, `calendar_feeds`) and the digest
  opt-in in `Membership.prefs` stay; no migration drops them.
- Their files (`story/*.md`, `boards/*.md`, `presentations/*.md`, annotation files) stay in the
  project folder and show under Docs › All files. The vault serializers stay, so a rebuild reads
  them without errors.
- Old URLs redirect in `web/src/routes.tsx`: `/story`, `/graph`, `/overview`, `/status`,
  `/digest` -> Home; `/boards*` -> Ideas; `/discussions` -> Ideas (questions);
  `/literature/suggestions` and `/literature/radar` -> Literature; `/activity` -> Log
  (`/timeline`); `/presentations*` -> the presentations folder in All files.

## Final round: hardening and new parts (2026-11)

Platform and ops
- `app.py`: production start checks (`ConfigError`: secret key, https base URL, `db_init`,
  CORS), the `SecurityHeaders` middleware (strict CSP, nosniff, frame DENY, HSTS with secure
  cookies; `no-referrer` + `no-store` on share and invite routes), token masking in the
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
  `/api/legal/{privacy|terms}`. (Calendar `.ics` feeds were removed in 2026-11.)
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

## Cairn Lite and Full Cairn: one design, two menus (2026-11)

Every page has one design (docs/DESIGN.md). **Cairn Lite** (on by default) shows 8 sidebar rows;
**Full Cairn** shows the same 8 rows plus Literature, Submissions, Log and Code. Nothing else
changes between the two.

The mode
- `web/src/layout/lite.ts`: `useLite()` returns `[lite, setLite]`. It is `useCollapsed(LITE_KEY,
  true)` (`components/collapse.ts`): stored in `localStorage` under `cairn-lite`, default `true`,
  and every component that calls it stays in sync.
- The mode is a per-person browser choice only. It is not sent to the server, not stored on the
  account or the project, and not in the project files (there is no backend `mode` field). The
  switch (`layout/LiteSwitch.tsx`) is shown in one place: the sidebar footer (and the collapsed
  rail, as the word "Lite" or "Full").
- Readers: the sidebar (`layout/Sidebar.tsx`, `visibleNav` keeps the rows without `full: true`),
  `layout/ProjectLayout.tsx` (the active row on a Full page), the Search type chips and the
  one-line note on the 4 Full pages (`pages/guide/FullNote.tsx`). The command palette lists all
  12 rows in both modes. Pages do not branch on it; the 4 Full pages still open by URL in Lite,
  with their nearest row (`liteRow`) active: Log → Home, Literature and Submissions → Docs,
  Code → Settings.

What is the same in both modes
- The REST API, the MCP tools, the CLI, the Markdown files, the database and the events. No
  route, tool or file format knows about the mode.
- Comments: a comment on the whole page has no anchor; a comment on a passage has an anchor
  (quote + field). `api/comments.py`, the `comments/` sidecar files and MCP `add_comment` /
  `list_comments` are the one path.

Shell and pages (all in `web/src`)
- `layout/Sidebar.tsx`, `layout/TopBar.tsx` (the "+ New" menu; help and theme in
  `layout/UserMenu.tsx`), `layout/ProjectLayout.tsx`, `components/CommandPalette.tsx`.
- Create: `layout/newItem.ts` (`NEW_ITEMS`, `openNewItem(kind)`) and `layout/NewItemHost.tsx`.
- List pages use `layout/LiteParts.tsx`. Item pages use `components/EntityPageShell.tsx` (one
  layout; `inline` on `properties.rows` puts a property under the title, the rest go into
  "Details").
- Document view: `components/DocumentView.tsx` takes `pageNotes`, `outline`,
  `editing`/`onEditingChange` and `sections` (several fields in one view, one margin). See the
  props contract at the top of the file. `components/docview/marginRegistry.ts` tracks which
  targets and fields have a view on screen; `docview/EntityNotes.tsx` is the fallback list the
  shell shows when no view does, so no comment is lost.

Tests: `tests/test_margin_notes.py` (comments: anchors, page comments, sidecar files),
`tests/test_simplify_backend.py` and `tests/test_vault_removed_features.py` (removed routes,
removed-tool hints, a rebuild with story, board and deck files), `tests/test_api_retries.py`
(REST `client_key`), `tests/test_web_pages_static.py` (source checks) and the opt-in browser
tests `tests/test_ui_*.py` (`test_ui_shell.py`: old URLs; `test_ui_flows.py`: the 8/12 rows,
create through + New, meeting extract, margin comments, `cairn run` in Experiments, share links).

## Retries, runs from the CLI and decision links (2026-11)

- **`client_key` in REST.** The create routes of decisions, ideas, tasks, datasets, meetings,
  issues, results, runs, steps, comments, pointers and threads take an optional `client_key`
  (`schemas.core.ClientKey`). `db.existing_by_client_key(db, Model, project, actor, key)` finds
  the row the same actor made with that key (per agent, or per person without an agent token);
  the route returns it and makes no second row. Datasets, meetings, pointers and threads got the
  column in `0012_client_keys`; the others had it since `0011`. List and item answers include
  `client_key`.
- **Evidence.** `POST /findings/{id}/evidence` with a ref the result already has changes nothing
  and records no event.
- **Decision links.** `DecisionIn.links` (and MCP `record_decision(links=...)`) is a list of
  `"type:key"` refs; `create_decision` links each one (`relates`) in the same transaction.
- **`cairn run`** (`cli.py` `run`): by default it creates a run (status `running`), runs the
  command, logs the step with `run_id`, then sets the run `done` or `failed` from the exit code
  and attaches the metrics from `$CAIRN_METRICS_FILE` or `--metrics`. `--run <id>` attaches to an
  existing run (its status is kept); `--no-run` logs only a step. `cli.experiment_python(cwd,
  command)` finds the Python of the experiment (the interpreter in the command, the project's
  `.venv`, the active env, `.python-version`, or the first `python3` on `PATH` of the child
  environment), not the CLI's own interpreter.

## Pro round: doing now, compare runs, trust, review queue, follow-ups, live numbers (2026-11)

The goal of this round: one honest record of what was DONE, what people and agents are DOING
now, and the chain data -> runs -> results, the same for people (web app) and agents (MCP, CLI).
No new sidebar rows. Migrations `pro_lane1_experiments` -> `pro_lane2_trust` -> `pro_lane3` ->
`pro_lane4` -> `pro_lane5` (one chain after `0012`) add columns and tables only; `LATE_COLUMNS`
in `app.py` stamps a `create_all` database at the right revision (an entry with an empty column
name checks for a whole table).

**Experiments (`cairn/experiments.py`, `api/runs.py`, `schemas/experiments.py`).**
- Data pinned at use: when a run or step links a dataset or data file as input, `data_used`
  keeps its version, files fingerprint, checksum, size and mtime (`pin_inputs`, at first use).
  A change is computed at read time ("version v1 -> v2"); `GET /runs/data-changed` lists them.
- "Lost?" is computed, never written: a running run with heartbeats is lost 30 minutes (3
  missed heartbeats) after the last one; a run without heartbeats after 48 h with no update.
- Runs with the same group, commit and config but other seeds share a `seed_group` (mean ±
  std). The group baseline lives in `status.md` (`models.groups.<g>.baseline`).
- `GET /runs/compare` (2-8 runs, Markdown / LaTeX / CSV), `GET /runs/{id}/rerun`,
  `GET /runs/{id}/patch`, `GET /runs/same`, `GET /runs/now`. `cairn run` saves the patch
  (`git diff HEAD`, max 1 MB, secrets masked), the output tail, a heartbeat every 10 min and
  catches SIGTERM ("killed (time limit or preempted)").
- MCP: `compare_runs`, `get_rerun`, `runs_now`; `register_run` and `start_step` pin data and
  answer `same_runs`.

**Trust (`cairn/trust.py`, `api/findings.py`, `schemas/trust.py`).** One computed chip per
result and run: "Checked by Tom" / "Needs a new check: <reason>" / "Made by agent, not
reviewed" / "Not checked" / "Retracted". A check pins `checked_sha` (claim + text + outcome),
`checked_evidence_sha` (evidence and its run metrics, dataset versions) and `checked_commit`.
Reasons: edited after check, evidence changed after check, data issue, data changed (a run in
the evidence used data that changed since). A run takes the chip of the checked results that
cite it. Results have an `outcome` (positive / negative / inconclusive); a result without
evidence stays a draft; a published result changes only with an `amend_reason`. Agent papers
are looked up (`papers.agent_lookup`, network, before the write gate: for MCP the wrapper does
it before it takes the gate) and wait for a person when not found.

**Home, Inbox, record health (pro lane 3).** `api/home.py` `doing_now` (running steps, runs
with "Lost?", tasks in Doing with an agent state, active agent sessions from
`agent_sessions.active_sessions`), `waiting.py` (one rule for what waits for a person: proposed
decisions, suggested edits and papers, agent draft results; Accept/Decline go through each
item's own service), `record_health.py` (built-in "Missing: ..." rules, `GET /missing`),
`example_project.py` (Start from the example project). The Inbox columns `done_at`,
`snooze_until`, `saved_at`, `emailed_at`, the table `notify_prefs` (E-mail me: off / daily /
right away; `mail.scheduler` runs in the app lifespan) and `member_progress` (first-week list)
are personal instance state: they live only in the database, like notifications.

**Meetings, answers, live numbers, similar items (pro lane 4).** `meetings.follow_up_of_id`
(file: `follow_up_of: "[[...]]"`): a follow-up starts with "Open from last time" (open tasks
carry over) and "Since last time". `comments.is_answer` (file: `answer: true`). Routes
`GET /meetings/follow-up`, `POST|DELETE /comments/{id}/answer`, `POST /docs/{key}/freeze`,
`GET /docs/{key}/check-numbers`, `GET /similar`, `GET /live/{type}/{key}`, `GET /live-runs`,
`GET /datasets/{key}/chain` (dataset -> runs with the version they used -> results with their
chip). Modules `api/live_numbers.py`, `api/similar_items.py`. `[[run:x#metric]]` links the run.

**Agent sessions (D6, `cairn/agent_sessions.py`).** `record_event` writes `payload.session` for
an agent (or a CLI call with `X-Cairn-Session: cli-...`); the id is in the hash chain and the
`.cairn/events/*.jsonl` files, so `reindex()` / `ensure_index()` rebuild the `agent_sessions`
table from the project folder. `session.wrapped_up`, `session.reviewed`,
`session.review_undone` are events too. REST: `/projects/{slug}/agent-sessions` (list, one,
`/diff`, `/review`, `/for/{type}/{id}`) and `/ai-use-statement`. MCP modules
`mcp_tools/pro_*.py` are found by name; they may set `LOG_TOOLS`, `IDEMPOTENT_TOOLS`,
`DESTRUCTIVE_TOOLS`, `OPEN_WORLD_TOOLS`, `REMOVED_TOOLS`, `GUIDE` and `BRIEFING`.

**Where each part lives (pro round).**

| Part | Backend | Web (`web/src`) | MCP / CLI |
|---|---|---|---|
| Doing now, Running now | `api/home.py` (`GET /doing`), `experiments.running_now` (`GET /runs/now`) | `pages/home/DoingNow.tsx`, `pages/experiments/` | `doing_now`, `runs_now`; `cairn doing` |
| To approve (D1) | `waiting.py`, `api/home.py` (`GET /waiting`, `POST /waiting/act`), `GET /api/waiting` | `pages/home/WaitingList.tsx` (Home "For you", Inbox "To approve") | `waiting_for_you`; `briefing.waiting_for_you` |
| Inbox, e-mail | `api/social.py` (`/api/notifications/...`: done, snooze, save, counts, email), `mail.py`, `notify.py` (`run` alerts for failed and lost runs) | `pages/talk/InboxPage.tsx`, `pages/talk/EmailMeCard.tsx` | `get_notifications` |
| Record health | `record_health.py` (`GET /missing`) | `components/MissingLine.tsx` | `whats_missing`; `cairn missing`; `briefing.missing_count` |
| Trust | `trust.py`, `api/findings.py` | `components/TrustChip.tsx`, `pages/log/ResultCheck.tsx` | `get_trust`, `review_result`, `amend_result`; `cairn result review` |
| Compare, rerun, data pins | `experiments.py`, `api/runs.py`, `vault/run_extras.py` | `pages/experiments/ComparePage.tsx`, `RunTable.tsx`, `pages/log/RunPage.tsx` | `compare_runs`, `get_rerun`; `cairn run`, `cairn rerun` |
| Data chain | `api/data.py` (`GET /datasets/{key}/chain`) | `pages/data/DataChain.tsx` | `get_entity`, `impact` |
| Follow-ups, answers | `api/meetings.py`, `api/comments.py` | `pages/docs/MeetingsPage.tsx`, `docview/CommentCard.tsx` | `create_meeting_notes(follow_up_of=)`, `meeting_follow_up`, `mark_answer` |
| Live numbers, similar items | `api/live_numbers.py`, `api/similar_items.py`, `api/docs.py` (freeze, check) | `docview/LiveNumbers.tsx`, `components/SimilarItems.tsx` | `check_doc_numbers`, `freeze_doc_numbers`, `similar_items` |
| Agent sessions, AI-use statement | `agent_sessions.py`, `api/agents.py` | `pages/agents/SessionCards.tsx`, `SessionLine.tsx`, `AiUseStatement.tsx` | `wrap_up_session`, `list_sessions`, `get_session`, `draft_ai_statement` |
| Example project, first week | `example_project.py`, `POST /api/example-project`, `member_progress` | `pages/projects/NewProjectPage.tsx`, `pages/home/HomePage.tsx` | (none: a person's own state) |
| Keys, Undo | (none) | `components/Shortcuts.tsx`, `components/UndoToast.tsx` | (none: UI only) |

Every new state a person sees is also in the tool answers and in `briefing` (`doing_now`,
`waiting_for_you`, `waiting_for_your_person`, `running_runs`, `runs_failed_or_lost`,
`data_changed`, `data_changed_runs`, `trust`, `last_meeting`, `answered_questions`,
`missing_count`, `your_last_session`). Inbox Done/Snooze/Save, the e-mail setting and the
first-week list are a person's own state: they stay in the database and have no MCP tool.

Tests: `tests/test_pro_experiments.py`, `test_pro_experiments_cli.py`, `test_pro_trust.py`,
`test_pro_lane3_home.py`, `test_pro_lane4_*.py`, `test_agent_sessions.py`, `test_pro_gate.py`
(the migration chain, MCP wiring, briefing parts), `test_pro_rebuild.py` (the new file fields
survive a rebuild), `test_pro_fixes.py`, `test_demo_pro.py` and the opt-in browser test
`test_ui_pro.py`.

## Connections round: trace, stance, suspect, loose ends (2026-11)

Design: one Connections panel per item page (no new page, row or mode) that answers four fixed
questions, plus the same answers for agents. Migration `conn_A_stance` (after `pro_lane5`) adds
the nullable `links.stance`; `LATE_COLUMNS` stamps a `create_all` database at `pro_lane5`.

**Walk and trace (`cairn/links.py`).** `walk(start, "up"|"down", depth)` goes level by level
with indexed queries (`ix_links_src_rel`, `ix_links_dst_rel`; at most 600 items, the newest
links first, so the oldest are the ones left out; `Walk.skipped` / `truncated` count them). Up follows
`derived_from`, `produced_by` and `evidence`; a decision, doc, submission or chapter also rests
on the results, runs and data it `relates` to or `mentions`. Down is the old `impact()`
generalised; for an issue it starts at the items it `affects`. A result -> idea or question
`evidence` link means "tests": it is never part of a trace and shows only in For and against.
`GET /graph?focus=` walks from the item (`direction=up|down|both`).

**Connections (`cairn/connections.py`, `api/connections.py`, `schemas/connections.py`).**
`GET /projects/{slug}/connections/{type}/{key}?mode=up|down|for_against|nearby&depth=N` ->
`{focus, mode, default_mode, modes, nodes, edges, truncated, health}`. Default mode by type
(up for result, decision, doc, submission, run; down for dataset, pointer, issue, step, repo;
for_against for idea and question; nearby else). Depth 1 for nearby and for_against, 4 for up
and down (6 for an issue's down, so it reaches the results). At most 40 nodes; 5 or more
siblings of one type and rel become one cluster node (by status, best metric over all members);
in down mode the runs and steps of one column (distance 2+) become one node from 3 on; For and
against never clusters its evidence. Items a walk found but did not load still count in their
cluster ("2600 runs") or in `truncated`. Nearby loads at most 300 neighbours (newest first).
Nodes carry a family (6 colours) and a ring (checked, draft, dead, suspect). The ring is the
item's own and the same in every view; down from an open issue names that issue on everything
it reaches. Edges carry a style (lineage, evidence, problem, loose), the effective stance, a text
label, the agent that made them and `confirmed`. The health line depends on the mode (at most 3
parts): up names the causes once ("rests on 1 unchecked run, 1 dataset with an open issue",
"open issue further up" when the cause is past the trace depth); down says what it reaches
("breaks 7 results (3 checked), 1 decision, 3 docs · owners: ..."; "used by" when the focus is
not an open issue); for_against is the For and against line; nearby has none. Meetings have no
up mode (they mention, they do not rest on). `PATCH /links/{id}` `{stance}` (null = back to the outcome) or
`{confirmed: true}` (people only), editor or owner, events `link.updated` / `link.confirmed`.
`GET /trace/{type}/{key}` is the CLI form (one text line per path).

**Stance.** One rule everywhere (graph, list badges, Home, MCP): the link's explicit stance,
else for a "tests" link the result's outcome (positive supports, negative opposes, inconclusive
informs); in the For and against of a result, a later result that rests on it takes the later
result's outcome. Plain "rests on" evidence has no stance. Vault: an explicit stance is written
under `supports:` / `opposes:` / `informs:` instead of `evidence:` and read back the same way.

**Suspect (`cairn/suspect.py`).** `suspect_map(db, project, visible)` -> `{ref: Suspect(reason,
kind, cause, depth)}`: open issues, retracted results, superseded decisions, deprecated data and
data changed since a run or step used it spread down along every "rests on" link
(`links.is_rest_link`: lineage, rests-on evidence, and a decision / doc / submission / chapter
that `relates` to or `mentions` a result, run or data; never "tests", never meetings). Reasons
are plain words for after "Needs a new check: " ('Open data issue #1 on "Satellite snow maps"',
'Retracted result: "..."', 'Data changed: "..." since run "..." used it'). A guest never sees a
hidden cause; a guest's agent gets "guests cannot use agent tools" instead of "not found". Connections keeps the map of full
readers between answers while nothing it reads changed (counts and newest `updated_at` of the
tables it reads, and the event head). `record_health` adds a "suspect" gap.

**Loose ends and For and against (`cairn/loose_ends.py`, `cairn/for_against.py`,
`api/loose_ends.py`, included by `api/home.py`).** Eight fixed rules, one action per row
(`link_evidence`, `plan_run`, `open`; "result on one run" opens the run). A result with a check
request is left out of "agent result not checked" (it is in someone's inbox). `GET /loose-ends`, `POST /loose-ends/ignore {rule, ref,
undo?}` (editor or owner; team-wide, in `Project.settings["loose_ends_ignored"]`, so it is in
`project.md` and survives a rebuild), `GET /suspect?refs=`, `GET /for-against?refs=`.

**Speed.** On a synthetic project with 5.8k links and 2.5k runs (`GET /connections` through the
app): p95 15-25 ms for up, for and against and nearby; 70 ms for the down trace of a dataset
with 2.5k runs; 100 ms for an issue upstream of it. The app freezes its startup objects for the
garbage collector once (`_freeze_startup_objects`), which removed most of the slow tail.

| Part | Backend | Web (`web/src`) | MCP / CLI |
|---|---|---|---|
| Connections panel | `connections.py`, `links.py` (`walk`, `trace`), `api/connections.py` | `components/connections/` (List, lazy Graph, full-screen modal), `components/LinksPanel.tsx`, `api/connections.ts`, `pages/data/graph/layout.ts` (`layoutCompass`) | `trace`, `impact` (alias of a down trace, up to 5000 items, with `truncated`), `get_entity.health`; `cairn trace` |
| Stance, confirm | `links.set_stance`, `links.confirm_link`, `PATCH /links/{id}`, vault `supports:`/`opposes:`/`informs:`; the idea detail's `evidence[].stance` | `components/connections/StanceMenu.tsx` (graph, list, the idea page's "Tests and evidence") | `set_stance`, `add_link(stance=)` |
| Entry points | (none) | `TrustChip` `trace` / `HowDoWeKnow` (result and run pages), issue page "What does this break?", palette "Connections of ..." | (none) |
| Suspect | `suspect.py`, `record_health.py` | rings in the graph, `pages/home/` "Where we stand" lines | `trace` lines, `get_entity.health` |
| Loose ends, For and against | `loose_ends.py`, `for_against.py`, `api/loose_ends.py` (via `api/home.py`) | `pages/home/LooseEnds.tsx`, `pages/home/ForAgainstLine.tsx`, `pages/home/looseEndsApi.ts` | `gaps`, `briefing.loose_ends`; `cairn gaps` |
| Obsidian graph colours | `vault/obsidian_graph.py` (`.obsidian/graph.json` only when missing; called by `vault/engine.py` for a new folder and by `vault/reader.py` at rebuild and export) | (none) | (none); open the folder in Obsidian (VAULT.md "The global brain map in Obsidian") |

Tests: `tests/test_conn_trace.py`, `test_conn_lane_b.py`, `test_conn_gate.py` (the demo with
explicit stances and an ignored loose end rebuilt from files; graph.json never overwritten) and
the opt-in browser test `test_ui_connections.py`.

## Night build: offline CLI, sweeps, find runs, agent setup, reruns, paper loop (2026-11)

The functional plan of 2026-11-24 (top 10), built in three lanes (CLI, experiments, agents) and
merged by a gate. Every part has a web, MCP and CLI face; new run fields are written to the run
file and read back by `cairn vault rebuild`.

| Part | Backend | Web (`web/src`) | MCP / CLI |
|---|---|---|---|
| Offline outbox | (server: `runs.source = "sync"`, past `ended_at`/`heartbeat_at`; a synced run with an end is never "Lost?") | (none) | `outbox.py`; `cli.Api` queues POST/PATCH writes on a connect error or 502/503/504 (`client_key = cli:<id>`, placeholder ids `local:<id>`); `cairn sync [--status --watch --dry-run --skip-failed]`; `CAIRN_OUTBOX`, `CAIRN_OFFLINE` |
| Sweeps | `experiments.is_lost` (30 min after the last heartbeat, else 48 h), `same_runs` (seed, and the config must match when one is given), W&B pull on a new `tracker_url` (`api/runs.py`) | (none) | `cli.config_from_command`, Slurm group and requeue key `slurm:<cluster>:<job>:<task>:<sha1(cmd)[:8]>`, tracker link scan |
| Find runs | `experiments.parse_run_query` / `match_run` / `query_runs`; `GET /runs?where=&columns=varying&format=csv&fold=1`; `importers/runs_table.py` (kind `runs`) | `pages/log/RunsPage.tsx` (query box, varying columns, Download CSV), `pages/experiments/` | `find_runs`; `cairn runs [ls|export] [--wait]`, `cairn import runs` |
| Run files | `attachments.py` (download-only types, sniffing), `attachments.produced_by_run_id`, `POST /runs/{id}/attachments`, signed `PUT /api/uploads/{token}` (`api/social.py`), `api/runs.resolve_run_file`, `GET /live/run/{id}?file=` | `RunPage` "Files (N)", `components/docview/LiveNumbers.tsx` `LiveFile` (`![[run:ID#file:fig.png]]`) | `get_upload_url`; `cairn run --save GLOB` |
| Reruns | `runs.rerun_of_id`/`rerun_kind` (+ a `reruns` link for Connections), `GET /runs/rerun-plan`, `POST /runs/{id}/reproductions`, `experiments.reproduction_verdict`, `GET /runs/reruns-of-evidence`, trust reasons "newer run available" / "did not reproduce" | `RunPage`, `ResultPage` ("Use the new runs"), `IssuePage` ("N runs to redo") | `get_rerun(affected_by=)`, `report_reproduction`, `amend_result(swap_redo=true)`, `register_run(rerun_of, rerun_kind)`; `cairn run --redo-of/--reproduces`, `cairn rerun --affected-by`, `cairn rerun ID --exec` |
| Toolsets | `mcp_server.TOOLSETS` (core 22; review, data, docs, meetings, github, all), `?tools=` / `X-Cairn-Tools`, `GET /mcp/toolsets`; a call outside the set runs and answers a `hint` | `pages/agents/ConnectPage.tsx` (snippets use `?tools=core`) | (all) |
| Agent loop | `api/agent_loop.py` (`GET /briefing`, `POST /agent-sessions/current/wrap-up`, `GET /agent-sessions/{current|sid}/check`) through `mcp_server.run_as_tool` (same tokens, scopes, rate limits); `agent_sessions.bind_session` (one session per window, in memory), `session_loose_ends`, `sweep_auto_wrap_ups` (automatic note, lazily on the next agent write) | `pages/agents/SessionCards.tsx` ("Automatic note", Next/Open/Check, "Left open") | `check_my_session`, `wrap_up_session(done, open, check, next, for_agent)`, `briefing.handoff`; `cairn agent setup`, `cairn hook session-start|pre-compact|stop|session-end`, `cairn brief`, `cairn wrap-up`; plugin in `integrations/claude-code/` |
| Paper loop | `api/live_numbers.py` (`numbers.tex`, `numbers.json`; `\cairnStale` and a `% WARNING` block), `importers/papers.py` (BibTeX and CSL-JSON, citekeys kept) | doc "…" and submission Export menus: "Download numbers.tex" | `get_numbers`; `cairn numbers [--strict]`, `cairn import papers refs.bib` |

Permissions: a `log` token may also, over REST, propose a decision (forced to `proposed`), add a
task (never as done), claim a task nobody else holds, request a check, add files to its own runs
and report a reproduction (`permissions.LOG_ROUTES`, the same rules as the MCP log tools). The CLI
in an agent's shell (`$CAIRN_AGENT` set by the SessionStart hook) uses that agent's token, so its
writes join the agent's session. `body_limit.py` gives run file uploads the attachment limit.

Tests: `tests/test_cli_outbox.py`, `test_cli_sweeps.py`, `test_cli_daily.py`, `test_runs_query.py`,
`test_importers_runs.py`, `test_run_files.py`, `test_reruns.py`, `test_mcp_toolsets.py`,
`test_agent_hooks.py`, `test_session_close.py`, `test_numbers_tex.py`, `test_importers_bibtex.py`,
`test_night_gate.py` (cross-lane: rebuild keeps files, `rerun_of`, `tracker_url`, `source`).

## Release 0.2.0: agents & tokens, handover, export with history, notebooks, primer, alerts, search filters

Built in four lanes and merged by a gate. No migration: every new fact is in a field that
already existed, in the event log (`.cairn/` in the project folder, so a rebuild keeps it) or is
computed when read.

| Part | Backend | Web (`web/src`) | MCP / CLI |
|---|---|---|---|
| Agents & tokens | (no API change; `GET /tokens` filtered in the browser) | `pages/agents/AgentsPage.tsx` (per project "Agents & tokens": sessions, agents, "Your tokens for this project", rules), account page "Agents and tokens (all projects)", `pages/agents/shared.tsx` (token owner words) | `cairn use` / `cairn whoami` warn when `CAIRN_PROJECT`, `CAIRN_URL` or `CAIRN_TOKEN` differs from the config file |
| Newcomer primer | `primer.py` (`build_primer`, `is_new`: no earlier event of this person or agent; `member.*` events do not count); `GET /briefing?detail=primer` (`api/agent_loop.py`, Bearer or web login) | `pages/agents/NewHereCard.tsx` on Home (web login only, closes per browser) | `briefing(primer=None\|true\|false)` (added after `_fit`); `cairn brief --primer` |
| Handover | `handover.py` (open work: tasks, issues, ideas, steps, datasets, unchecked results, agent tokens; `<type>.handed_over` and `member.handed_over` events; a "Handover: A to B" doc); `GET/POST /members/{user}/handover`; `DELETE /members/{user}` answers 409 when the person has open work (`?handover=skip`, `?handover_to=`) | `pages/settings/HandoverDrawer.tsx` (used by `pages/sharing/MembersSharingPage.tsx` for Remove and Leave) | `handover` (read only, `mcp_tools/handover.py`, set `meetings`); `cairn handover PERSON [--to --remove --stop-steps]` (`cli_export.py`) |
| Export with history | `export_bundle.py` (streamed zip; `?history=1` adds `<slug>.bundle`, `tables/runs.csv`, `tables/results.csv`, `papers.bib`, `README.md`); `api/vault.py` export route | `pages/settings/slots/VaultCard.tsx` ("Download with history") | `cairn export [--history] [-o]` (`cli_export.py`) |
| Run group alerts | `notify.py`: a run alert folds into the person's item of the same `Run.group` (updated within `FOLD_WINDOW`, 24 h); "sweep finished" when no run of the group is still running; `run_group_alert` makes the text when read (nothing stored); used by `api/social.py` (bell, Inbox), `api/home.py` (For you), `mail.py` | `components/NotificationsBell.tsx` (`RunGroupAlert`), `pages/talk/InboxPage.tsx` | `get_notifications` items have `group`; `register_run` sends the old status (`from`) |
| Search filters | `search.parse_query` (`type: by: agent: is: since: until: on:`; `SearchQueryError` → 400 with the reason), used by `api/core.py` search routes | `pages/search/SearchPage.tsx`, `pages/search/filters.ts` | `search` (tool error with the reason); `cairn search WORDS FILTERS` |
| Notebook client | `clients/python/` (package `cairn-client`, Python 3.9+, `httpx`; `cairn_client/_outbox.py` is a copy of the outbox format of `outbox.py`, checked by `tests/test_outbox_client_copy.py`) | (none) | `cairn.run(...)`, `%%cairn_run`, `python -m cairn_client sync\|status`; `make test-client`; [notebook.md](notebook.md) |

Tests: `tests/test_v020_agents_primer.py`, `test_v020_agents_cli.py`, `test_ui_v020_agents.py`,
`test_v020_handover.py`, `test_v020_export.py`, `test_v020_alerts.py`, `test_v020_search.py`,
`test_v020_mail.py`, `test_outbox_client_copy.py`; `clients/python/tests/` (`make test-client`).

## Test layers

| Layer | Where | Run with | What it covers |
|---|---|---|---|
| Unit and API | `tests/test_*.py` | `make test` | services, REST, MCP tools, CLI with a mock transport, vault round trips, migrations (`tests/test_migrations.py`); each test has a fresh SQLite DB (`tests/conftest.py`) |
| Browser (opt-in) | `tests/test_ui_*.py` | `CAIRN_UI_TESTS=1 uv run pytest tests/test_ui_*.py` | page flows in Chromium (Playwright) against a built web app |
| End to end (opt-in) | `tests/e2e/{people,data,agents}/` | `make e2e` | the 54 scenarios of [CHECKLIST.md](CHECKLIST.md) against a real server: web (Playwright), REST, MCP over HTTP and the real `cairn` CLI in subprocesses with a temp `HOME` |

`make e2e` runs `tests/e2e/run.py`. For each suite it starts a server from the working tree
(`uvicorn`, port `E2E_PORT`, default 9040) on an empty data dir in a temp folder, sets
`CAIRN_E2E=1` and the `CAIRN_E2E_*` variables the suite needs, runs pytest in the suite folder
(its own `pytest.ini`, so `tests/conftest.py` is not loaded) and stops the server. The data
suite runs the server with the per-IP HTTP rate limits off (`tests/e2e/data/serve_e2e.py`); the
agents suite runs it with `CAIRN_VAULT_WATCH`, `CAIRN_VAULT_GIT` and open sign-up, and can restart
it (`restart.sh`). `tests/conftest.py` has `collect_ignore = ["e2e"]`, and without `CAIRN_E2E=1`
every e2e test is skipped.

