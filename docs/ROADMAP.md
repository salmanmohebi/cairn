# Roadmap

What Cairn does not do yet. The data model (append-only events; string ids; metadata only;
project folders of plain Markdown files) is built so that none of these needs a rewrite.

Every new item must serve one of: **done** (an honest record), **doing** (what people and agents
work on now), or **the chain data -> runs -> results**, and must work the same for people (web
app) and agents (MCP, CLI). The rules of the research plan (2026-11-24) still hold: no new sidebar
rows or modes; one computed trust signal and no configuration screens; every UI feature has an
MCP or CLI twin and shows in `briefing`; only record-changing agent proposals wait for a person;
bring the record to the person quietly (no project digest); new data also lands in the plain
files; Undo over "Are you sure?". The removed parts (story and chapters, map, number dashboards,
digest page, boards, decks, reactions, presence, calendar, two layouts) do not come back.

## Night build (2026-11-24): done

Functionality first, from the functional plan (top 10). **Offline-safe CLI**: when Cairn cannot be
reached, `cairn run` and the other CLI writes go to a local outbox (one JSON file per call) and
`cairn sync` sends them later without doubles (`--status`, `--watch`, `--dry-run`). **`cairn run`
for sweeps**: settings read from the command (argparse and Hydra), the group from the Slurm array,
a requeued job joins its run, the W&B / MLflow link is found in the output, the same-run check uses
settings and seed, and "Lost?" comes 30 minutes after the last heartbeat. **Find runs**: one query
(`lr<0.01 val_rmse<0.2 data:era5@v3 by:lena since:7d`) for the web runs box, `cairn runs`, MCP
`find_runs` and `GET /runs?where=`; varying settings as columns; CSV out and `cairn import runs`
in. **Run files**: download-only types (csv, json, txt, log, md, yaml, ipynb, parquet, html,
jsonl.gz), `cairn run --save`, a one-time upload URL for agents (`get_upload_url`), `![[run:ID#file:fig.png]]`
in docs. **Reruns as evidence**: `rerun_of` (redo / reproduce), the rerun plan after a fix
(`cairn rerun --affected-by issue:7`, Slurm array snippet), "Newer run available" with "Use the
new runs", reproduction verdicts and `cairn rerun ID --exec`. **Agents**: MCP toolsets
(`/mcp?tools=core`, 22 tools), `cairn agent setup` with hooks (session start briefing, Stop, pre-compact,
session end), REST briefing / wrap-up / session check, one session per window, `check_my_session`
and a structured wrap-up with handoff, an automatic note when a session ends without one. **CLI daily
verbs**: `note`, `search`, `task`, `result add`, `decide`, `step start/finish`, `open`, `brief`,
`wrap-up`. **Paper loop**: `numbers.tex` / `numbers.json` from live numbers (`cairn numbers`,
`get_numbers`, "Download numbers.tex") and a BibTeX / CSL-JSON import that keeps citekeys.

Open after the night build (the ranked Later list is below):
- The automatic session note is written lazily, on the next agent write in the project (no
  background job); the session binding of `briefing(session=...)` lives in memory (lost on
  restart, not shared between workers).
- Two windows with one token: an MCP call without its own session key joins the window that
  called `briefing` last.
- The Codex and Cursor hook files follow their docs but were not tested against the real clients.
- On the result page the "newer run available" sentence shows twice (trust line and the line with
  "Use the new runs").

End-to-end status: the 54 "must work" scenarios of the plan and their status are in
[CHECKLIST.md](CHECKLIST.md); `make e2e` runs the scripted checks against a real server.

## Release 0.2.0: done

Six items of the Later list below (1, 2, 3, 4, 5, 7), plus one page for agents and tokens. No
database migration.

- **Agents & tokens**: the sidebar footer entry "Agents" is now **Agents & tokens** (sessions,
  agents, your tokens for this project, rules for agents, **New personal token**); the account
  menu has **Agents and tokens (all projects)**. `cairn use` and `cairn whoami` warn when
  `CAIRN_PROJECT`, `CAIRN_URL` or `CAIRN_TOKEN` differs from the config file.
- **Handover** (item 1): Remove / Leave in Members and sharing opens a drawer with the open work
  and hands it to another member in one step, with a "Handover" doc; the REST remove answers 409
  while the person has open work (`?handover=skip`). MCP `handover` (read only), `cairn handover`.
- **Notebook client** (item 2): `cairn-client` in `clients/python/` (Python 3.9+, `httpx`):
  `with cairn.run(...) as r`, `%%cairn_run`, the same outbox format as the CLI (a copy, checked by
  a test; the outbox did not move out of the main package). See [notebook.md](notebook.md).
- **Export with history** (item 3): "Download with history", `cairn export --history`.
- **Newcomer primer** (item 4): "New here?" card on Home, `briefing(primer=...)`,
  `cairn brief --primer`. Not done: "Pin for newcomers" (P1) and `pin_new: true`.
- **One bell item per run group** (item 5): failed and lost runs of a group fold into one
  notification with the reasons, plus "sweep finished"; the e-mail uses the same text.
- **Search filters** (item 7): `type: by: agent: is: since: until: on:` in the web box, MCP
  `search` and `cairn search`.
- Also: SMTP set-up for Brevo and `python -m cairn.manage test-mail` ([DEPLOY.md](DEPLOY.md)).

## Later (functional plan 2026-11-24, section 5)

Ranked. Items 1, 2, 3, 4, 5 and 7 are done in 0.2.0 (see above); the rest is not built.

1. ~~**Hand over wired into member removal**~~ (done in 0.2.0).
2. ~~**Thin Python client and notebook magic**~~ (done in 0.2.0; the outbox is copied, not
   moved).
3. ~~**Export with history and tables**~~ (done in 0.2.0).
4. ~~**First-session primer** for new agents and people~~ (done in 0.2.0; "Pin for newcomers"
   is still open).
5. ~~**One bell item per run group**~~ (done in 0.2.0).
6. **Review-ready session answer**: `get_session(format=review)`, `cairn review`.
7. ~~**Search qualifiers**~~ (done in 0.2.0).
8. **Data versions from DVC, git-lfs and Hugging Face** (`detect_version`, `cairn check --hash`).
9. **Write lint and burst guard** in create answers (hints, no blocking).
10. **`cairn submit` for queued Slurm jobs** (planned runs per array task, `sacct` check).
11. **Commit trailers** that link code to sessions and steps (`Cairn-Session:`, `Fixes issue:N`).
12. **`log_batch`** for agent sweeps (at most 100 items per call).
13. **`start_step` pitfalls**: negative results and declined ideas on the same inputs in the answer.
14. **Move-in kit**: `cairn import docs <folder>`, a fuller W&B import.
15. **Hook session trail** (opt-in compact command / test / commit trail on the session).
16. **Redacted agent transcript** on the session card (opt-in; privacy review first).
17. **Device-flow login** for the CLI (browser approval with a one-time code).
18. **Read-only Zotero group pull** (Web API v3, per-user key).
19. **Work queue for agents** (`next_task`, @agent mentions picked up in the briefing).
20. **Push `numbers.tex`** to the submission's Overleaf / GitHub repo.

Also open: an XLSX runs table import (save as CSV first today).

## Pro round (2026-11-24): done

Compare 2-8 runs (seeds folded, baselines, copy as Markdown / LaTeX / CSV); runs you can rerun
(uncommitted changes, output tail, killed and "Lost?" runs, `cairn rerun`, `get_rerun`); the data
version pinned at use ("Data changed since this run"); negative and inconclusive results; checks
that pin the version they approved, one trust chip, Amend with a reason, the number check; an
Inbox with Done / Snooze / Save and an optional e-mail of your own unread items; failed and lost
runs in the bell; meeting follow-ups ("Open from last time", "Since last time"); "Since your last
visit"; "Missing: ..." (record health) and tidy-up items; the example project and a first-week
list; keys and Undo toasts; a reply marked as the answer; "Has this been tried?" and the same-run
warning; To approve (agent proposals with Accept / Decline); live numbers in docs with "Freeze
numbers"; agent work sessions with "Mark reviewed"; a draft AI-use statement (Markdown and
CITATION.cff); task agent states ("Agent working", "Waiting for Lena").

## Connections round (2026-11-24): done

From the graph design (Phase 1 and part of Phase 2). One **Connections** panel on every item page,
in Lite and Full, inside the links panel as a List | Graph switch (no new page, tab or sidebar
row). Four fixed questions chosen by the item type: "How we got here" (what a result, decision,
doc or run rests on), "What depends on this" (data, steps, issues: "What does this break?"),
"For and against" (results that support, contradict or inform an idea or question) and
"Nearby". A fixed compass layout (never force-directed), 6 colour families, status rings,
clusters for 5 or more siblings, at most 40 boxes, a full-screen view, the graph loaded lazily.
Agent links are dashed until a person confirms them. Entry points: "How do we know this?" on the
trust chip, "What does this break?" on issues, "Connections of ..." in the palette.

Also done: a **stance** on evidence links (supports, opposes, informs; from the result's outcome
unless a person sets it; `supports:` / `opposes:` / `informs:` keys in the files); **suspect**
spread ("Needs a new check" with the cause) from open issues, retracted results, superseded
decisions, deprecated or changed data; **Loose ends** on Home (8 fixed rules, one action and
Ignore per row); `.obsidian/graph.json` colour groups when a folder has none, so Obsidian's graph
view is the global brain map. Agent twins: `trace` (`impact` is its down form), `set_stance`,
`gaps`, a `health` line in `get_entity`, `loose_ends` in `briefing`; CLI `cairn trace`,
`cairn gaps`. The example project shows each of them.

### Connections: later (Phase 3, only if Phase 1-2 are used)

Check after 4 pilot weeks whether people open the panel each week; if not, keep only List.

- Full-screen "explore from here": expand on click, pin.
- An "as of" date filter ("what did we believe at the March meeting?"): links by `created_at`,
  statuses from the event log. No animated replay.
- `path(from, to)` and `neighbors` MCP tools, only if agents ask for them.
- Agent-proposed links that wait for a person (one-click accept), and unlinked-mention
  suggestions.
- An idea map (similar ideas, duplicates) as a mode inside the Ideas page.
- From the design's other ideas: a lineage diff in Compare ("where do the traces of run A and B
  split?"), an experiment tree of runs, an "agent work nobody checked" lens, an ideas x
  datasets evidence matrix, a provenance export (RO-Crate) of one result.

Not coming back: an in-app global map (`/graph` and `/map` redirect to Home), force layouts,
3D or animated graphs, filter panels or graph query languages, colours for all 28 types.

## Not done from the research plan yet (next)

These were in the plan's must-have, polish and differentiator lists, but not built in the pro
round. Highest value first:

- **M9 Named milestones**: Home "…" › "Mark a milestone…" (a git tag of the project folder plus
  the commits of linked repos, dataset versions and best runs); made automatically when a
  submission is submitted; Docs › History "Milestones", "Compare with now", "Download this
  version (.zip)".
- **D4 Plan first, then compare**: `cairn run --expect "test_rmse < 0.80"` (also a run-form field
  and an MCP parameter), "Expected vs Observed"; "Freeze plan" on an idea; deviations
  (`add_deviation`); work without a plan labelled "Exploratory".
- **M10 Hand over and wrap up**: the hand over part is done in 0.2.0 (Remove / Leave in Members
  and sharing). Still open: Home "…" › "Wrap up project…" (final milestone, export, archive).
- **M8 repeating meetings** ("every Tuesday"; the next notes are made the day before). Follow-ups
  are done.
- **P10 Open exports**: "Export as .eln (RO-Crate)" next to the .zip, and "Download result with
  its evidence".
- **P7 Quick capture from the CLI**: turn a step into a result or decision from its "…" menu
  (`cairn note "…"` is done in the night build).
- **Smaller parts**: "Pin for newcomers" for decisions and datasets (P1); "1 of 3 seeds" on a
  result that cites one seed (P8); "Duplicate of…" on To approve rows (D1); the guided create forms for results (metric, split, seeds, baseline) beyond
  the evidence hint (P4); a `used` relation next to `derived_from`, so that reading data is not
  counted as lineage (M4).

## Later (from the research plan: good, but too big or not urgent now)

- Undo a whole agent session (compensating events + git revert + a dependency warning). (L)
- Publish a milestone or result to Zenodo with a DOI, after a leak check. (L)
- Anonymous share link for double-blind review (hide names and team comments, scan for names). (M)
- Outgoing chat webhooks (Slack / Mattermost / Teams), link previews, "Save to Cairn". (M)
- Reply to a notification by e-mail (needs an inbound address). (M)
- Cross-project "My work" at `/me` (from the avatar menu, not a sidebar row). (M)
- `ask_person` with MCP elicitation, on top of the task agent states. (M)
- @mention an agent in a comment, picked up in its next briefing. (S)
- Scheduled check-ins with a health word, drafted by the agent. (M; only if teams ask, because
  it is close to the removed digest)
- Versioned protocols that runs cite by version. (M)
- Paper figure map: figure → result → run → commit and data. (M, Full only)
- Institutional login (SWITCH edu-ID / SAML / OIDC, GitHub). (M)
- Importers for MLflow, DVC and Trackio. (M)
- Figures with the same name side by side in Compare. (M)
- Prior-work block with a novelty verdict on ideas. (S)
- Model card and datasheet doc templates pre-filled from links. (S)
- Trusted RFC 3161 timestamps on frozen plans and milestones, off by default. (S)

Rejected in the plan (do not build): a W&B-style chart workspace, a separate triage page,
approval for every agent step or a matrix of review switches, a hard freeze of checked pages, a
project-wide e-mail digest or weekly summary page, a hill-chart stage, saved replies, a rotating
reviewer, configurable check rules or a form builder, counters and scores, a separate Model
entity, and anything from the removed list.

## Open findings after the pro round (2026-11-24)

- Dataset page: the margin comment column still sets the height of its section, so a short
  description next to a tall comment card leaves an empty gap. Changing this needs
  `DocumentView` layout work and could make cards overlap the next sections.
- Meeting "Since last time": the generated links still show as wiki-link chips, because Markdown
  wikilinks render as chips everywhere in the app. The follow-up notes still end with the empty
  template placeholders (`- [ ] Name: what to do`) on purpose, as places to write. Dates and the
  repeated own decision are fixed.
- The demo bar chart PNG still has legend squares without text (the stdlib PNG writer has no
  font); the caption explains the colors.
- `briefing.your_last_session` / `since_your_last_session`: a `cairn check` run with the agent
  token still counts as the agent's last action. CLI calls now join the agent's session, so the
  session part is consistent.
- `cairn run --seed/--config` skips the "same run exists" check, because that check knows only
  the command.
- Not done (low value or uncertain): the Inbox "Needs you" count vs rows mismatch, the guest
  Experiments page 404s, the "someone (in a file)" actor after a vault rebuild, the
  `cairn run | head` lost-metrics idea, the page title left-edge jump between page types, fewer
  boxes on the Submission, Idea, Locations and Sharing pages, the Compare page column layout at
  390 px, and the run page inline property rows.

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
- **Slack / Mattermost notifications.** Today: in-app notifications (the bell and the Inbox)
  and an optional personal e-mail of your own unread items.
- **Zotero sync** of the literature list.
- **End-to-end encryption** of project content.
- **DOI / Zenodo snapshot** of a project or a result, and **RO-Crate export** (datasets, runs,
  steps and their links as a research object). Today: download the project folder as .zip
  (see "Not done from the research plan yet", P10).
- **Launching compute** (Slurm jobs, cloud runs) from Cairn. Today Cairn records work that runs
  elsewhere (`cairn run`, MCP `start_step` / `finish_step`).

## File format (SPEC-V2 S.5): done in the final round

The frozen file format is in place (docs/VAULT.md), with `cairn vault migrate-format` for older
folders. Left over: there is no `vault_conflicts` table (conflicts are files in
`.cairn/conflicts/`; the background pull runs every `CAIRN_VAULT_PULL_MINUTES`), and front matter
with small YAML anchors is still read (alias bombs and front matter over 64 KB are refused).

## Known gaps after v2

Project folders
- After `cairn vault export` into an empty folder and a rebuild into a new database, review points
  lose who made them and when, and links, votes, reactions and memberships get new row ids (their
  content stays). A person's own extra keys exist only in the file, so an export into an empty
  folder (not the normal case) does not have them.
- The demo writes its step files before it moves the dates back, so demo step files are named
  after the day the demo was made, not the `created:` date.

Imports and demo
- Imported v1 items (meetings, issues) carry the import date when the source had none, so the
  Log can place an old issue in the month of the import. Meetings without a title show as
  "Meeting <date>".
- A project seeded by an older Cairn demo has no submission, share link or repo record until
  someone adds them (or the demo is seeded again). Its story, board and deck files stay under
  All files.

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

Search and activity
- Home "What changed" and the Log are ordered by when something was logged. A step logged today
  for work done last month appears as new; ordering steps by `started_at`, or a "logged later"
  marker, would read better.
- Votes are still one row each in the Log.

Data and lineage
- Impact treats every step input as lineage, so a step that only read a run (a check) shows up in
  "what does this bug break?". Steps need a "used" relation besides "derived from". (The data
  version a run or step used is pinned since the pro round, in `data_used`.)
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

- **Data versions, the rest**: the version at use is pinned since the pro round (`data_used`,
  "Data changed since this run"). Still open: a `used` relation that is not lineage; impact
  skips items after the fix; opt-in `cairn check --hash`.
- **Issue postmortem fields** (root cause, how found, prevention, introduced_by), declarative data
  checks in `cairn.yaml`, and a "Gotchas" tab on datasets.
- **Review requests** for any item (a generic table, "Request review", "My reviews"), and a
  cross-project **My work** page.
- **Agent extras**: undo of an agent session (compensating events), a `check_inputs` tool, and
  agent attribution for edits made in files (commit trailer `Cairn-Agent:`). Done in the pro
  round: `wrap_up_session` notes, `get_rerun`, and the session cards on the Agents page (the
  review view). Done in the night build: toolsets (`/mcp?tools=core`), the upload URL for
  figures, `cairn agent setup` and the Claude Code plugin.
- Sign-up **approval mode**, e-mail verification, an admin page (users, background jobs),
  report content / block user, locking a discussion.
- A session list per device; e-mails before API tokens expire.

Research features:
- Figure provenance (attachment → run, commit, script, data); a paper kit (Data, Methods, Setup
  and Compute drafts); a reproducibility checklist per submission (NeurIPS/ICML item lists as
  data files); a submission snapshot (vault tag + repo commits, see M9); contributors with
  ORCID. (Seeds folded with mean ± std, and a draft AI-use statement with CRediT roles and
  CITATION.cff, are done.)
- RO-Crate / PROV-O in export.zip; a "Publish an open version" flow (leak check → clean repo →
  Zenodo DOI); dataset cards with Croissant / Datasheets fields; ADR fields on decisions
  (consequences, deciders, evidence, revisit_when); lessons and dead ends; model cards; a
  prediction log for runs (see D4). Negative results ("Did not work") are done.
- A paper watcher that links new papers to open ideas, citation alerts, reading state per person.
- Research templates (DMP, datasheet, model card, experiment report, postmortem); W&B import of
  code and environment fields; MLflow, DVC and Hugging Face importers; trusted timestamps
  (RFC 3161).

Integrations and platform:
- Outgoing webhooks (Slack / Mattermost / Matrix, HMAC); a PWA with share target and a capture
  inbox; meeting mode (append-only bullets); groups above projects (D8); per-project module
  switches and per-user sidebar hiding (D21); a curated public project page; routines (scheduled
  agent jobs picked up over MCP); MCP OAuth 2.1 (D9). (Agent proposals that wait in the Inbox,
  "To approve", are done.)
- Postgres with a psycopg extra and CI on Postgres (D3); a shared SSE fan-out; an actor cache per
  request (fewer queries); virtual lists for long lists (Ideas, All steps); a floating "+ New" on
  phones; Yjs co-editing later, with the file as the snapshot (D7); a GitHub push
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

Interface
- Docs and meetings do not use the new properties panel yet (results and runs use it since
  Cairn Lite; tasks, decisions, ideas, issues, datasets, discussions, papers, submissions and
  steps did already).
- The bell menu shows the project slug, not its name (the Inbox shows the name).
- The Inbox tabs (Needs you / To approve / Everything else / Saved / Done) still use underline
  tabs, not the `Segmented` control of the list pages.

## Ideas and open findings from the last review (2026-11-19)

Fixed in the last round: a difference instead of a % change for signed metrics such as a bias,
group tables that keep the chosen variable first and skip `*_baseline` reference values, `a/b`
time ranges on dataset cards, `migrate-format` adding `.gitattributes` and `.obsidian/`, handles
in `request_check`, "compared to" for a baseline picked automatically, backup tables without empty
rows, the auto-push text in Settings, the drawer focus trap, axe fixes (roles, keyboard-scrollable
code blocks, contrast), draft and "won't address" labels in the rebuttal export, figure captions
in share views, "someone (in a file)" for items made by hand, the Reproduce card using steps
linked by `produced_by`, the Mark fixed dialog showing the fix already linked, "Report an issue"
in the dataset header, duplicate YAML keys refused with both lines, and a hint for values with
`: ` that need quotes.

Still open (small):
- Links Cairn writes in v1 form (`[[pointer:<id>]]`, `[[issue:5]]` in generated text) do not
  resolve in Obsidian. Write a readable pointer form, and offer "convert v1 links" in
  `migrate-format`.
- Discussion files keep `last_activity:` (a churn field, S.5.11) and a `posts:` list that
  repeats the body; tasks keep `position:`. Drop or move machine-only keys to the end.
- Link notes are written inside the wikilink value (`"[[x]] discussion about"`); keep notes in
  a separate key.
- Cairn moves a key a person added in their own place on the next write (new keys are not kept
  in place), and YAML error lines can point past the real error (a broken quote). A bad date
  (`due: 2026-13-45`) gives no key name or line and refuses the whole file. The `project.md`
  role warning names the `members:` line.
- Changing `timezone:` in `project.md` rewrites front-matter times but not the readable times in
  bodies, new comment lines use UTC, and the commit message does not say so. No UI sets the
  project time zone.
- Git messages: a hand rename reads as "Edited", a change in the 30 s quiet window becomes two
  commits with the same message, "Refresh from data" reads as "Edited the file", hand edits do
  not say what changed.
- `status.md`: an unresolved pin or a misspelled key is ignored without a problem.
- After a rename, the comment file's `target:` keeps the old name until the next full write.
- The "copy of a file" health note stays after it is resolved; numbers of deleted items are
  given again.
- Readability of some files: `## Raw minutes` repeats the note, empty keys on submissions, file
  names cut mid-word, hand-made files get `id:` before `number:`.
- MCP: unknown arguments are dropped without a hint (`what=` for `title=`), "did you mean"
  suggests ids instead of slugs, a step that fixes issue #1 is warned about issue #1, `impact`
  answers are large, and a first-session `briefing` lists everything since the start.
- Navigation: the project name shows three times on Home.
- The sidebar project name can run under the header icon at 1280 px, and the sidebar
  background stops at the window height on long pages. Header buttons squeeze long titles on
  result and issue pages.
- "Where we stand" rounds 0.9996 to "1" in some places.

Ideas:
- Require "checked" before "published" or before sharing outside the team (an optional project
  rule; the trust chip itself is done).
- Serve each project folder as a git remote from Cairn (smart HTTP with Cairn tokens), so
  `git clone` and the Obsidian Git plugin work without GitHub.
- Two-way link between meeting action items and tasks (checkbox and task status in sync).
- Smaller MCP tool sets per scope (`/mcp?tools=log`, about 15 tools).
- Type-aware labels in `status.md` (`issue #5`, `discussion #5`, `D11`) instead of `#5`.
- Share links: "show team comments" off by default for people outside the team.
- Notify a result's author (and the person behind an agent) when it is checked or needs a new
  check.
- The invite "link ready" dialog should show role, e-mail and end date next to the link.
- Conflict copies in a visible `conflicts/` folder (Obsidian hides `.cairn/`), relation keys as
  `multitext` in `.obsidian/types.json`, and the changed keys in `edited_in_file` events.

## One design: removed parts (2026-11-24)

Lite and Full now share one page design; Full only adds 4 sidebar rows (Literature, Submissions,
Log, Code). These parts were removed because they repeated a core page or a team did not use
them every week. Their files and DB rows are kept (docs/VAULT.md, "Files of removed parts"), so
no data is lost. They are not planned to come back: the research plan (2026-11-24) found no
evidence strong enough, and live numbers in docs cover the real need behind decks and
dashboards.

- Story (path, map, numbers): the links and `part_of` relations are still there.
- Status page and presentations: Home "Where we stand" uses the same data. Decks are plain Marp
  files that open in VS Code or Obsidian.
- Brainstorm boards (Obsidian Canvas files), the weekly digest e-mail, the literature radar,
  reactions, presence, annotations and calendar (`.ics`) feeds.
- The Log has two filters (time range and who). The old filters (stage, kind, "what did not
  work", reactions) are gone; failed steps are listed under Experiments › All steps.

Left open:
- Tasks has no "Assigned to me" filter (only search). It can still be set by URL
  (`?assignee=me`).
- The Decision edit form still shows raw `[[wikilink]]` text, with no hint.
- The reproduce checklist (opened with Show) still uses red X icons for the missing checks; a
  neutral "missing" mark would be calmer.
- Literature has no "Suggest a paper" form for people any more: people add papers, and agents
  suggest them (`add_paper(suggest=true)`). Rejected suggestions have no list in the app; the
  rows stay in the DB.

Minor findings left open after the one-design build (2026-11-24):
- Dataset page at 1280 px: the empty gap under a short description (still open, see "Open
  findings after the pro round").
- The mode switch is called "Cairn Lite", and the note on Full pages says "Turn off Cairn Lite
  in the sidebar…", so getting Full means turning something off (a double negative). The
  collapsed rail shows the word "Lite" or "Full". A "Lite | Full" control would be clearer; this
  is the owner's decision.
- In Lite, the Code pages mark Settings as the active row while the breadcrumb says "Code"
  (the `liteRow` mapping of the plan).
- All runs still uses a table with checkboxes for compare, a Filter button and a sort. Only its
  width matches the other list pages.
- The question page keeps "Close without summary" in the "…" menu next to Resolve, because it
  is a different action (no summary).
- Search: a task snippet can still show a raw link target (`0001-cloudy-pixels-…`). This was
  there before.
