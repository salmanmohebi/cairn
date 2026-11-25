# The `cairn` command line tool

The CLI talks to a Cairn server with an API token. Use it to log steps from your terminal, import
material you already have, and check that your data is still where Cairn says it is.

All examples use a fictional project called `snow-demo`.

## Set up

1. In Cairn, open the project's **Agents & tokens** page and click **New personal token** (or
   make a token for an agent such as `claude-code`; all your tokens are under **Agents and
   tokens (all projects)** in the account menu). Copy it; it is shown only once.
2. Log in:

   ```sh
   cairn login --url https://cairn.example.org --project snow-demo
   # the token is asked for (hidden). Or: --token cairn_...
   ```

3. Check: `cairn whoami`.

The config is saved in `~/.config/cairn/config.toml` (only you can read it):

```toml
url = "https://cairn.example.org"
token = "cairn_..."
project = "snow-demo"
```

| Setting | Override with |
|---|---|
| config file | `CAIRN_CONFIG=/path/to/config.toml` |
| server URL | `CAIRN_URL` |
| token | `CAIRN_TOKEN` |
| project | `CAIRN_PROJECT`, or `--project/-p` on any command |

Other account commands: `cairn use <project>` (change the default project), `cairn logout`
(forget the token; revoke it in Cairn if it leaked).

An environment variable wins over the config file. When `CAIRN_PROJECT`, `CAIRN_URL` or
`CAIRN_TOKEN` is set and differs from the file, `cairn use` and `cairn whoami` print a warning
(for example `project: x (from $CAIRN_PROJECT)`) with the fix: `unset CAIRN_PROJECT`, and remove
it from your shell profile or `.env`. A token value is never printed.

## Log work

### `cairn run`: run a command and record it as a run

```sh
cairn run -m "Baseline with the clipped masks" --title "unet-baseline" \
  --in dataset:snow-daily -- python train.py --epochs 20
```

Everything after `--` is the command. By default `cairn run` makes a **run** that shows in
**Experiments**, and logs the **step** that ran it (linked to the run). It prints the run link.

- The run starts as **running** and becomes **done** or **failed** from the exit code.
- The run gets the name (`--title`, default: the command), the intent (`-m/--why`), the group
  (`--group`, for example a sweep name) and the inputs (`--in`).
- The run gets the code (git repository without any user name or password, commit, branch,
  uncommitted changes), the environment (host, lock file, container, uenv, CUDA, GPU, Slurm job
  id) and the wall time.
- The Python version is the one of **your experiment**, not of the `cairn` tool: a Python in the
  command (`python3 train.py`, `srun python train.py`, `bash -c "python3 train.py"`), the
  project's `.venv` for `uv run …` (and `poetry run`, `pixi run`, …), the Python of a console
  script (`torchrun train.py`), else the active virtualenv or conda env, the project's `.venv`, a
  `.python-version` file, or the first `python3` on `PATH`.
- **Metrics**: the command can write a JSON object to the file named in `$CAIRN_METRICS_FILE`
  (for example `{"rmse": 0.81}`), or you pass `--metrics metrics.json` for a file it writes. The
  metrics are saved on the run. `$CAIRN_RUN_ID` holds the run id. A NaN or Infinity value is
  saved as the text `nan`, `inf` or `-inf`.
- **Seed and settings for the command.** `$CAIRN_SEED` holds the run's seed (from `--seed N`, or
  the one read from the command), and `$CAIRN_CONFIG_JSON` the run's settings as a JSON object.
  `cairn run --seed 3` only sets `$CAIRN_SEED`: your code reads it, for example
  `seed = int(os.environ.get("CAIRN_SEED", 0))`. They are not set with `--no-run`, nor when the
  run has no seed or no settings.
- **Inside `cairn run`** the command gets `$CAIRN_PARENT_STEP` (the step of this run), not
  `$CAIRN_STEP`, so a `cairn step finish` in the command never finishes the outer step by mistake.

```python
import json, os
if path := os.environ.get("CAIRN_METRICS_FILE"):
    json.dump({"rmse": 0.81, "mae": 0.52}, open(path, "w"))
```

Other modes:

```sh
cairn run --run <run-id> --note "RMSE 0.81" -- python eval.py   # attach a step to an existing run
cairn run --no-run -m "Masks had NaN borders, so we clip them" --stage data \
  --title "Clip snow masks" --out data/masks_clipped.zarr -- python clip_masks.py   # step only
```

With `--run <run-id>`, the step is added to that run and the run gets the code, environment and
metrics, but keeps its status (it may have more steps). A run id that does not exist stops
`cairn run` before the command starts. With `--no-run`, only a step is logged
(Experiments › Recent steps). Use it for data or code jobs that are not an experiment.

The step records the command, the folder you ran it in, the exit code, the duration and a small,
safe part of the environment: host, the experiment's Python version, Slurm job
id/name/partition, `CUDA_VISIBLE_DEVICES`, conda env or virtualenv. Add more with `--env NAME`.
Names that look like secrets (token, key, password, ...) are never recorded.

`--in` and `--out` take an entity (`dataset:snow-daily`, `run:<id>`, `pointer:<id>`) or a path. A
path that matches a pointer in Cairn is linked; other paths are listed in the step's "how".
`--stage` sets the step's stage (default `train`, or `other` with `--no-run`).

`cairn run` exits with the same code as your command, so it works in scripts and Slurm jobs. If
the server cannot be reached, the command still runs and the run is kept in the local outbox
(see [No network on the compute node](#no-network-on-the-compute-node)).

If an open issue (for example a confirmed data bug) affects one of the inputs, or data they were
made from, `cairn run` and `cairn step log` print a warning with the issue number and link.

**What else `cairn run` keeps, so a run can be trusted and run again:**

- **Uncommitted changes.** When the git work tree has changes, `git diff HEAD` is saved on the
  run (at most 1 MB; text that looks like a secret is replaced with `[secret removed]`). New
  files that git does not track are not in it. It is in the run's file as the section
  "Uncommitted changes".
- **The end of the output.** The last 40 lines of what the command printed (secrets removed)
  show on the run page under "Output (end)". Your terminal still shows everything, and the
  command still sees a terminal. `--no-output` keeps nothing.
- **Killed runs.** When `cairn run` gets SIGTERM (a Slurm time limit, `scancel`, a requeue, a
  preemption), SIGINT (Ctrl-C) or SIGHUP, it **first** writes the end of the run to the local
  outbox (a plain file write, no network; about a millisecond): the run and the step **failed**
  with the reason, for SIGTERM "killed (time limit or preempted)", the metrics written so far and
  the end of the output. Only then it passes the signal on to the command and waits for it. When
  the command ends in time, that record is replaced by the real end (exit code, last metrics and
  output) and, online, sent at once. SIGUSR1 / SIGUSR2 (`sbatch --signal`) are recorded the same
  way first, but the run is still **done** when the command then ends with exit code 0. A signal
  that was ignored when `cairn run` started (`nohup`) stays ignored.
- **Killed without any warning.** While the command runs, `cairn run` keeps a small file in
  `<outbox>/<project>/running/` with its last sign of life, the metrics and the end of the
  output so far, and removes it once the end is recorded. It writes the file when the run
  starts, again within a second of the first output or metrics (later changes at most every
  5 s), after 5, 15 and 30 s, then every minute: a local write, no network. Every 5 seconds it
  also stamps the time in a tiny `<id>.alive` file next to it (a 40-byte overwrite in place), so
  the last sign of life of a quiet command is never more than about 5 s old. When the process is
  killed with SIGKILL before it could write anything (out of memory, a node failure, or Slurm,
  see [Slurm: how a job is stopped](#slurm-how-a-job-is-stopped)), the file stays. `cairn sync`
  (and the quiet sync before any `cairn` command) then records the run and its step as
  **failed**, "lost (no sign of life after <time>)", with the metrics and output of the last
  update; it ends at the last sign of life (at most about 5 s before the kill), and its wall
  time is that last sign of life minus the start. It does this when the process is gone
  (same machine) or after 5 minutes without an update (another machine, for example the login
  node: five missed updates). So a run never stays "running" for ever.
- **Lost runs.** While the command runs, `cairn run` tells Cairn every 10 minutes that the run is
  alive. A run that is still "running" and missed three of these signs (30 minutes; for example
  after a node crash, when nobody runs `cairn sync`) shows **Lost?**; a run that never sent one
  shows it after 48 hours. The status is not changed; set it when you know what happened.
  Offline, `cairn sync` sends the last sign of life of a run that still runs, so it is not
  **Lost?** either.
- **Files.** `--save GLOB` (repeat) keeps the files the command made on the run, with their
  SHA-256: `--save "out/*.png" --save metrics.csv`. At most 20 files and 50 MB per run, 10 MB per
  file. A text file that looks like it holds a secret (a token, a private key) is not uploaded and
  `cairn run` says so. It prints `Saved 3 files`.
- **Data versions.** Each dataset or data file in `--in` is pinned with the version it has now
  (dataset version, file checksum, size, change time). When it changes later, the run shows
  "Data changed since this run".

**A run with the same code and data already exists?** Before a new run starts, Cairn looks for
an earlier run with the same commit (and the same uncommitted changes), the same command and the
same inputs, whose data did not change since:

```text
A run with the same code and data exists: run:01JD… "unet-baseline" (val_rmse 0.212, done 3 days ago).
Run again? [y/N]
```

In a terminal it asks; "no" stops (exit code 1). In a batch job (no terminal) it only warns and
runs. `--force` skips the check. The check also compares the settings and the seed: a run with
the same settings but another seed is a new repeat, not "the same run".

Seeds and settings: `--seed N` (or the seed the command sets: `SEED=1`, `--seed 1`, `seed=1`)
and `--config KEY=VALUE` (repeat) or `--config settings.json`. Runs of one `--group` that differ
only by seed fold into one row in Experiments and one column in Compare.

**Settings from the command.** `cairn run` reads the settings in the command itself, after the
script name: `--lr 0.1`, `--lr=0.1`, a bare flag (`--fp16` is `true`) and Hydra overrides
(`model.lr=0.001`, `+x=1`, `++x=1`). It skips values that are existing paths, the seed (it has its
own field), names that look like secrets and keys like `config-name`, `config-path`, `output*`,
`log*` and `hydra.*`; at most 50 keys. `--config` wins on a clash. It prints them once:
`Settings: lr=0.1, wd=0.01`. `--no-auto-config` turns this off.

### Sweeps and Slurm arrays

```sh
#SBATCH --array=1-20
cairn run -m "lr sweep" --in dataset:snow-daily -- python train.py --lr ${LR[$SLURM_ARRAY_TASK_ID]} seed=3
```

- **Group.** Without `--group`, the group is `$CAIRN_GROUP`, or `<job name>-<array job id>` in a
  Slurm array (`SLURM_JOB_NAME=sw`, `SLURM_ARRAY_JOB_ID=9` gives `sw-9`). The array ids and
  `SLURM_RESTART_COUNT` are kept in the step's environment.
- **Requeue.** In a Slurm job the run gets the key
  `slurm:<cluster>:<job id>:<array task>:<hash of the command>`. A requeued job (same job, same
  command) joins its run: the run becomes running again and the new step says
  "Requeued (restart N)", online and offline (offline, `cairn sync` joins them). Two different
  `cairn run` lines in one job stay two runs. When the earlier attempt was killed before it
  could write its end, the new attempt finishes that step ("killed: the Slurm job was
  requeued").
- **Duration of a requeued run.** The run's **Duration** is the compute time of its last
  attempt (`compute.wall_s`; `compute.attempts` counts the attempts), not the time since the
  first attempt started, which also holds the queue wait and the killed attempts. That total is
  `elapsed_s` in the API. For other runs both are end minus start.
- **Tracker link.** `cairn run` looks at every output line for a W&B run URL
  (`https://wandb.ai/<entity>/<project>/runs/<id>`) or an MLflow `View run ... at: <url>` line, and
  saves the first one as the run's tracker link. Without one, it reads `wandb/latest-run` when
  `WANDB_ENTITY` and `WANDB_PROJECT` are set. Before the command starts it sets
  `WANDB_RUN_GROUP` (the group) and `WANDB_NOTES` (`cairn: <run link>`) when they are not set,
  and adds the tag `cairn` to `WANDB_TAGS`. `--no-tracker-link` turns all of this off.
- **Redo and reproduce.** `--redo-of ID` says the new run redoes run ID (after a fix or a
  failure); `--reproduces ID` says it is an independent rerun of run ID. Results backed by the old
  run then show "newer run available".

### `cairn rerun`: how to run a run again

```sh
cairn rerun <run-id>                    # the shell lines, and what the record misses
cairn rerun <run-id> --patch | git apply   # the saved uncommitted changes
cairn rerun --affected-by issue:7 -o commands.txt   # the runs to redo after a fix
cairn rerun --group sw-9 --status failed            # ... or the failed runs of a sweep
cairn rerun <run-id> --exec             # reproduce it here and print the verdict
```

**After a fix.** `--affected-by issue:<n>` (or `dataset:<slug>`) lists the runs that used the
broken data and were made before the fix; `--group` and `--status` narrow it. Each run gets one
`cairn run --redo-of <id> ...` line with the run's name, group, settings (one `--config key=<JSON>`
per top-level key, with `--no-auto-config`) and seed. A command on several lines becomes one
`bash -c $'...'` line, so each run stays one line of the file. `-o commands.txt` writes
the lines to a file and prints an sbatch array snippet
(`sed -n ${SLURM_ARRAY_TASK_ID}p commands.txt | bash`).

**Reproduce.** `--exec` makes a temporary git worktree at the run's commit (run it inside a clone,
or pass `--repo PATH`; `git fetch` first when the commit is missing), applies the saved
uncommitted changes, runs the setup line (`uv sync --frozen`, ...; `--no-setup` skips it) and the
command as `cairn run --reproduces <id> --force` with the same group, settings and seed. It then
prints the verdict: `reproduced`, `differs: rmse 0.81 vs 0.86` or `could not run`, and Cairn
records it on the original run. `--workdir DIR` puts the worktree there; `--keep` keeps it.

It prints `git clone` and `git checkout <commit>`, the line that applies the saved changes, the
set-up for the lock file (`uv sync --frozen`, `pip install -r …`, …), the folder and the exact
command. The run page shows the same lines under "How to rerun", with Copy. Agents use the MCP
tool `get_rerun`.

### `cairn runs`: find runs, export them, wait for a sweep

```sh
cairn runs --where "lr<0.01 val_rmse<0.2 status=done"   # a table of the matching runs
cairn runs --group sw-9 --sort -val_acc --limit 20
cairn runs --where "data:era5@v3 by:lena since:7d" --json
cairn runs export -o runs.csv --group sw-9 [--fold]      # one row per run (config.*, metric.*)
cairn runs --group sw-9 --wait --timeout 12h --every 60  # block until the sweep has ended
```

The query is the same as in the web runs box (All runs) and the MCP tool `find_runs`, so the
three give the same rows. A bare key is a metric when a run has that metric, else a setting;
`config.x` and `metric.x` say it exactly. Operators: `= != < <= > >= ~` (contains). Also
`group= status= seed= commit= branch= host~ name~ outcome=`, `data:slug[@version]`, `by:name`,
`agent:name`, `trust:checked|needs-check`, `since:`/`until:` (a date or `7d`, `12h`, `4w`) and
free words. A bad query prints one sentence with an example.

`--wait` polls until no run of the group is planned or running and prints the table. It reads
all matching runs (page by page). When some runs were still open at the start, runs that had
already failed before the wait do not count; it says how many it left out. Exit codes:
`0` all runs done, `1` a run failed or is "Lost?", `2` the timeout passed (handy for an agent
that waits in a background shell, or for a Makefile).

`cairn runs export` and the compare CSV put an apostrophe before text that a spreadsheet would
run as a formula (`=`, `+`, `-`, `@`); plain numbers such as `-0.5` stay as they are, and
`cairn import runs` removes the apostrophe again.

### `cairn numbers`: numbers for the paper

```sh
cairn numbers --doc paper-numbers --tex -o numbers.tex [--strict]
cairn numbers --submission neurips-2026 --json
```

Writes one LaTeX macro per live number of a doc or submission (`\cairnUnetVThreeValRmse`, and a
`...Pm` macro with mean ± std for a seed group), with a comment line naming the run, commit, trust
and data. A number that is not checked, needs a new check, or is hit by an open data issue is
wrapped in `\cairnStale{}` and listed in a `% WARNING` block. `--strict` exits 2 when any number is
stale (for a Makefile). The doc's "…" menu has the same file (**Download numbers.tex**); agents use
`get_numbers`.

### `cairn doing`, `cairn missing`, `cairn result review`

```sh
cairn doing                      # who works on what now: steps, runs, agent sessions, tasks
cairn missing                    # what the record lacks, for the whole project
cairn missing run:<id>           # ... for one item, with how to fix it
cairn result review <result-id>  # trust chip, numbers in the claim vs the runs, changes since the check
```

The same as Home "Doing now", the "Missing: ..." line of an item page and the check card of a
result. Agents use `doing_now`, `whats_missing` and `review_result`.

**Work sessions.** Every call of one `cairn` process sends the same `X-Cairn-Session: cli-<id>`
header (or `$CAIRN_SESSION` when it is set: the Claude Code hook sets it, so the CLI and MCP calls
of one agent window are one session; `cairn run` passes it on to the command). A `cairn` call joins the newest session of the same agent and person that is still going
(MCP or CLI, at most 30 minutes since its last write), so an agent that runs `cairn run` six
times has one session card to review on the Agents page, not six.

### `cairn trace`, `cairn gaps`

```sh
cairn trace result:<id>              # how we got here: one line per path, the cause named once;
                                     # 5+ runs side by side are one item ("48 runs (3 with open issue #4)")
cairn trace dataset:<slug> --down    # what depends on it (what to re-check)
cairn trace issue:3 --down --depth 6 # what an issue breaks; --json for the full answer
cairn gaps                           # loose ends: a result on one run, an untested idea, ...
```

The same as the Connections panel of an item page and the Home "Loose ends" block. Agents use
`trace`, `set_stance` and `gaps` (MCP).

### `cairn step log`: log something that already happened

```sh
cairn step log --title "Picked the 2020 split for validation" --stage design \
  -m "2021 has too many cloud gaps" --in dataset:snow-daily
```

Options: `--how`, `--command`, `--status planned|running|done|failed|abandoned`, `--run`,
`--no-git`.

## Daily commands

The daily loop from a terminal, a Slurm script or an agent that has only a shell. Every command
takes `--json`, sends a `client_key` (a retry makes no second item) and the session header, and
writes to the local outbox when Cairn cannot be reached.

| Command | What it does | MCP twin |
|---|---|---|
| `cairn note "Clipped the masks" [--on dataset:x] [--stage data] [-m why]` | a done step; first line = title, the rest = how; git repo and commit of this folder; linked to `$CAIRN_RUN_ID` inside `cairn run` | `log_step` |
| `cairn search snow mask [type:run by:me is:open since:7d] [--type result,run] [--limit 20]` | search titles and text; filters: `type:` (comma list), `by:` (a person, `me`; includes their agents), `agent:` (name or kind, `agent:any`), `is:open\|mine\|negative\|checked\|needs-check\|unchecked\|lost`, `since:`/`until:` (YYYY-MM-DD or 7d, 12h, 4w), `on:YYYY-MM-DD`; filters alone list items newest first; a bad filter prints the reason | `search` |
| `cairn task ls [--mine] [--state doing] [--all]` | open tasks | `list` in `briefing` |
| `cairn task add "Rerun the baseline" [--assign @tom] [--due 2026-12-01] [--link issue:3]` | a task on the board (`--assign me` for you) | `create_task` |
| `cairn task claim 12` / `cairn task done 12 [--note "..."]` | take a task (moves it to doing) / finish it (the note is a comment; with a log token it records "finished" and a person moves it) | `claim_task`, `update_task` |
| `cairn task state 12 waiting -m "Which year?"` | say how your work on a task goes: working, waiting, done, failed (does not move it; works with a log token) | `update_task(state=...)` |
| `cairn result add "claim" --evidence run:<id> [--group G --best val_rmse] [--outcome negative] [--request-check @tom]` | a draft result with its evidence; `--group/--best` picks the best done run of the group (`--best -acc` for higher is better) | `share_result`, `request_check` |
| `cairn decide "Use the 2020 split" -m "why" [--decision text] [--link issue:3]` | a decision: accepted from a person, proposed (To approve) from an agent token or with `--proposed` | `record_decision` |
| `cairn step start "Train unet" -m why [--in dataset:x] [--env-file F]` | a running step; prints its id; `--env-file` appends `export CAIRN_STEP=<id>` | `start_step` |
| `cairn step finish [ID\|--last] --status done\|failed --outcome "..." [--out ref]` | finish it (default: `$CAIRN_STEP`, else the step started in the same scope: the same `cairn run`, the same Slurm job and array task, the same agent session, or the same terminal; `--last`: the newest step started on this machine) | `finish_step` |
| `cairn open run:<id> [--browser]` | the item's web address | `get_entity` |
| `cairn export [-o FILE.zip] [--history]` | download the project folder as a .zip (members only); `--history` adds `<slug>.bundle` (git history), `tables/runs.csv`, `tables/results.csv`, `papers.bib` and a README with the restore steps (`git clone <slug>.bundle <slug>-git`, then `cairn vault import ./<slug>-git`). Streamed to a temp file, then renamed, so an error leaves no partial file | (none; web: Project settings › Advanced › Download with history) |
| `cairn handover PERSON [--json]` | the open work of a member: tasks, data issues, ideas, planned or running steps, active datasets, unchecked results, agent tokens (`me` for you) | `handover` |
| `cairn handover PERSON --to OTHER [--remove] [--stop-steps] [--yes]` | hand it over in one action (owners, or the person; a personal token). Tasks, issues and ideas get OTHER as assignee or owner; steps, datasets and results keep their author and OTHER follows them; agent tokens lose this project; a "Handover: A to B" doc lists it all. `--remove` also removes PERSON | (none; web: Members › Remove / Leave) |

A shell-only agent does the whole loop like this:

```sh
cairn brief --short                        # what is going on (rules, open steps, tasks, handoff)
export CAIRN_STEP=$(cairn step start "Sweep lr" -m "find a stable lr")   # prints only the id
cairn run --group lr-sweep -- python train.py --lr 0.01
cairn step finish --outcome "lr 0.01 is best" --out run:<id>
cairn result add "lr 0.01 gives the lowest RMSE" --group lr-sweep --best val_rmse
cairn wrap-up -m "Swept lr; result shared as a draft"
```

## Connect an agent: `cairn agent setup`

Run this in your code repo after `cairn login` (with your personal token):

```sh
cairn agent setup --client claude-code --dry-run   # show what it would change
cairn agent setup --client claude-code             # or --client codex, --client cursor
cairn agent check                                  # what this agent session leaves open
cairn agent remove                                 # undo the hooks, the MCP entry and the rules block
```

`cairn agent setup [--client claude-code|codex|cursor] [--project P] [--scope repo|user]
[--name NAME] [--repo PATH] [--dry-run] [--no-rules]`:

1. makes an agent and a **log work** token with your login (no copy-paste), and keeps the token
   in the OS keychain or in `~/.config/cairn/` (only you can read it), never in a repo file;
2. adds the MCP server with the 22 core tools (`<url>/mcp?tools=core`): Claude Code gets an
   `.mcp.json` entry whose `headersHelper` runs `cairn agent headers`; Codex gets
   `~/.codex/config.toml` with `env_http_headers`; Cursor gets `.cursor/mcp.json` with an
   environment reference (`cairn agent headers --raw` prints the token for `CAIRN_AGENT_TOKEN`);
3. writes the hooks (`.claude/settings.json`, or the Codex / Cursor hook files), merged with what
   is there;
4. adds the agent rules to `CLAUDE.md` / `AGENTS.md` (block marked `<!-- cairn -->`; `--no-rules`
   skips it);
5. ends with a check that the token and the MCP server work.

Running it twice changes nothing. The full description of the hooks and of "one session per
window" is in [AGENTS.md](AGENTS.md#set-up-in-one-command-cairn-agent-setup-and-hooks).

| Command | What it does | MCP twin |
|---|---|---|
| `cairn brief [--short\|--full\|--primer] [--json] [--session KEY]` | the briefing of a work session (`--short`: at most 15 lines; `--primer`: only the newcomer primer, at most 20 lines) | `briefing` (`primer=true`) |
| `cairn wrap-up -m "..." [--done ...] [--open ...] [--check ref] [--next ...] [--for-agent NAME]` | end the session with a note and a handoff for the next session (each list option repeats) | `wrap_up_session` |
| `cairn agent check [--json]` | what the session leaves open (a running step, a stale run, no wrap-up, ...); exit 1 when something blocks | `check_my_session` |
| `cairn agent headers [--raw]` | the MCP auth header of this repo's agent as JSON (or only the token) | (none) |
| `cairn hook session-start\|pre-compact\|stop\|session-end [--client C]` | run one hook (reads the hook JSON on stdin); always exits 0 and prints nothing when Cairn cannot be reached. The hooks call it; you do not | (none) |

All of them use `$CAIRN_SESSION` (set by the SessionStart hook) as the session key, so the CLI
calls and the MCP calls of one agent window are one session card.

## No network on the compute node

Compute nodes often cannot reach the internet, and Cairn may be down for a deploy. `cairn run`
never loses the record then:

- Every write that cannot reach Cairn (a connection error, a timeout, or 502/503/504) goes to the
  local **outbox**: one JSON file per call in `$CAIRN_OUTBOX` (default `~/.cache/cairn/outbox`),
  `<project>/<time>-<id>.json`. One file per call, so jobs on a shared file system never write the
  same file. Runs, steps, metrics, run files, notes, results, tasks, decisions and wrap-ups wait
  there; reads (GET) and heartbeats do not.
- The run keeps its real start and end times, status, exit code, metrics, output, uncommitted
  changes and data versions. `cairn run` exits with the command's exit code and prints
  `Cairn not reachable: run saved locally (4 records). Send it with: cairn sync`.
- `CAIRN_OFFLINE=1` (or `cairn run --offline`) skips the network try and writes to the outbox
  at once.
- `cairn sync` sends the waiting records in time order. A create that already arrived is not made
  twice (each has a `client_key`). A record that fails for another reason (for example a 422)
  stops the sync and stays, with the error printed. Run it again after the fix, or use
  `cairn sync --skip-failed` to move the refused records (and the records that need them) to
  `<outbox>/<project>/failed/` and send the rest. A network error always stops and keeps
  everything.
- `cairn sync --status` lists what waits per project; `cairn sync --dry-run` shows what would be
  sent; `cairn sync --watch --every 60` keeps sending (run it on a login node that shares the
  file system with the compute nodes); `cairn sync --all` sends every project.
- Any other `cairn` command first tries a quiet sync (about 2 seconds) when the outbox is not
  empty, and `cairn doing` says `N records waiting in the local outbox on <host>`.
- Records keep the server address and a fingerprint of the token that wrote them, never the
  token. `cairn sync` sends only the records made for the server you are logged in to, and each
  record with the token that wrote it (your login token, `CAIRN_TOKEN`, or an agent token stored by
  `cairn agent setup`). The quiet sync sends only the current token's records. Records of a token
  this machine no longer has are listed; `cairn sync --as-me` sends them as you.
- The Python client `cairn-client` ([notebook.md](notebook.md)) writes to the same outbox;
  `cairn sync` sends its records too.

```sh
# in the sbatch script (no network on the node)
export CAIRN_OUTBOX=/scratch/$USER/cairn-outbox
cairn run --offline -m "baseline" -- python train.py
# later, on the login node (same file system)
CAIRN_OUTBOX=/scratch/$USER/cairn-outbox cairn sync
```

Put the outbox on a file system that the login node and all compute nodes share (`$SCRATCH`):
the running files of killed runs are found there by `cairn sync` and by a requeued attempt.

### Slurm: how a job is stopped

At a time limit, `scancel`, `scontrol requeue` or a preemption, Slurm sends SIGTERM to every
process of the job, waits `KillWait` (often 30 s) and then sends SIGKILL. In a plain bash batch
script there is a catch: bash itself dies at once on SIGTERM, the batch step then ends, and Slurm
SIGKILLs the processes left in it (your `cairn run` and your command) within milliseconds, not
after `KillWait`. `cairn run` writes its record before anything else, so it usually gets saved
even then; if not, the running file is turned into the record later (see "Killed without any
warning" above). Either way the run never stays "running".

To give the command (and `cairn run`) the full `KillWait` to save a checkpoint and record the
real end, start it as its own job step with `srun`, or replace the shell with `exec`:

```sh
#!/bin/bash
#SBATCH --requeue
export CAIRN_OFFLINE=1 CAIRN_OUTBOX=$SCRATCH/cairn-outbox
for s in 0 1 2; do
  srun --ntasks=1 cairn run --seed $s -- python train.py --lr 0.1   # reads $CAIRN_SEED
done
# or, for one command:  exec cairn run -- python train.py
```

With `sbatch --signal=B:USR1@120` only the batch shell gets the warning; without `B:` every job
step gets it. `cairn run` records it and passes it on (see "Killed runs").

### `cairn log`: read the timeline

```sh
cairn log                 # newest first, grouped by day
cairn log --stage data,train --limit 20
cairn log --kind issue.   # only issue events
cairn log --json          # raw JSON
```

### `cairn issue report`: report a data bug

```sh
cairn issue report "Snow cover is 0 over glaciers in 2003" \
  -m "All glacier pixels are 0 from March to May." --severity high \
  --affects dataset:snow-daily --workaround "Mask glaciers for 2003."
```

Options: `--kind data_bug|code_bug|question|erratum|other`, `--severity low|medium|high|critical`,
`--stage`. The issue page in Cairn lists what it affects, and **What does this break?** (or
`cairn trace issue:<n> --down`) the runs and results that depend on the affected data. Open issues of all kinds show on **Data**.

## Server and project folders

These commands run on the machine of the server (they use its `CAIRN_*` settings, not a token).

```sh
cairn serve [--host 127.0.0.1] [--port 8810] [--reload]   # run the Cairn server
cairn version                                             # the Cairn version
cairn vault status                    # folder, git state and files with problems, per project
cairn vault lint                      # check every file, print the problems (changes nothing)
cairn vault rebuild                   # rebuild the database index from the folders (files win)
cairn vault export                    # write every project file from the database (safe again)
cairn vault import <folder>           # copy a project folder (e.g. from another Cairn) and read it
cairn vault migrate-format            # move old folders to the current file format (once)
```

Details: [VAULT.md](VAULT.md#commands). Backups: `python -m cairn.backup run|list|restore`
([DEPLOY.md](DEPLOY.md)).

## Import

```sh
cairn import <kind> <file or folder> [--dry-run]
```

`--dry-run` shows what would be created and changes nothing. All imports are safe to run again:
Cairn matches what already exists and only adds what is new or changed. Every imported item is in
the project log with source `import`.

| Kind | Input | Creates |
|---|---|---|
| `minutes` | meeting minutes file | meetings, tasks, decisions |
| `papers` | reading list, one link per line | papers |
| `manifest` | `cairn.yaml` ([format](manifest.md)) | locations, datasets, pointers, runs, issues |
| `git` | a local git repository | steps |
| `hydra` | a folder with Hydra runs | runs and folder pointers |
| `wandb` | `<entity>/<project>` on Weights & Biases | runs (with config and metrics) |
| `runs` | a CSV or TSV table of runs (save a sheet as CSV first) | runs with group, settings, metrics and tracker link |

### Meeting minutes

One file can hold many meetings. A new meeting starts at each `Date`:

```md
# Weekly sync
Date
Nov 3, 2026
Attendees
Ada, Ben, Cleo
Notes
- The new loss helps in spring.
- Decision: use the 2020 split for validation.
Action items
- Re-run the baseline - Ben
- [x] Fix the loader - Ada
- Cleo: check the snow mask
```

- Section names can be plain lines, headings or bold, with or without a colon
  (`**Date:** 2026-11-10` works too). Dates like `Nov 3, 2026`, `3 November 2026`, `2026-11-03` or
  `03.11.2026` are read.
- A heading right before `Date` is the meeting title.
- Each action item becomes a task. It is **done** when the line says so (`[x]`, `(done)`,
  `- done`, `✅`, "was done"), else **todo**. The owner (`Task - Owner`, `Owner: task`,
  `Task (Owner)`, `@owner`, an email such as `ada@example.org: task`, or a member's full name at
  the start of the line) is matched to project members by name or email.
- `@Full Name` works for members whose name has several words; the mention is removed from the
  task title.
- A progress note after ` ->` (`Build the dataset -> needs more disk`) is not part of the title;
  the task keeps the whole line in its description.
- Stray lines of one letter are skipped.
- Lines starting with `Decision:` become decisions.
- Template lines such as `[Task] - [Owner]` or `[Name]` are skipped.
- The meeting keeps the original text. When you import an edited file again, the meeting is
  updated, new action items are added, and items now marked done are moved to done.

### Reading list

```md
# Downscaling
- https://arxiv.org/abs/2401.01234
- Diffusion for weather: https://doi.org/10.1000/xyz123
- [A nice paper](https://openreview.net/forum?id=abc123) - strong baseline
Evaluation:
- arXiv:2402.00001
```

Headings (and short lines ending with `:`) become tags, in lower case with `-` for spaces
(`Data Sets` gives `data-sets`). A Markdown heading tags the papers until the next heading; a
short `Heading:` line tags the papers below it until a blank line. Text after the link is saved as
"why it matters". Title, authors, year and abstract are looked up on arXiv, Crossref and OpenAlex
(`--no-fetch` turns this off). Without network, papers are still created from the line.

### Git history

```sh
cairn import git ~/code/snow-model --since 2026-09-01
cairn import git ~/code/snow-model --group day   # one step per day instead of per commit
cairn import git ~/code/snow-data --stage data --no-merges
```

The CLI runs `git log` on your machine and sends commit metadata only (hash, author name, date,
message, changed file names); never file contents. The stage is guessed from the paths:
`data/...` gives **data**, `models/` or `train...` gives **train**, `eval...` gives **eval**,
anything else **code**. Use `--stage` to set one stage for all commits (for example for a data
pipeline repository), and `--no-merges` to leave out merge commits. Commits that are already in
Cairn from an import with the other `--group` are skipped, so the timeline is not doubled.

### Hydra runs

```sh
cairn import hydra ~/code/snow-model/outputs --location scratch
```

Every folder with `.hydra/config.yaml` (also in `multirun/`) becomes a run with the full config,
the overrides, the job name or sweep as group, and numbers from a `metrics.json` next to `.hydra`
if there is one. A `dir` pointer to the folder is added; with `--location`, folders under that
location's root are stored relative to it. Names and intents you edit in Cairn are kept on
re-import.

### A table of runs (CSV/TSV)

```sh
cairn import runs past-runs.csv --dry-run    # the column mapping, the first rows, warnings
cairn import runs past-runs.csv
```

For teams that kept runs in a spreadsheet: one row per run. Columns such as `name`, `group`,
`status`, `date`, `seed`, `commit`, `notes`, `config.<key>` / `param_<key>`, `metric.<key>` (or
other number columns) and `wandb`/`url` are mapped (`Run name`, `run-name` work for the name);
the dry run shows the mapping. A placeholder (`NaN`, `n/a`, `NA`, `-`) in a number column means
"no value" for that row, so one crashed run does not turn a metric into a setting. Rows are
matched by group, name and seed, so an export from `cairn runs export`, edited and imported
again, makes no doubles. Save an Excel sheet as CSV first.

### Weights & Biases runs

```sh
cairn import wandb my-team/snow-model --group sweep-3
```

Needs a W&B API key in Account settings › Connections. Each W&B run becomes a Cairn run with its
config, summary metrics and a link back to W&B; `--group` sets the run group.

### Import through the API

The same importers are at `POST /api/projects/{slug}/import/{kind}` (editor role). Send
`{"text": "...", "options": {...}}` as JSON, upload a text file as `file` (multipart), or send the
text as the body. `?dry_run=true` works here too. `git` and `hydra` expect the JSON bundle that
the CLI makes, because the server cannot read your disk.

## Safe retries: `client_key`

Every create call of the REST API and of the MCP tools takes an optional `client_key` (any
unique string, up to 100 characters). When the same person or agent sends the same key again in
the same project, Cairn returns the item it made the first time and makes no second one. Use it
in scripts that may retry after a timeout:

```sh
curl -X POST https://cairn.example.org/api/projects/snow-demo/decisions \
  -H "Authorization: Bearer $CAIRN_TOKEN" -H "Content-Type: application/json" \
  -d '{"title": "Use the 2020 split", "decision": "...", "client_key": "split-2026-11-24",
       "links": ["issue:12", "dataset:snow-daily"]}'
```

The create routes that take it: decisions, ideas, tasks, datasets, meetings, issues, results,
runs, steps, comments, pointers and discussion threads. List and item answers show the
`client_key` that was stored. Keys are per project and per agent (or per person, without an
agent token), so two agents can use the same key. `POST /decisions` also takes `links`, a list
of `"type:key"` refs (`issue:12`, `run:<id>`) that are linked to the new decision.

Adding evidence that a result already has (`POST /findings/{id}/evidence`) changes nothing and
logs no second event.

## Check data pointers

A pointer says where a file or folder lives (a location plus a path). The checker runs **on the
machine that can see the data** and reports back whether each pointer exists, its size and change
time, and light metadata:

- zarr (v2 and v3): variables, shapes, dtypes, chunks, dimensions, units, store attributes
- parquet: columns and row count (only when `pyarrow` is installed)
- netCDF: variables and units (only with `netCDF4`); GeoTIFF: size, bands, CRS (only with
  `rasterio`)

It never reads data arrays and never uploads data.

Statuses: **ok**, **missing**, **changed** (the size or change time differs from what Cairn
stored at the last check, or from the size stored in Cairn), **no_access** (no permission). URL
pointers and pointers that cannot be resolved here are skipped and listed with the reason.

Cairn decides "ok" or "changed" when it stores the result, by comparing with its own newest
values. So an old `pointers.json` is fine to reuse (for example in a cron job on the cluster):
a file that grew since the last check is still reported as changed after `apply-report`, and a
change that Cairn already knows is not reported twice.

After a check, `cairn check` (and `cairn check apply-report`) lists the runs whose data changed
since they used it, for example `eval-stations  (Station snow depth: version v1 -> v2)`. Those
runs show "Data changed since this run" in Experiments.

### Online: the data machine can reach Cairn

```sh
cairn check                       # all pointers of the project
cairn check --location cluster-store --report check.json
cairn check --dry-run             # check, but do not send
```

### Offline: no network on the data machine

```sh
# 1. on your laptop
cairn pointers export -o pointers.json [--location cluster-store]
cairn check script -o cairn_checker.py     # a single file, standard library only
# 2. copy both files to the cluster, then there:
python3 cairn_checker.py --pointers pointers.json --report report.json
# 3. copy report.json back, then on your laptop:
cairn check apply-report report.json
```

The script needs only Python 3.6 or newer and its standard library, so the default `python3` of
most clusters works (for example 3.6 on older systems). It reads netCDF/GeoTIFF/parquet headers
only when `netCDF4`, `rasterio` or `pyarrow` are installed there.

The checker script also has an online mode, so you do not need to install Cairn on the cluster:

```sh
export CAIRN_TOKEN=cairn_...
python3 cairn_checker.py --server https://cairn.example.org --project snow-demo
```

Reports can arrive late (an old `report.json` copied back from a cluster). Cairn keeps the newest
check of each pointer: a result that is older than the pointer's last check is skipped, and
`apply-report` says how many were skipped.

### How paths are found

- A pointer path is relative to its location. The root comes from the location's environment
  variable (e.g. `$SNOW_DATA_ROOT`) when it is set on this machine, else from the stored root.
  Override it with `--root NAME=PATH` (for example when the store is mounted somewhere else).
- `${VAR}` in a path is filled from the environment.
- Glob patterns (`raw/*.nc`) are allowed: Cairn records how many files match and their total size.
- Folders and zarr stores get status, change time and metadata, but no size: adding up a large
  store would mean walking every file. Set the size by hand on the pointer if you need it.
- The checker trusts the location roots stored in the project, which editors can change. Look at
  them (`cairn pointers export`) before you run the checker on a shared account, and use
  `--root NAME=PATH` when in doubt. The checker only reports existence, size, change time and
  light metadata; it never sends file contents.

### Safety

The checker stays inside the location root: `..`, absolute paths outside the root, and symlinks
that lead out of the root are refused. Use `--allow-absolute` or `--follow-symlinks` only for
pointers you trust. Only metadata files (`.zmetadata`, `zarr.json`, `.zarray`, `.zattrs`, file
headers and footers) are read.
