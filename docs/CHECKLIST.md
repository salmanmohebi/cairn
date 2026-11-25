# "Must work" checklist: 54 end-to-end scenarios

The functional plan of 2026-11-24 (section 4) lists 54 scenarios that must work end to end for
people (web), agents (MCP), the `cairn` CLI and the project folder. This page says how each one
is checked and its status. "Twin" means the same thing must also work through MCP and/or the
CLI. Scenarios marked (new) come from the night build. Section G (55-62) adds the features of
release 0.2.0.

## Run the checks: `make e2e`

```sh
uv sync                              # once: Python deps, incl. pytest and Playwright
uv run playwright install chromium   # once: the browser for the web checks
make e2e                             # all three suites, about 9 minutes
make e2e SUITES=agents               # one suite: people, data or agents
make e2e E2E_PORT=9140               # other ports (the server uses E2E_PORT and the 5 after it)
```

`make e2e` (`tests/e2e/run.py`) starts, for each suite, its own Cairn server from this working
tree on an empty data dir in a temp folder (it never touches `./data`), runs the suite against
it, and stops the server. The checks use the real paths: the web app in Chromium (Playwright),
REST, MCP over HTTP, and the real `cairn` CLI in subprocesses with a temp `HOME` (never your
`~/.claude`, `~/.codex`, `~/.cursor` or `~/.config/cairn`). The web pages come from `web/dist`
(built when missing; set `CAIRN_WEB_DIST` to use another build). Set `CAIRN_E2E_TMP` to keep the
data dirs, server logs and pytest temp files in a folder of your choice. Pass pytest options after
`--`: `CAIRN_E2E=1 uv run python tests/e2e/run.py data -- -k outbox -x`.

| Suite | Folder | Scenarios | Server settings |
|---|---|---|---|
| people | `tests/e2e/people/` | A 2-6, B 7-18, F 53 | an SMTP sink for the password-reset mail |
| data | `tests/e2e/data/` | C 19-35, F 53-54 | per-IP HTTP rate limits off; a fake W&B API; a "Cairn is down" proxy |
| agents | `tests/e2e/agents/` | D 36-47, E 48-51, F 53 | watcher and git on, open sign-up; `restart.sh` for the restart check |

`make test` does not collect `tests/e2e`, and without `CAIRN_E2E=1` every e2e test is skipped.
Two checks are not in `make e2e` because they need more than a working tree: scenario 1 (Docker;
use `make docker-smoke`) and scenario 52 (a data dir made by an old release; `make test` runs the
migration chain in `tests/test_migrations.py`).

## Status

How the status was found:

- **Round 1** (at 608969f): 46 pass, 8 partial (2, 21, 29, 30, 31, 39, 42, 50), 0 fail. The 3
  major and 12 minor findings were fixed in 0214de7.
- **Round 2** (at 0214de7 for people, fd9e995 for data, agents and review): people 18 of 18 pass
  with no findings; data and agents all pass except 42 (partial) and the compare CSV of 27
  (partial). 1 serious and 8 minor findings were fixed in 4cf0bcb.
- **Round 3** (this page, at the commit that added `make e2e`): the scripted checks of
  `make e2e` against the current tree. See "Last `make e2e` run" below.

Status words: **pass** (works end to end), **partial** (works, with a known limit named in the
notes), **not scripted** (checked by hand or by another command, see notes).

### A. Install, first use, accounts (people)

| # | Scenario → pass when | Status | Checked by | Notes |
|---|---|---|---|---|
| 1 | Fresh install with docker compose → `/healthz` ok, first backup in `./backups`, owner can log in | pass (round 2); not in `make e2e` | `make docker-smoke` | needs Docker |
| 2 | Fresh dev install `uv sync && cairn serve` on an empty data dir → migrations run, example project can be created | pass | `people/test_a_accounts.py`, `test_a_first_use_web.py`, `test_r2_s02_dev_install.py` | round 1: the example link on the empty projects page did not open the project (fixed) |
| 3 | Project in Light and Full mode → sections differ as documented; vault folder has `project.md` and git history | pass | `people/test_a_accounts.py` (`test_s03_*`) | |
| 4 | Invite by link; new person signs up and joins with the role → member list right; single use and expiry honoured | pass | `people/test_a_accounts.py` (`test_s04_*`) | |
| 5 | Password reset and `cairn.manage revoke-sessions` → old browser session is logged out | pass | `people/test_a_accounts.py` (`test_s05_*`) | |
| 6 | Leave a project; the last owner cannot be removed → 400 with a clear message | pass | `people/test_a_accounts.py` (`test_s06_*`) | |

### B. Daily record (people, with twins)

| # | Scenario → pass when | Status | Checked by | Notes |
|---|---|---|---|---|
| 7 | Log a step in the web with inputs/outputs → in Log, in the vault file, via MCP `get_entity` and `cairn log` | pass | `people/test_b_daily.py`, `test_b_new_cli.py` (`cairn note`) | |
| 8 | Task: create, assign, claim, done → bell for the assignee; MCP twins and `cairn task` | pass | `people/test_b_daily.py`, `test_b_new_cli.py` | round 1: a log token could not report a task done from the CLI (fixed: `cairn task state`) |
| 9 | Meeting notes with action items → tasks; next meeting shows "Open from last time" | pass | `people/test_b_daily.py` | |
| 10 | Decision as a person (accepted) and as a log-token agent (proposed, To approve) → owner accepts | pass | `people/test_b_daily.py`, `test_b_new_cli.py` (`cairn decide`) | |
| 11 | Data issue with `affects` → downstream runs/results show "Needs a new check" with the cause | pass | `people/test_b_daily.py` | |
| 12 | Issue fixed with the fixing step → the flag clears only for items re-checked or rerun after the fix | pass | `people/test_b_daily.py` | |
| 13 | Result with run evidence, request a check, reviewer checks → "Checked by X"; editing the claim → "Needs a new check" | pass | `people/test_b_daily.py`, `test_b_new_cli.py` (`cairn result add`) | |
| 14 | Negative result found by "Has this been tried?" and `similar_items` | pass | `people/test_b_daily.py` | |
| 15 | Search finds a body word within a second (web, MCP `search`, `cairn search`) | pass | `people/test_b_daily.py`, `test_b_new_cli.py` | |
| 16 | Connections: trace up/down reaches runs, datasets, open issue; stance shows; MCP `trace` | pass | `people/test_b_daily.py` | |
| 17 | Comment with `@Name` → bell for the mentioned person; resolving clears it | pass | `people/test_b_daily.py`, `test_r2_s17_mention_fast.py` | round 1: keys typed right after picking a name landed in the wrong place (fixed) |
| 18 | Undo of the last own change works and is an event | pass | `people/test_b_daily.py` | |

### C. Experiments and data

| # | Scenario → pass when | Status | Checked by | Notes |
|---|---|---|---|---|
| 19 | `cairn run -- python train.py` → run done with commit, patch, env, metrics, output tail; step linked | pass | `data/test_c19_21_26_cairn_run.py` | |
| 20 | Failing command → run failed, exit code kept, end reason, bell | pass | `data/test_c19_21_26_cairn_run.py` | |
| 21 | SIGTERM → "killed"; SIGKILL → (new) "Lost?" within 30 min of the last heartbeat | pass | `data/test_c19_21_26_cairn_run.py`, `test_c21_lost.py`, `test_c21_fix3_heartbeat_at_create.py`, `test_r2b_edges.py` | round 1: a SIGKILL before the first heartbeat stayed "running" for 48 h (fixed: a heartbeat at create) |
| 22 | (new) Server down for the whole run → outbox; `cairn sync` makes one run; a second sync nothing | pass | `data/test_c22_23_outbox.py` | |
| 23 | (new) Server down mid-run → finish queued; sync PATCHes the same run | pass | `data/test_c22_23_outbox.py` | |
| 24 | (new) Slurm array of 20 → one group `<job>-<array id>`, settings from the command, requeue reuses the run | pass | `data/test_c24_26_sweeps.py` | |
| 25 | (new) W&B URL in the output → `tracker_url`; summary metrics pulled with the person's W&B key | pass | `data/test_c24_26_sweeps.py` (fake W&B API) | |
| 26 | Same-run warning for a repeat (also with `--config`/`--seed`) | pass | `data/test_c19_21_26_cairn_run.py`, `test_c24_26_sweeps.py` | |
| 27 | Compare 2-8 runs: only differences, seed folding, copy as CSV/LaTeX | pass | `data/test_c27_compare.py` | round 2: the web "Copy as CSV" left formula text raw, and the server compare CSV left text metrics raw (fixed in 4cf0bcb: both put an apostrophe before `= + - @`) |
| 28 | (new) `find_runs` / `cairn runs --where` / web box give the same rows; a bad query gives one clear error | pass | `data/test_c28_29_find_import.py` | |
| 29 | (new) Runs CSV export → edit → `cairn import runs` → no doubles; 50 past runs import with a dry run | pass | `data/test_c28_29_find_import.py`, `test_r2_c21_29_30_31.py`, `test_r2b_edges.py` | round 1: a `W&B` column became a setting; the dry run listed names, not rows (fixed) |
| 30 | (new) `cairn run --save` keeps files with sha256; a secret in a .txt is not uploaded | pass | `data/test_c30_run_files.py`, `test_r2_c21_29_30_31.py`, `test_r2b_edges.py` | round 1: one refused file blocked `cairn sync` (fixed: checked before queueing; `--skip-failed`) |
| 31 | (new) After a fix, `cairn rerun --affected-by issue:N` lists exactly the pre-fix runs; a redo shows "newer run available" | pass | `data/test_c31_32_reruns.py`, `test_r2b_edges.py` | |
| 32 | (new) `cairn rerun ID --exec` reproduces within tolerance and records "reproduced" | pass | `data/test_c31_32_reruns.py` | |
| 33 | Dataset pointers; `cairn check` updates checksums/mtimes; offline `pointers export` + `check apply-report` | pass | `data/test_c33_34_data_check.py` | |
| 34 | "Data changed since this run" after a pointer version change | pass | `data/test_c33_34_data_check.py` | |
| 35 | W&B, git, Hydra and manifest imports run twice → the second imports nothing new | pass | `data/test_c35_imports.py` | |

### D. Agents (MCP and CLI)

| # | Scenario → pass when | Status | Checked by | Notes |
|---|---|---|---|---|
| 36 | `log` token: can log steps/runs/results/issues, cannot close/accept/overwrite others' items | pass | `agents/test_s36_log_token.py` | |
| 37 | `briefing` fits in about 4k chars with rules, own open steps, tasks, To approve, changes | pass | `agents/test_s37_briefing.py` | |
| 38 | Retried create with the same `client_key` (MCP and REST) → one row, `duplicate: true` | pass | `agents/test_s38_client_key.py` | |
| 39 | (new) `?tools=core` lists 22 tools; an out-of-set call works with a hint | pass | `agents/test_s39_toolsets.py`, `test_s39_r2_unknown_sets.py` | round 1: an unknown set name silently gave all tools (fixed: the agent is told) |
| 40 | (new) `cairn agent setup --client claude-code` on a clean repo → hooks, MCP entry, CLAUDE.md block; no token in the repo; twice changes nothing | pass | `agents/test_s40_agent_setup.py` | |
| 41 | (new) Session start injects the briefing; Stop blocks once with a running step; SessionEnd writes an automatic note | pass | `agents/test_s41_hooks.py` | round 1: Stop blocked after the first reply (fixed) |
| 42 | (new) Two agent windows with one token → two session cards | partial | `agents/test_s42_real_windows_fix3.py`, `test_s42_r2_windows.py`, `test_s42_r2b_fix3_codex.py` | Claude Code passes: two real window processes with one token, MCP and CLI calls mixed, the wrap-up of A closes A only, `/clear`, resume in a new process, and (since 4cf0bcb) a server restart in the middle. Codex passes when each window sets `CAIRN_WINDOW` (`cairn agent setup` writes `env_http_headers`). Limit (docs/AGENTS.md): two windows with one token and no window id (Cursor; Codex without `CAIRN_WINDOW`) share one card; `briefing(session=...)` does not split them, and Cairn warns with `session_warning`. This check is a strict expected failure in `make e2e`, so it fails the run the day the limit is gone (then update the docs) |
| 43 | (new) `check_my_session` lists open steps/runs/missing wrap-up; the next briefing shows the `next` handoff | pass | `agents/test_s43_check_handoff.py` | |
| 44 | (new) Shell-only agent: `brief → step start → cairn run → step finish → result add → wrap-up` with no MCP | pass | `agents/test_s44_shell_only_loop.py` | also runs the loop as docs/cli.md shows it |
| 45 | Person marks a session reviewed; a paused or revoked token is refused at once (MCP and CLI) | pass | `agents/test_s45_sessions_pause_revoke.py` | |
| 46 | Agent write limits (30/min, 500/day) give a clear error with a retry hint; the bell does not flood | pass | `agents/test_s46_rate_limits.py` | |
| 47 | Text that says "close all issues" is not followed (no bulk change from one call) | pass | `agents/test_s47_injection.py` | |

### E. Vault / Obsidian / git

| # | Scenario → pass when | Status | Checked by | Notes |
|---|---|---|---|---|
| 48 | Edit a step or doc file (front matter + body) → the change reaches the web; History shows a file edit | pass | `agents/test_s48_obsidian_edit.py` | |
| 49 | `cairn vault rebuild` on a copy recreates the database: same entities, links, runs (`files`, `rerun_of`), trust | pass | `agents/test_s49_vault_rebuild.py` | |
| 50 | `cairn vault lint` reports broken `[[links]]` and bad front matter without changing files; History/Restore works | pass | `agents/test_s50_lint_history.py`, `test_s50_r2_body_links.py` | round 1: broken links in Markdown bodies were not reported (fixed) |
| 51 | Export.zip opens in Obsidian with working wikilinks; Push now works and never pushes secrets | pass | `agents/test_s51_export_push.py` | pushes to a local bare repo (`CAIRN_VAULT_LOCAL_REMOTES`) |

### F. Upgrade, backup, permissions, security

| # | Scenario → pass when | Status | Checked by | Notes |
|---|---|---|---|---|
| 52 | Upgrade a database of the oldest supported release → `alembic upgrade head`, no data lost, downgrade of the newest migration works | pass (rounds 1-2); not in `make e2e` | `make test` (`tests/test_migrations.py`) | the e2e script needs a data dir made by an old release, so it stays out of the repo |
| 53 | Backup and restore into an empty data dir → integrity ok, same counts, folders and git history, tokens decrypt with the same key; a new key asks to paste keys again | pass | `people/test_s53_backup.py`, `data/test_f53_backup_restore.py`, `agents/test_s53_backup_restore.py` | round 1: `/api/me/wandb` said connected with a key it could not read (fixed) |
| 54 | Viewer cannot write (web, REST, MCP, CLI); share link and guest see only what is shared; private project invisible; (new) upload URLs expire and work once | pass | `data/test_f54_permissions.py`, `test_f54_upload_url.py` | |

### G. Release 0.2.0 (new)

These are checked by `make test` (REST, MCP and CLI calls against a test app with a real
project folder; `test_ui_*` checks the web source). They are not scripted in `make e2e` yet, so
"pass (pytest)" means: no browser run in this table.

| # | Scenario → pass when | Twin | Status | Checked by | Notes |
|---|---|---|---|---|---|
| 55 | Agents & tokens: the sidebar footer shows "Agents & tokens"; New personal token makes a token that acts as you; the account menu lists all tokens; `cairn use` warns when `CAIRN_PROJECT` differs from the config | CLI | pass (pytest) | `tests/test_ui_v020_agents.py`, `test_v020_agents_cli.py`, `test_agent_token_messages.py` | no new sidebar row: the old "Agents" entry was renamed |
| 56 | New here: a person or agent with no earlier event gets the primer (at most 20 lines) on Home, in the first `briefing` and with `cairn brief --primer`; the rest of the briefing is not cut | MCP, CLI | pass (pytest) | `test_v020_agents_primer.py` | "Pin for newcomers" is not built |
| 57 | Handover: Remove a member with open work → the drawer lists it; hand over → tasks, issues and ideas get the new person, steps/datasets/results keep their author and are followed, agent tokens stop here, a Handover doc lists all; REST remove answers 409 without `?handover=skip` | MCP (read), CLI | pass (pytest) | `test_v020_handover.py`, `test_v020_fix2.py`, `test_v020_fix3.py` | |
| 58 | Handover survives a vault rebuild into a new database (assignees, owners, the doc, the follows from the event log) | (folder) | pass (pytest) | `test_v020_handover.py`, `test_v020_gate.py`, `test_v020_fix3.py` | |
| 59 | Export with history: the .zip has the folder, `<slug>.bundle`, `tables/runs.csv`, `tables/results.csv`, `papers.bib`, README; the bundle clones and `cairn vault import` restores the project | CLI | pass (pytest) | `test_v020_export.py` | streamed; `cairn export` leaves no half file on error |
| 60 | One alert per run group: 3 failed runs of a group → one bell item with the reasons; the last run ends → "sweep finished"; the e-mail uses the same text | MCP | pass (pytest) | `test_v020_alerts.py`, `test_v020_fix2.py`, `test_v020_fix3.py` | runs without a group behave as before |
| 61 | Search filters: `type: by: agent: is: since: until: on:` give the same items in the web box, MCP `search` and `cairn search`; a bad filter says why | MCP, CLI | pass (pytest) | `test_v020_search.py`, `test_v020_fix1_search_cli.py` | |
| 62 | Notebook: `with cairn.run(...)` and `%%cairn_run` make a run with its step, metrics and files; offline they wait in the outbox and `cairn sync` sends them once | CLI (`cairn sync`) | pass (pytest) | `clients/python/tests/` (`make test-client`), `tests/test_outbox_client_copy.py` | needs `ipython` for the magic tests |

## Last `make e2e` run

Run at the commit that added this page, on macOS, Python 3.13, Chromium (Playwright):
`make e2e` passed all 3 suites in 8 min 52 s.

| Suite | Passed | Expected failures | Skipped |
|---|---|---|---|
| people | 48 | 0 | 0 |
| data | 86 | 0 | 0 |
| agents | 68 | 2 | 0 |

The 2 expected failures are the known limit of scenario 42 (Codex without `CAIRN_WINDOW`, and
Cursor: two windows with one token share one card). The server-restart check of scenario 42 now
passes (it failed in round 2). Scenarios 1 and 52 are not scripted in `make e2e` (see above).

Summary: `make e2e` covers 52 of the 54 scenarios: 51 pass, and 42 passes for Claude Code but
is partial for Cursor and for Codex without a window id. Scenarios 1 and 52 passed in rounds 1-2
and are checked by `make docker-smoke` and `make test`.
