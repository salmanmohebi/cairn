# Changelog

Cairn uses [semantic versioning](https://semver.org): `MAJOR.MINOR.PATCH`.

- **PATCH** (0.1.0 → 0.1.1): bug fixes only, no new features, no database migration.
- **MINOR** (0.1.x → 0.2.0): new features, or a database migration (add-only).
- **MAJOR**: a breaking change for users, agents or the project folder format. Before 1.0.0, breaking
  changes may also come in a MINOR release; they are listed under "Breaking" below.

Each release is a git tag `vX.Y.Z` on the commit that is deployed. How to make one: see
[docs/DEPLOY.md](docs/DEPLOY.md#releases-and-versions).

## [Unreleased]

## [0.1.1] - 2026-11-25

### Fixed
- Project Agents page: a "New personal token" button next to "Connect your agent" (also in the
  empty state). It opens the token form with "Used by: Me" and the project already chosen. Before,
  this page only made agent tokens; a personal token was only on My agents. Members only.
- Token form: a short hint under "Used by" says the difference. A personal token acts as you
  (scripts, the `cairn` CLI, seeding a project); an agent token is for an AI agent, shows as
  "<agent> (for you)" and has agent limits.
- Clearer 403 messages for agent tokens on actions only a person may do (change the rules for
  agents, manage agents or tokens, record an accepted decision with a "log work" agent token).
  They now say "Agent tokens cannot …" and how to make a personal token (My agents → API tokens →
  New token → Used by: Me). The rules did not change.

## [0.1.0] - 2026-11-25

First tagged release. Deployed to cairnlab.dev (commit `3813ab1`).

### For people (web)
- One design with a per-person switch: Lite (8 rows: Home, Ideas, Tasks, Meetings, Decisions, Data,
  Experiments, Docs) and Full (adds Literature, Submissions, Log, Code). Comments in the margin.
- Home: Doing now (people and agents), To approve (agent proposals), Where we stand (data → key runs →
  results), Loose ends.
- Trust chip on results ("Checked by X" / "Needs a new check" with the reason); a check pins the
  version it approved; result outcome positive / negative / inconclusive.
- Experiments: find runs with one query syntax (`val_rmse<0.3 lr<0.01`), compare 2-8 runs with a
  baseline and deltas, seeds folded into mean ± std, CSV export and import, reruns as evidence
  ("newer run available", reproduction verdict).
- Connections on every item page (List | Graph): How we got here, What does this break, For and
  against, Nearby; stance on evidence (supports / opposes / informs); suspect marks that spread from
  data issues, retracted results and changed data.
- Meetings with follow-ups; live numbers from results and runs in docs.

### For agents (MCP and CLI)
- `cairn agent setup` for Claude Code, Codex and Cursor: token, MCP entry and hooks in one command.
- MCP toolsets (`/mcp?tools=core`, 22 tools); session cards with wrap-up and handoff;
  `check_my_session`; `trace` and `gaps`.

### For the terminal and the cluster
- `cairn run`: records the run (commit, diff, data versions, settings, metrics, output tail);
  offline outbox and `cairn sync`; Slurm arrays and requeue; W&B links; run files with sha256.
- Tested on a real Slurm cluster: a run stopped by Slurm (requeue, scancel, time limit) always leaves
  a record; early kills keep metrics and output; lost runs get the right duration.
- Daily commands: `note`, `task`, `result`, `decide`, `step start/finish`, `search`, `open`;
  `cairn numbers` (numbers.tex) and BibTeX / CSL-JSON import.

### Project folder
- Markdown + git folder stays the source of truth (Obsidian-friendly, typed front-matter links,
  `.obsidian/graph.json` colour groups); secrets are blocked from git and push.

### Quality
- 1,453 tests (`make test`), end-to-end suite `make e2e` (54-scenario checklist in
  [docs/CHECKLIST.md](docs/CHECKLIST.md): 53 pass, 1 partial).

### Known limits
- Two agent windows with one token share one session card in Cursor, and in Codex without
  `CAIRN_WINDOW`.
- Agent token files from before `cairn agent setup` 0.1.0 are not read: run `cairn agent setup` again.

[Unreleased]: https://github.com/salmanmohebi/cairn/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/salmanmohebi/cairn/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/salmanmohebi/cairn/releases/tag/v0.1.0
