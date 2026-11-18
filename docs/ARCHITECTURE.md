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
  `NotificationsBell`, `pages/talk/DiscussionsAbout` (J) and `CommandPalette` (G) are stubs with
  fixed props, already used by `EntityPageShell` and the top bar.
- `mcp_server.build_mcp()` returns the FastMCP app — module F adds tools.

## Database schema

Dev and tests: `CAIRN_DB_INIT=create_all` (default) creates tables on startup. Docker:
`CAIRN_DB_INIT=migrate` runs `alembic upgrade head` (it stamps an existing create_all database
first). The initial migration is `migrations/versions/0001_initial_schema.py`; when models change,
add a migration with `uv run alembic revision --autogenerate -m "..."`.
