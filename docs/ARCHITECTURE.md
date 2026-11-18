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
| `create_all` (default) | SQLAlchemy `create_all` + the search index. New tables are added; changed columns are not. | dev, tests |
| `migrate` | `alembic upgrade head` (a database made by `create_all` is stamped first), then `create_all` as a safety net | Docker image |
| `none` | nothing | special setups |

The only migration today is `migrations/versions/0001_initial_schema.py` (nothing is deployed
yet, so it was regenerated from the models). When models change, add a migration:
`uv run alembic revision --autogenerate -m "what changed"`. `tests/test_migrations.py` fails when
the models and the migrations differ.
