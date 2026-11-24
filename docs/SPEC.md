# Cairn — specification v1

> v2 additions (Markdown project folders, GitHub, sharing, story, document view, submissions, digest) are in docs/SPEC-V2.md. Where they differ, v2 wins.

> **2026-11 simplification.** Some parts below were later removed from the app (their files and
> DB rows are kept): Story, the Status page, presentations, brainstorm boards, the weekly digest,
> the literature radar, the live log and stages view, reactions, presence, annotations, calendar
> feeds and Explore. Lite and Full now share one page design. See docs/ARCHITECTURE.md ("Removed
> parts") and docs/ROADMAP.md.

Cairn is a shared space where a research team (people **and** their AI agents) **thinks, talks and
works together**: they brainstorm and discuss ideas, share results, read and suggest papers, plan
work, and — underneath everything — keep a transparent trail of what was done, **why and how**, from
the first data download to the paper rebuttal and code release. Logging is the backbone, not the
product: the product is collaboration.

Four parts, one project:
- **Think** — ideas (with votes, owners and status from raw to validated), brainstorm boards (sticky
  notes, clusters, dot voting, promote to idea), discussions (threads), literature.
- **Share** — result posts with figures, tables and linked runs; a project home feed of what is new;
  reactions, @mentions, notifications, follow.
- **Work** — tasks/kanban, meetings, decisions, docs with comments.
- **Trace** — data, pointers, issues + impact, steps, runs, timeline, live activity of people and agents.

Data never lives in Cairn: Cairn stores only **metadata and pointers** to data that stays where it is
(clusters, S3, Hugging Face, network shares). Small **figures** (images/PDF attached to results,
ideas, discussions and docs) are the one exception: they are stored as attachments with a size
limit (`CAIRN_MAX_ATTACHMENT_MB`, default 10) and can be turned off.

A cairn is a pile of stones hikers leave to mark the trail for the next people. New team members
follow the trail instead of repeating the work.

## 1. Principles

0. **Collaboration first.** The home of a project is a feed of ideas, discussions and results, not a
   log. Every object can be discussed (comments), reacted to, linked and followed.
1. **Everything is traced.** Every change is an event in an append-only, hash-chained log.
2. **Facts are captured, intent is written.** Importers, the CLI and agents capture facts (commands,
   configs, hashes, paths). People and agents add the *why*.
3. **Metadata only.** No data files are uploaded. A `Pointer` says where data is and how to reach it.
4. **Agents are members.** Users bring their own agents. An agent has its own identity and token,
   always acts *for* a user, and every action shows both.
5. **Open by default, private when needed.** Projects are `private` or `public` (read-only for all).
6. **Self-host or cloud, same thing.** One Docker image. Our cloud is just a hosted instance.
7. **Simple English** in UI text and docs.

## 2. Stack and layout

- Backend: Python 3.12+, `uv`, FastAPI, SQLAlchemy 2.0 (sync, `Mapped[...]` style), SQLite (WAL) by
  default, Postgres via `CAIRN_DATABASE_URL`. Alembic for migrations. Pydantic v2 schemas.
- Frontend: React 19 + TypeScript + Vite + Tailwind v4 + React Router 7 + TanStack Query 5,
  react-markdown + remark-gfm, CodeMirror 6 (`@uiw/react-codemirror`), `@dnd-kit` for kanban,
  `@xyflow/react` for lineage graphs, `lucide-react` icons. Light + dark theme.
- MCP: `mcp` Python SDK (FastMCP), streamable HTTP mounted at `/mcp`, Bearer token auth.
- CLI: `cairn` (Typer), same Python package.
- Production: the backend serves the built SPA from `web/dist`. One Docker image, `docker-compose.yml`.

```
cairn/
  pyproject.toml  uv.lock  Dockerfile  docker-compose.yml  Makefile  .env.example
  src/cairn/
    app.py            # create_app(); mounts routers, /mcp, SPA
    config.py         # Settings (env prefix CAIRN_)
    db.py             # engine, SessionLocal, Base, get_db
    ids.py            # new_id() -> ULID-like sortable string ids
    models/           # one file per module (see §4); models/__init__.py imports all
    schemas/          # pydantic schemas, one file per module
    auth.py           # passwords, sessions, tokens, current_actor dependency
    permissions.py    # require_project_role(...)
    events.py         # record_event(...) — the ONLY way to append to the log
    links.py          # add_link, links_of, impact(...) graph service
    api/              # one router per module: projects.py, data.py, steps.py, runs.py, ...
    mcp_server.py
    radar.py          # literature radar fetchers (arXiv, OpenAlex)
    importers/        # git_log.py, hydra.py, minutes.py, papers.py, manifest.py
    checker.py        # pointer checker (runs where the data is)
    cli.py
    demo.py           # generic demo project seed (fictional, no real data)
  migrations/         # alembic
  tests/              # pytest, one test file per module at least
  web/
    src/
      main.tsx  App.tsx  routes.tsx
      api/client.ts   # fetch wrapper, errors, auth
      api/<module>.ts # typed calls per module
      components/     # shared UI kit (Button, Card, Badge, Table, Modal, Markdown, EntityLink,
                      # ActorBadge, StageBadge, EmptyState, PageHeader, Tabs, CommentsPanel slot)
      pages/<module>/ # pages per module
```

## 3. Core concepts

- **Actor** = `(user_id, agent_id | null)`. Every write records both. UI shows
  "Sara" or "claude-code (for Sara)".
- **Stage** enum (lifecycle): `data, design, code, train, eval, write, submit, review, release, other`.
- **Entity reference** = `(entity_type, entity_id)`. `entity_type` is one of:
  `project, location, dataset, pointer, issue, annotation, step, run, finding, decision, task,
  meeting, doc, comment, paper, suggestion, idea, board, note, thread, post, attachment`.
  (`finding` is shown in the UI as a **Result**.)
- **Reactions** (core): any user/agent can react to any entity with one of
  `like, idea, question, agree, disagree, celebrate`. **Follows** (core): a user follows an entity or
  a project and gets notifications for it. **Attachments** (core): small files (png, jpg, svg, gif,
  webp, pdf) attached to any entity, stored under `CAIRN_ATTACHMENTS_DIR` (S3 later), served with
  correct content-type, `Content-Disposition` safe, SVG served as attachment (no inline scripts).
- **Event**: append-only row. `record_event(db, project_id, actor, kind, entity_type, entity_id,
  summary, payload)` computes `hash = sha256(prev_hash + canonical_json(event))`. Event kinds are
  `<entity>.<verb>`, e.g. `dataset.created`, `issue.opened`, `issue.resolved`, `step.logged`,
  `task.moved`, `doc.edited`, `comment.added`, `paper.suggested`. Every API write calls it.
- **Links** (typed edges between entity refs) with `rel` in:
  - `derived_from`: src was produced using dst (lineage; e.g. run → dataset, dataset → dataset).
  - `produced_by`: src was produced by step dst.
  - `affects`: issue src affects dst.
  - `fixes`: step/run src fixes issue dst.
  - `mentions`: free reference (auto-created from `[[type:id]]` or `[[Title]]` wikilinks in Markdown).
  - `evidence`: finding src is supported by dst.
  - `relates`: generic.
- **Impact** of an entity X = X's `affects` targets (if X is an issue) plus every entity that
  transitively `derived_from` any of them (reverse traversal), plus findings whose `evidence` is in
  that set, plus docs/decisions that mention them. `links.impact(db, ref) -> list[ImpactItem(ref,
  title, depth, path)]`. This powers the "what does this data bug break?" view.
- **Pointer**: `location_id`, `path` (relative to the location root; may use `${VAR}`), `kind`
  (`file, dir, zarr, parquet, netcdf, geotiff, table, url, other`), `size_bytes`, `checksum`,
  `meta` (json: variables, shape, units, time range, crs…), `status`
  (`unknown, ok, missing, changed, no_access`), `last_checked_at`, `note`. Attached to a dataset or
  a run (`owner_type`, `owner_id`).
- **Location**: named place where data lives: `name` (e.g. `clariden-go080`), `kind`
  (`hpc, s3, hf, http, share, git, local, other`), `root` (e.g. `/capstor/store/cscs/2go/go080`),
  `access_note` (e.g. "needs go080 group"), `env_var` (e.g. `ECOCLIM_DATA_ROOT`).

## 4. Data model (all ids are strings from `ids.new_id()`; all rows have `created_at`, `updated_at`)

Project-scoped rows have `project_id`, and creator columns `created_by_user_id`, `created_by_agent_id`.

| Module | Table | Main columns |
|---|---|---|
| core | `users` | email (unique), name, password_hash, is_admin |
| core | `sessions` | user_id, token_hash, expires_at |
| core | `projects` | slug (unique), name, description, visibility (`private/public`), start_here (md) |
| core | `memberships` | project_id, user_id, role (`owner/editor/viewer`) |
| core | `agents` | owner_user_id, name, kind (`claude-code, codex, cursor, custom…`), description |
| core | `api_tokens` | user_id, agent_id (nullable), name, token_hash, prefix, scopes (`read`/`write`), last_used_at, revoked_at |
| core | `events` | project_id, ts, actor_user_id, actor_agent_id, kind, entity_type, entity_id, summary, payload (json), prev_hash, hash |
| core | `links` | project_id, src_type, src_id, rel, dst_type, dst_id, note; unique(src,rel,dst) |
| data | `locations` | project_id, name, kind, root, env_var, access_note |
| data | `datasets` | project_id, name, slug, description (md), role (`input/target/auxiliary/derived/output/other`), source_url, license, version, status (`active/legacy/deprecated`), card (json: Croissant-like fields: variables, units, temporal/spatial coverage, resolution, known_limitations) |
| data | `pointers` | project_id, owner_type, owner_id, location_id, path, kind, size_bytes, checksum, meta, status, last_checked_at, note |
| data | `issues` | project_id, number (per-project seq), title, body (md), kind (`data_bug/code_bug/question/erratum/other`), severity (`low/medium/high/critical`), status (`open/confirmed/fixed/wontfix/closed`), stage, assignee_user_id, workaround (md) |
| data | `annotations` | project_id, target_type, target_id, selector (json: e.g. `{"samples":[…]}`, `{"region":{"bbox":[…]},"time":[from,to]}`, `{"column":"pp"}`), label, body (md) |
| log | `steps` | project_id, stage, title (what), why (md), how (md), command, cwd, git_repo, git_commit, env (json), status (`planned/running/done/failed/abandoned`), started_at, ended_at, exit_code, run_id (nullable), source (`web/cli/mcp/import`) ; inputs/outputs are links (`derived_from` / `produced_by`) |
| log | `runs` | project_id, name, group, intent (md — *why the run exists*), config (json), model_summary, status (`planned/running/done/failed/discarded`), started_at, ended_at, metrics (json), compare_to (json list of run ids), tracker_url (W&B/MLflow) |
| log | `findings` | project_id, title (claim), body (md), status (`draft/checked/published/retracted`), stage ; evidence via links |
| tasks | `tasks` | project_id, number, title, body (md), status (`backlog/todo/doing/review/done`), priority (`low/normal/high`), assignee_user_id, assignee_agent_id, due_date, stage, position (float, for ordering), source_meeting_id |
| tasks | `decisions` | project_id, number, title, context (md), decision (md), alternatives (md), status (`proposed/accepted/superseded/rejected`), decided_on (date), source_meeting_id, superseded_by_id |
| docs | `docs` | project_id, title, slug, body (md), version (int), kind (`note/report/paper/rebuttal/readme/other`) |
| docs | `doc_versions` | doc_id, version, body, author ids |
| docs | `meetings` | project_id, date, title, attendees (json list of strings), notes (md), raw (md) |
| docs | `comments` | project_id, target_type, target_id, parent_id, anchor (json `{quote, prefix, suffix}` or null), body (md), resolved |
| lit | `papers` | project_id, title, authors (json), year, venue, url, arxiv_id, doi, abstract, tags (json), status (`to_read/reading/read/relevant/used/not_relevant`), why (md — why it matters), notes (md) |
| lit | `suggestions` | project_id, paper fields (title, authors, year, url, arxiv_id, abstract), source (`radar/user/agent`), radar_query_id, reason, score, status (`pending/accepted/rejected`), decided_by_user_id, paper_id |
| lit | `radar_queries` | project_id, query, sources (json `["arxiv","openalex"]`), active, last_run_at, interval_days |
| core | `reactions` | project_id, target_type, target_id, kind, user_id, agent_id; unique(target, kind, user, agent) |
| core | `follows` | user_id, project_id, target_type (nullable = whole project), target_id |
| core | `attachments` | project_id, target_type, target_id, filename, content_type, size_bytes, sha256, storage_path, caption |
| core | `notifications` | user_id, project_id, event_id, reason (`mention/follow/assigned/reply/review_requested`), read_at |
| ideas | `ideas` | project_id, number, title, body (md: the idea), motivation (md), hypothesis (md), expected_outcome (md), effort (`s/m/l`), risk (`low/medium/high`), status (`raw/discussing/planned/testing/validated/rejected/parked`), owner_user_id, tags (json), score (cached votes), parent_idea_id, source (`web/meeting/agent/brainstorm`), source_meeting_id; tested by runs/steps/tasks via links (`relates`/`evidence`) |
| ideas | `idea_votes` | idea_id, user_id, value (+1/-1) |
| ideas | `boards` | project_id, title, prompt (md: the question being brainstormed), status (`open/voting/closed`), votes_per_person (int), closes_at |
| ideas | `notes` | board_id, project_id, text, color, x, y (canvas position), cluster (string), author ids, votes (json map user_id→count), promoted_idea_id |
| talk | `threads` | project_id, number, title, category (`question/proposal/result/announcement/general/review`), status (`open/answered/resolved/closed`), pinned, resolution (md summary), resolved_decision_id, target_type/target_id (optional: thread about an entity) |
| talk | `posts` | thread_id, project_id, parent_post_id, body (md), edited_at, is_answer |

Search: SQLite FTS5 virtual table `search_index(project_id, entity_type, entity_id, title, body)`
kept in sync by a `index_entity()` helper called on writes (fallback to `ILIKE` on Postgres).

## 5. API conventions

- JSON REST under `/api`. Project-scoped routes: `/api/projects/{slug}/<module>/...`.
- Auth: session cookie `cairn_session` (httpOnly, SameSite=Lax) for the browser; `Authorization:
  Bearer cairn_<token>` for CLI, agents and MCP. One dependency `current_actor` returns
  `Actor(user, agent | None, scopes)`. Anonymous actor allowed for GET on public projects.
- Roles: viewer = read; editor = write; owner = members/settings/delete. Token scope `read` caps to read.
- Lists: `?q=&limit=&offset=` plus module filters; response `{items: [...], total: n}`.
- Errors: `{detail: "..."}` with proper status codes. 404 (not 403) for private projects you can't see.
- Every write: permission check → change → `record_event` → `index_entity` → commit.
- Every entity response includes `id, project_id, created_at, updated_at, created_by: {user, agent}`.
- Generic endpoints (core): `GET/POST /api/projects/{slug}/links`, `GET .../impact/{type}/{id}`,
  `GET .../events?kind=&entity_type=&entity_id=&actor=&stage=&since=`, `GET .../search?q=`,
  `GET .../graph` (nodes+edges), `GET .../entities/{type}/{id}` (resolve any ref → title + url),
  `GET .../activity/stream` (SSE of new events).
- Health: `GET /api/health`. Current user: `GET /api/me`. Auth: `POST /api/auth/register|login|logout`.
  First registered user becomes admin. `CAIRN_ALLOW_SIGNUP=true|false`.

## 6. Modules (each = backend router + models + schemas + tests + frontend pages)

**core (foundation)** — users, auth, sessions, tokens model, projects, memberships, events, links,
impact, entity resolver, search index, permissions, SPA shell, UI kit, demo seed.

**A. data** — locations, datasets (card editor), pointers (CRUD + bulk add), issues (data bugs /
errata, with "affects" links and an **Impact** tab), annotations on datasets/pointers/runs.
Dataset page tabs: Card · Pointers · Pipeline (steps that produced/used it, as a graph) · Issues ·
Annotations · Comments. Issue page shows the impact list.

**B. log** — steps (log a step with what/why/how/inputs/outputs), runs (table with group filter,
run page with config viewer, intent, pointers, metrics, lineage), findings (claim + evidence).
Project **Timeline** page (events + steps, filter by stage / actor / kind, grouped by day) and a
live **Activity** feed (SSE). Stage swimlane view of the lifecycle.

**C. docs** — Markdown docs with CodeMirror editor, preview, versions (optimistic concurrency:
`PUT` with `base_version`, 409 on conflict, show diff), wikilinks `[[Title]]`/`[[issue:12]]` →
`mentions` links + backlinks panel; inline **anchored comments** (select text → comment; anchor by
quote+prefix+suffix; threads, resolve), generic comments on any entity (`CommentsPanel` component
used by all modules). **Meetings**: list, create from template (Date / Attendees / Notes / Action
items), paste raw minutes; "extract" turns `Action items` lines into tasks and lines starting with
`Decision:` into decisions (deterministic parser; agents can do smarter extraction via MCP).

**D. tasks** — kanban board (drag between status columns, reorder), list view, filters (assignee,
stage, label), task page; decisions log (ADR-style) with status and supersede chain.

**E. literature** — papers (add by URL / arXiv id / DOI with metadata fetch from arXiv / OpenAlex /
Crossref; manual fallback), tags, status, why, notes, comments; **suggestion queue** (accept →
paper, reject with reason); **radar** queries run on a schedule (background task, interval_days)
and on demand, fetching new arXiv/OpenAlex results into the queue (dedupe by arxiv_id/doi/title).
Network calls go through one client that tests mock.

**F. agents & MCP** — agents CRUD (owned by a user), API tokens (create shows the token once,
revoke), settings page "Connect your agent" with copy-paste commands for Claude Code / Codex /
generic MCP. MCP server tools (all project-scoped, permission-checked, events recorded with the
agent as actor):
`list_projects, get_project_state` (summary: open issues, tasks by status, recent steps, recent
decisions, pending suggestions), `search, get_entity, read_log` (events/steps filters),
`log_step, start_step, finish_step, report_issue, update_issue, annotate, add_comment,
create_task, update_task, claim_task, record_decision, register_run, add_pointer, add_dataset,
log_finding, add_link, impact, search_papers, add_paper, suggest_paper, add_paper_note,
read_doc, append_to_doc, create_meeting_notes, get_feed, propose_idea, update_idea, vote_idea,
critique_idea (adds a comment with a structured critique), list_ideas, add_board_note,
list_board, start_thread, reply_thread, share_result, react, follow, get_notifications`. Also MCP resources/prompts: a `cairn://guide`
resource telling agents how to log steps well (what/why/how, link inputs and outputs).

**G. overview & settings** — project list (mine + public, with a public **Explore** page for
discovering open projects), create project, project **Overview** dashboard (a second tab next to
the Home feed, which module J owns) (Start here, stage progress, open issues, active tasks, latest steps, recent decisions,
pending paper suggestions, who is active now — people and agents), global search page (Cmd-K
palette), lineage **Graph** page, project settings (name, visibility, members & roles, locations,
danger zone), user settings.

**H. CLI, importers, checker** — `cairn` CLI talking to the API with a token
(`cairn login --url --token`, config in `~/.config/cairn/config.toml`):
`cairn run -m "why" --stage data --title "…" --in <ref|path> --out <ref|path> -- <command…>`
(runs the command, captures git repo/commit/dirty, cwd, exit code, duration, env subset, logs a
step), `cairn step log …`, `cairn log` (print timeline), `cairn issue report …`,
`cairn import git <repo-path> [--since]`, `cairn import hydra <runs-dir>` (reads
`.hydra/config.yaml` / `overrides.yaml` per run dir → runs + pointers), `cairn import minutes
<file.md>` (the meeting format in §6.C, multiple meetings per file split on `Date` headers),
`cairn import papers <file.md|.txt>` (URLs → papers with metadata), `cairn import manifest
cairn.yaml` (declarative locations/datasets/pointers/runs — document the format in docs),
`cairn check [--location NAME]` (pointer checker: runs on the machine that can see the data;
resolves paths with the location root/env var, records exists/size/mtime, reads light metadata for
zarr (`.zmetadata`/`zarr.json`), parquet (schema), netcdf/geotiff only if libraries are present;
never uploads data; reports status back). Importers are also callable from the API
(`POST /api/projects/{slug}/import/{kind}`, file upload of text only) and are idempotent
(re-import does not duplicate: match on natural keys).

**I. ideas & brainstorm** — Ideas page (cards and list; sort by score/new/status; filters by status,
tag, owner), idea page (sections: idea, motivation, hypothesis, expected outcome, effort/risk; up/down
votes; status workflow; "test this idea" creates a linked task or planned run; linked evidence
(runs, results, papers); discussion via CommentsPanel; sub-ideas). Brainstorm boards: a canvas
(@xyflow/react, nodes = sticky notes, drag to move, color, cluster labels) with a prompt question,
add notes fast (Enter to add next), dot voting with N votes per person when status is `voting`,
results view sorted by votes, "promote to idea" for a note or a whole cluster. Live-ish updates by
polling or SSE (2–3 s). Agents can add notes/ideas and critique ideas via MCP.

**J. discussions, results feed & notifications** — Discussions: threads with categories, Markdown
posts with @mentions (`@name` autocomplete of members → notification) and entity refs, replies,
mark answer, resolve with a summary, "turn into decision" (creates a decision linked to the thread),
pin; a thread can be *about* any entity (shown on that entity's page as "Discussions").
**Home feed** = the project landing page: a mixed, filterable stream of new ideas, result posts,
discussions, decisions, data issues, important steps and paper suggestions, each card with author
(person or agent), reactions, comment count, and quick reply. "Share a result" composer: title,
claim, figure upload(s), Markdown, link runs/datasets/ideas (creates a `finding` shown as a Result,
plus an `evidence` link per linked entity). Reactions component used on every entity page. Follow
button on every entity page. Notifications inbox (bell in top bar, unread count; mark read; links to
the event). Shared components it owns: `Reactions.tsx`, `FollowButton.tsx`, `MentionTextarea.tsx`,
`AttachmentUploader.tsx`, `NotificationsBell.tsx`. Core provides the APIs for reactions, follows,
attachments and notifications (written by foundation); notifications are created by a core hook in
`record_event` (assignee, followers of the entity/project, mentioned users) — J implements
`notify.py` with the mention parser and the fan-out rules; foundation calls it.

## 7. Non-goals for v1 (in docs/ROADMAP.md)

Real-time co-editing (Yjs), P2P sync over iroh tickets, the desktop app (Tauri), end-to-end
encryption, OAuth login, RO-Crate export, DOI/Zenodo snapshot, compute launching. The data model
(append-only hash-chained events, string ids, metadata-only) must not block these.

## 8. Quality bar

- `make test` (pytest) and `make check` (ruff + `tsc --noEmit` + vite build) pass.
- Each module has API tests (happy path, permissions, public/private, agent actor recorded).
- UI works at 1280px and at phone width; empty states everywhere; no console errors.
- No real project data in the repo. The demo seed is fictional ("Alpine snow cover downscaling demo").
