# Notebooks and Python scripts: `cairn-client`

`cairn-client` is a small Python package that records work done in a notebook or a Python script
as a **run** in Experiments, with the **step** that ran it. It makes the same records, through the
same REST calls, as `cairn run -- <command>` (see [cli.md](cli.md)), and it uses the same local
outbox when Cairn cannot be reached.

It needs Python 3.9 or newer and only `httpx`, so it installs in any notebook environment (the
`cairn` CLI itself needs Python 3.12 and the server packages).

## Install

From the Cairn repo:

```bash
uv pip install ./clients/python              # the client
uv pip install "./clients/python[notebook]"  # the client + IPython, for %%cairn_run
```

## Log in

The client finds Cairn like the `cairn` CLI does, in this order:

1. the arguments `url=`, `token=`, `project=`;
2. `CAIRN_URL`, `CAIRN_TOKEN`, `CAIRN_PROJECT`;
3. the CLI's config file: `$CAIRN_CONFIG`, else `~/.config/cairn/config.toml`
   (written by `cairn login` and `cairn use`).

So if `cairn login` works on the machine, the client works too. Otherwise set the three variables
before you start Jupyter. Make a personal token in the project: **Agents & tokens** › **New
personal token**. The client never writes the token anywhere.

## A run from a `with` block

```python
import cairn_client as cairn

with cairn.run(name="baseline", group="sweep-1", config={"lr": 0.1, "model": "unet"}, seed=1,
               why="first baseline", inputs=["dataset:era5"]) as r:
    model = train(lr=0.1)
    r.log(rmse=evaluate(model))      # metrics; a later value of the same name wins
    plot(model).savefig("fig.png")
    r.save("fig.png")                # a file the run made (a glob works: "out/*.png")
    r.note("RMSE 0.81, better than the old loss")

print(r.url)
```

- The run starts when the block starts (status **running**). It is **done** when the block ends
  well, and **failed** when the block raises; the error goes on as usual and the run keeps it
  as the reason (`ValueError: bad batch`). Ctrl-C (KeyboardInterrupt) is failed, "interrupted".
- `r.fail("loss diverged")` ends the run now as failed with that reason.
- Without `with`: `r = cairn.start(name=...)`, then `r.finish()` or `r.fail(reason)`. A script that
  ends without `finish()` ends the run (done, or failed when Python stopped on an error).
- `cairn.current()` is the run that runs now (or None).

Arguments of `cairn.run(...)`:

| Argument | What it is |
|---|---|
| `name` | Name of the run and the step. Default: the notebook or script name, else "notebook run". |
| `group` | A group of runs, e.g. a sweep. Default: `$CAIRN_GROUP`. |
| `config` | The settings (a dict). Compare shows them side by side. |
| `seed` | The random seed. Runs that differ only by seed fold into one row. |
| `why` | Why you run it (the run's intent, the step's why). |
| `inputs` | What it reads: `["dataset:era5", "run:<id>"]`. |
| `stage` | Stage of the step (default `train`). |
| `client_key` | Your own key for the create: the same key never makes a second run. |
| `offline` | `True`: never call Cairn, only write to the outbox (same as `CAIRN_OFFLINE=1`). |
| `project`, `url`, `token` | Override the login. |
| `quiet` | `True`: no "Cairn: ..." lines on stderr. |

What the run keeps (the same fields as `cairn run`):

| Where | What |
|---|---|
| run | name, group, intent, settings, seed, inputs, status, start and end time, why it failed |
| run code | git repo (without credentials), commit, branch, "uncommitted changes" flag, the diff (`git diff HEAD`, up to 1 MB, secrets removed) |
| run environment | host, Python version of the notebook, lock file (uv.lock, pixi.lock, ...) and its hash, container / uenv / CUDA, GPU, Slurm job |
| run compute | wall time, Slurm nodes |
| run metrics | what `r.log(...)` kept (sent once, when the run ends; `r.flush()` sends them now) |
| run files | what `r.save(...)` kept, with its hash |
| step | stage, title, why, cwd, the notebook path (when Jupyter or VS Code tell it) or the script command, exit code, outcome (`r.note`) |

`r.save` keeps the file types Cairn accepts on a run (images, PDF, csv, tsv, json, txt, log, md,
yaml, ipynb, parquet, html, jsonl.gz), at most 10 MB per file and 20 files / 50 MB per run. A text
file that looks like it holds a secret (a token, a private key) is not sent.

While the run runs, the client sends a sign of life every 10 minutes. If the kernel dies, Cairn
shows the run as "Lost?" 30 minutes after the last sign of life.

## A run from one cell: `%%cairn_run`

```
%load_ext cairn_client
```

```
%%cairn_run --group sweep-1 --config lr=0.1 --seed 1 --log-printed
# Train the baseline
model = train(lr=0.1)
print(f"rmse={evaluate(model):.3f}")
cairn_run.save("fig.png")
```

The cell runs as usual and its output shows as usual. The run is done when the cell ends well and
failed when it raises. A failing cell still fails: the magic marks the run failed and then raises the
cell's own error again, so Run All, `jupyter execute`, nbclient and papermill stop there. Inside the cell, `cairn_run` is the run (`cairn_run.log(...)`,
`cairn_run.save(...)`). The end of the cell's output is kept on the run.

| Option | What it does |
|---|---|
| `--name`, `-n` | Name of the run. Default: the cell's first comment line, else "notebook cell N". |
| `--group`, `-g` | Group, e.g. a sweep name. |
| `--why`, `-m` | Why you run it. |
| `--config`, `-c KEY=VALUE` | A setting (repeat). Values are read as JSON when they can be (`0.1`, `true`). |
| `--seed N` | The random seed. |
| `--in REF` | An input, e.g. `dataset:era5` (repeat). |
| `--save GLOB` | After the cell, keep these files on the run (repeat). |
| `--stage` | Stage of the step (default `train`). |
| `--log-printed` | Log printed lines like `rmse=0.12` as metrics. |
| `--no-output` | Do not keep the end of the output. |
| `--project`, `-p` | Another project. |
| `--offline` | Only write to the local outbox. |

With `--log-printed`, a printed line counts only when it is made of `name=value` (or
`name: value`) pairs with numbers, for example `rmse=0.12` or `epoch=3 loss=0.41, acc: 0.9`. A line
with other words (`Epoch 3 done, loss=0.4`) is skipped. A later value of the same name wins.

An example notebook: [examples/notebook_quickstart.ipynb](../examples/notebook_quickstart.ipynb).

## No network

When Cairn cannot be reached (no network on a compute node, a deploy, a 502/503/504 or 429), the
code still runs and every record waits in the **local outbox**: the same files and folder as the
`cairn` CLI (`$CAIRN_OUTBOX`, default `~/.cache/cairn/outbox/<project>/`, one JSON file per call;
see [No network on the compute node](cli.md#no-network-on-the-compute-node)). The client prints:

```
Cairn: not reachable: run done, kept in the local outbox (5 records). Send it with: cairn sync
```

Send the records later, in one of three ways:

- `cairn sync` (the CLI, e.g. on the login node, with the same login);
- `python -m cairn_client sync` (on a machine with only the client; `python -m cairn_client status`
  lists what waits);
- `cairn.sync()` in Python.

The next `cairn.run(...)` also tries to send what waits first (about 2 seconds at most).
A create is never made twice: every create has a `client_key`. Records keep a fingerprint of the
token that wrote them, never the token; they are sent only with that same token, and only to the
server they were made for. `CAIRN_OFFLINE=1` (or `offline=True`) skips the network try.

The client cannot import the CLI's outbox code (it needs the server packages), so it has a small
copy of the file format, the writer and the replay (`clients/python/src/cairn_client/_outbox.py`).
Its tests check that the real `cairn sync` sends the client's files.

## How it differs from `cairn run`

- No "same run exists?" question before a run; use `client_key` when a rerun must not make a
  second run.
- No Slurm requeue handling and no "running" file: if the kernel or the job is killed, the run is
  "Lost?" after 30 minutes without a sign of life (the CLI can record the end of a SIGKILLed job).
- No W&B / MLflow link scan in the output.
- Settings come from `config=` (or `--config`), not from a command line.
- The work session of a notebook shows on the Agents & tokens page like a CLI session ("cairn CLI").
- `$CAIRN_AGENT` is not read: the client acts with `CAIRN_TOKEN` or the config file's token. To act as
  an agent, set `CAIRN_TOKEN` to that agent's token.

Agents that do not run Python use the MCP tool `register_run` or `cairn run` (see [AGENTS.md](AGENTS.md)).
