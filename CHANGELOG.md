# Changelog

Cairn uses [semantic versioning](https://semver.org): `MAJOR.MINOR.PATCH`.

- **PATCH** (0.1.0 → 0.1.1): bug fixes only, no new features, no database migration.
- **MINOR** (0.1.x → 0.2.0): new features, or a database migration (add-only).
- **MAJOR**: a breaking change for users, agents or the project folder format. Before 1.0.0, breaking
  changes may also come in a MINOR release; they are listed under "Breaking" below.

Each release is a git tag `vX.Y.Z` on the commit that is deployed. How to make one: see
[docs/DEPLOY.md](docs/DEPLOY.md#releases-and-versions).

## [Unreleased]

## [0.2.0] - 2026-11-25

### Added
- **Handover.** Remove (or Leave) in Settings › Members and sharing lists the person's open work:
  tasks, data issues, ideas, running steps, datasets, results not checked yet, agent tokens.
  Pick a member and hand it all over in one step; a "Handover: A to B" doc lists every item.
  Steps, datasets and results keep their author; agent tokens stop working in this project.
  Twins: MCP `handover` (read only, toolset `meetings`), `cairn handover PERSON [--to OTHER
  --remove --stop-steps]`, REST `GET/POST /members/{user}/handover`.
- **Export with history.** "Download with history" in Settings › Advanced, or
  `cairn export --history -o FILE.zip`: the project folder, its git history as a bundle,
  `tables/runs.csv`, `tables/results.csv`, `papers.bib` and a README with the restore steps.
  Also `cairn export` for the plain .zip.
- **Notebook client** `cairn-client` (`clients/python/`, Python 3.9+, only `httpx`):
  `with cairn.run(...) as r: r.log(...); r.save(...)` and the `%%cairn_run` cell magic. Same
  records and same offline outbox as `cairn run`. See docs/notebook.md and
  `examples/notebook_quickstart.ipynb`; tests with `make test-client`.
- **New here?** A short primer (Start here, key decisions, data in use, best run per group, open
  issues, the last 7 days; at most 20 lines) for a person or agent new to a project: a card on
  Home, `briefing(primer=true)` (added on the first session by itself), `cairn brief --primer`,
  REST `briefing?detail=primer`.
- **One alert per run group.** Failed and lost runs of one group fold into one bell item with the
  reasons ("12 failed: OOM 9, killed 3"), and "sweep finished" when the last run ends. The
  e-mail uses the same text. MCP `get_notifications` items have `group`.
- **Search filters** next to words: `type: by: agent: is: since: until: on:` (for example
  `type:run by:me is:open since:7d`). The same parser for the web box, MCP `search` and
  `cairn search`. A bad filter says why.
- **E-mail set-up.** Port 465 (TLS) next to 587 (STARTTLS), a From with a name
  (`Cairn <noreply@…>`), Reply-To from `CAIRN_ADMIN_EMAIL`, clear SMTP errors (never the
  password). `python -m cairn.manage test-mail you@example.org` sends a test e-mail. Steps for
  Brevo in docs/DEPLOY.md (1.8).

### Changed
- The sidebar footer entry "Agents" is now **Agents & tokens**, with its name shown: sessions,
  agents, "Your tokens for this project", rules for agents and **New personal token**. The
  account menu entry "My agents" is now **Agents and tokens (all projects)**. Messages that point
  to a personal token say "in the project: Agents & tokens → New personal token".
- REST `DELETE /api/projects/{slug}/members/{user}` answers 409 when the person has open work.
  Hand it over first, or pass `?handover_to=<member>` or `?handover=skip`.
- `cairn use` and `cairn whoami` warn when `CAIRN_PROJECT`, `CAIRN_URL` or `CAIRN_TOKEN` is set
  and differs from the config file (the variable wins). A token is never printed.
- `cairn search` takes words and filters as arguments (`cairn search snow type:run`).
- `/api/health` also says whether e-mail is set up (`"smtp": {"configured", "security"}`),
  never the host, login or password. E-mail is not part of `checks`, so a mail problem never
  makes the server unhealthy.

### Fixed
- An invite waits at most 15 s in total for a slow mail server; the invite link is shown either
  way. Invites now use the same mail code as the other e-mails (port 465, From with a name,
  clear errors). Every e-mail has Date and Message-ID headers.
- The link picker (when you link items) shows the hint for an incomplete search filter
  ("`agent:` needs a value…") instead of "Search failed".

### Upgrade notes
- **No database migration** in this release: the new facts live in existing fields, in the
  event log of the project folder (`<type>.handed_over`, `member.handed_over`), or are computed
  when read. `alembic upgrade head` changes nothing; a vault rebuild keeps the handovers.
- Scripts that remove members through the REST API must handle the new 409 (see Changed).
- E-mail: check the `CAIRN_SMTP_*` values and run `manage test-mail` once after the upgrade.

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

[Unreleased]: https://github.com/salmanmohebi/cairn/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/salmanmohebi/cairn/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/salmanmohebi/cairn/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/salmanmohebi/cairn/releases/tag/v0.1.0
