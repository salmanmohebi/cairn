# The Cairn manifest (`cairn.yaml`)

A manifest describes a project's data in one YAML file: where data lives (locations), what it is
(datasets with cards and pointers), what was run on it (runs) and what is wrong with it (issues).
Keep it in your code repository and import it whenever it changes:

```sh
cairn import manifest cairn.yaml            # or --dry-run first
```

Importing is safe to repeat. Things are matched by a natural key and only new or changed things are
written:

| Section | Matched on | Notes |
|---|---|---|
| `locations` | `name` | |
| `datasets` | `slug` (or a slug made from `name`) | |
| pointers | owner + location + `path` | only added, never removed |
| `runs` | `name` | |
| `issues` | `title` (case does not matter) | numbers are given by Cairn |
| links | source + kind + target | only added, never removed |

Fields you write overwrite what is stored. Fields you leave out are not touched, so edits made in
Cairn (for example a longer dataset description) stay unless the manifest sets that field.
Unknown values (for example a typo in `role`) give a warning and a default; the rest still imports.

## Example (fictional)

```yaml
version: 1

# Pointers without their own "location" use this one.
default_location: demo-store

locations:
  - name: demo-store
    kind: hpc                     # hpc, s3, hf, http, share, git, local, other
    root: /store/demo/snow        # the folder on the cluster
    env_var: SNOW_DATA_ROOT       # if set where the checker runs, it wins over root
    access_note: Needs the demo-data group.
  - name: public-mirror
    kind: http
    root: https://data.example.org/snow

datasets:
  - name: Reanalysis hourly (demo)
    slug: reanalysis-hourly
    role: input                   # input, target, auxiliary, derived, output, other
    source_url: https://data.example.org/reanalysis
    license: CC-BY-4.0
    version: "5"
    pointers:
      - {path: reanalysis/hourly.zarr, kind: zarr}

  - name: Snow cover (daily, 1 km)
    slug: snow-daily
    role: target
    status: active                # active, legacy, deprecated
    description: |
      Daily snow cover fraction for the demo region, regridded to 1 km.
    card:                         # free-form, Croissant-like fields
      variables: [snow_cover]
      units: {snow_cover: "%"}
      temporal_coverage: 2000-01-01/2020-12-31
      spatial_coverage: Demo Alps box
      resolution: 1 km, daily
      known_limitations: Cloud gaps in winter months.
    derived_from: [reanalysis-hourly]     # lineage: this dataset was made from these
    pointers:
      - path: snow/daily.zarr
        kind: zarr                # file, dir, zarr, parquet, netcdf, geotiff, table, url, other
        note: Main copy.
      - raw/snow/*.nc             # a plain string is a path; globs are fine
      - path: snow_daily_v2.zarr
        location: public-mirror
        kind: zarr

runs:
  - name: unet-baseline-01
    group: baseline
    intent: First baseline, to see if a plain U-Net is good enough.
    status: done                  # planned, running, done, failed, discarded
    started_at: 2026-11-01T10:00:00Z
    ended_at: 2026-11-01T16:30:00Z
    config: {model: unet, lr: 0.001, epochs: 40}
    metrics: {rmse: 0.12, bias: -0.01}
    tracker_url: https://tracker.example.org/runs/abc123
    derived_from: [dataset:snow-daily, reanalysis-hourly]
    pointers:
      - {path: runs/unet-baseline-01/checkpoints, kind: dir}

issues:
  - title: Snow cover is 0 over glaciers in 2003
    kind: data_bug                # data_bug, code_bug, question, erratum, other
    severity: high                # low, medium, high, critical
    status: open                  # open, confirmed, fixed, wontfix, closed
    stage: data
    body: All glacier pixels are 0 from March to May 2003.
    workaround: Mask glaciers for 2003.
    affects: [dataset:snow-daily]
```

After this import, the issue's **Impact** tab shows `unet-baseline-01`, because the run was derived
from the affected dataset.

## Reference

### Top level

| Key | Type | Meaning |
|---|---|---|
| `version` | `1` | Format version. Optional; only `1` exists. |
| `default_location` | string | Location name for pointers that do not give one. |
| `locations`, `datasets`, `runs`, `issues` | lists | See below. All are optional. |

YAML anchors and aliases (`&defaults`, `*defaults`, `<<: *defaults`) work, but a manifest may have
at most 200,000 values once they are expanded, and at most 100 levels of nesting. Larger files are
refused, so a tiny file cannot expand into a huge one.

### Location

`name` (required), `kind`, `root`, `env_var`, `access_note`.

### Dataset

`name` (required), `slug`, `role`, `status`, `description` (Markdown), `source_url`, `license`,
`version`, `card` (mapping), `location` (default location for its pointers), `pointers` (list),
`derived_from` (list of refs).

### Pointer

A string (the path) or a mapping: `path` (required), `location`, `kind`, `size_bytes`, `checksum`,
`note`, `meta` (mapping). Pointers whose location is unknown are skipped with a warning. Run
`cairn check` to fill in sizes, times and metadata.

### Run

`name` (required), `group`, `intent` (Markdown: why the run exists), `status`, `config`
(mapping), `metrics` (mapping), `model_summary`, `tracker_url`, `started_at`, `ended_at` (ISO
dates), `location`, `pointers`, `derived_from` (list of refs).

### Issue

`title` (required), `body`, `kind`, `severity`, `status`, `stage`, `workaround`, `affects` (list
of refs).

### Refs

A ref names another entity of the project: `dataset:snow-daily`, `run:unet-baseline-01`,
`issue:3`, `doc:Data plan`. A bare name is looked up as a dataset slug first, then as a run name.
A ref that cannot be found gives a warning and the link is skipped.
