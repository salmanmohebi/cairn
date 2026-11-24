# The `cairn` command line tool

The CLI talks to a Cairn server with an API token. Use it to log steps from your terminal, import
material you already have, and check that your data is still where Cairn says it is.

All examples use a fictional project called `snow-demo`.

## Set up

1. In Cairn, open **Agents** and create a token (for yourself, or for an agent such as
   `claude-code`). Copy it; it is shown only once.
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
  metrics are saved on the run. `$CAIRN_RUN_ID` holds the run id.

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
the server cannot be reached, the command still runs.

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
- **Killed runs.** When the job gets SIGTERM (a Slurm time limit, a preemption), `cairn run`
  passes it on to the command, and marks the run **failed** with the reason "killed (time limit
  or preempted)". The metrics the command wrote so far are kept.
- **Lost runs.** While the command runs, `cairn run` tells Cairn every 10 minutes that the run is
  alive. A run that is still "running" with no sign of life for 48 hours shows **Lost?** (the
  status is not changed; set it when you know what happened).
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
runs. `--force` skips the check (and so do `--seed` and `--config`: they make runs of one
command differ).

Seeds and settings: `--seed N` (or the seed the command sets: `SEED=1`, `--seed 1`, `seed=1`)
and `--config KEY=VALUE` (repeat) or `--config settings.json`. Runs of one `--group` that differ
only by seed fold into one row in Experiments and one column in Compare.

### `cairn rerun`: how to run a run again

```sh
cairn rerun <run-id>                    # the shell lines, and what the record misses
cairn rerun <run-id> --patch | git apply   # the saved uncommitted changes
```

It prints `git clone` and `git checkout <commit>`, the line that applies the saved changes, the
set-up for the lock file (`uv sync --frozen`, `pip install -r …`, …), the folder and the exact
command. The run page shows the same lines under "How to rerun", with Copy. Agents use the MCP
tool `get_rerun`.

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
header. A `cairn` call joins the newest session of the same agent and person that is still going
(MCP or CLI, at most 30 minutes since its last write), so an agent that runs `cairn run` six
times has one session card to review on the Agents page, not six.

### `cairn trace`, `cairn gaps`

```sh
cairn trace result:<id>              # how we got here: one line per path, the cause named once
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
