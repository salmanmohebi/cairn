"""`cairn runs`: find runs from the terminal (night build, lane B, item 4).

    cairn runs [ls] [--where "lr<0.01 val_rmse<0.2"] [--group G] [--status failed]
               [--sort -val_loss] [--limit 50] [--json | --csv]
    cairn runs export -o runs.csv [--where ...] [--group G] [--fold]
    cairn runs --group G --wait [--timeout 12h] [--every 60]

The query is the one of GET /runs?where= (cairn.experiments.parse_run_query), the MCP tool
`find_runs` and the web runs box, so all three give the same rows. `--wait` polls until no run of
the group is planned or running, prints the table, and exits 1 when a run failed (for an agent
that waits in a background shell). `cairn.cli` registers this module (`register(app)`).
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Annotated, Any

import typer

runs_app = typer.Typer(
    help="Find runs with a query, export them as CSV, or wait for a sweep to finish.",
    no_args_is_help=False,
)

WhereOpt = Annotated[
    str | None,
    typer.Option(
        "--where", "-w", help='A run query, e.g. "lr<0.01 val_rmse<0.2 status=done data:era5"'
    ),
]
GroupOpt = Annotated[str | None, typer.Option("--group", "-g", help="Only this run group")]
StatusOpt = Annotated[
    str | None, typer.Option("--status", "-s", help="Only these statuses, e.g. failed")
]
SortOpt = Annotated[
    str,
    typer.Option(
        "--sort", help="new | old | name | METRIC (best first) | -METRIC (reverse), e.g. -val_loss"
    ),
]
LimitOpt = Annotated[int, typer.Option("--limit", "-n", min=1, max=500, help="Rows to show")]
ProjectOpt = Annotated[
    str | None, typer.Option("--project", "-p", help="Project slug (default: from config)")
]


def _cli() -> Any:
    from cairn import cli

    return cli


def _sort_param(sort: str) -> str:
    s = (sort or "new").strip()
    if s in ("new", "old", "name") or s.lstrip("-").startswith("metric:"):
        return s
    rev = s.startswith("-")
    return ("-" if rev else "") + "metric:" + s.lstrip("-")


def _params(
    where: str | None, group: str | None, status: str | None, sort: str, limit: int
) -> dict[str, Any]:
    p: dict[str, Any] = {"sort": _sort_param(sort), "limit": limit, "columns": "varying"}
    if where:
        p["where"] = where
    if group:
        p["group"] = group
    if status:
        p["status"] = status
    return p


def _fmt(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return f"{v:.4g}"
    if isinstance(v, (dict, list)):
        return json.dumps(v, default=str)
    return str(v)


def _flat(value: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, dict) and v:
                out.update(_flat(v, key))
            else:
                out[key] = v
        return out
    return {prefix: value} if prefix else {}


def _metric_keys(items: list[dict[str, Any]], n: int = 3) -> list[str]:
    count: dict[str, int] = {}
    for r in items:
        for k, v in (r.get("metrics") or {}).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                count[k] = count.get(k, 0) + 1
    return [k for k, _ in sorted(count.items(), key=lambda kv: (-kv[1], kv[0]))[:n]]


def print_table(items: list[dict[str, Any]], varying: list[str], total: int) -> None:
    if not items:
        typer.echo("No runs match.")
        return
    conf_keys = varying[:4]
    met_keys = _metric_keys(items)
    head = ["id", "name", "group", "status", "seed", *conf_keys, *met_keys]
    rows = []
    for r in items:
        conf = _flat(r.get("config") or {})
        status = "lost?" if r.get("lost") else r.get("status", "")
        rows.append(
            [
                r["id"],
                (r.get("name") or "")[:40],
                (r.get("group") or "")[:24],
                status,
                _fmt(r.get("seed")),
                *[_fmt(conf.get(k)) for k in conf_keys],
                *[_fmt((r.get("metrics") or {}).get(k)) for k in met_keys],
            ]
        )
    widths = [max(len(str(x)) for x in col) for col in zip(head, *rows, strict=False)]
    typer.echo("  ".join(h.ljust(w) for h, w in zip(head, widths, strict=False)).rstrip())
    for row in rows:
        typer.echo("  ".join(str(x).ljust(w) for x, w in zip(row, widths, strict=False)).rstrip())
    if total > len(items):
        typer.echo(f"({len(items)} of {total} runs; use --limit or a narrower --where)")


def _fetch(api: Any, slug: str, params: dict[str, Any]) -> dict[str, Any]:
    cli = _cli()
    return cli.call(lambda: api.get(cli.proj(slug, "/runs"), params=params))


def _show(
    project: str | None,
    where: str | None,
    group: str | None,
    status: str | None,
    sort: str,
    limit: int,
    as_json: bool,
    as_csv: bool,
) -> dict[str, Any]:
    cli = _cli()
    api, slug = cli.connection(project)
    if as_csv:
        params = _params(where, group, status, sort, limit)
        params.pop("limit")
        params.pop("columns")
        params["format"] = "csv"
        typer.echo(cli.call(lambda: api.text(cli.proj(slug, "/runs"), params=params)), nl=False)
        return {}
    page = _fetch(api, slug, _params(where, group, status, sort, limit))
    if as_json:
        typer.echo(json.dumps(page, indent=2, default=str))
    else:
        print_table(page.get("items", []), page.get("varying_config", []), page.get("total", 0))
    return page


_DUR = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([smhd]?)\s*$", re.I)


def parse_duration(text: str) -> float:
    """ "12h" -> 43200 seconds; "90" -> 90 seconds; "30m", "2d"."""
    m = _DUR.match(text or "")
    if m is None:
        raise typer.BadParameter(f"{text!r}: use a number with s, m, h or d (e.g. 12h)")
    n, unit = float(m.group(1)), (m.group(2) or "s").lower()
    return n * {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit]


WAIT_PAGE = 500  # the server's largest page
WAIT_MAX_ROWS = 100_000


def _all_items(api: Any, slug: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    """Every run that matches `params`, page by page (not only the newest page)."""
    out: list[dict[str, Any]] = []
    while len(out) < WAIT_MAX_ROWS:
        page = _fetch(api, slug, {**params, "limit": WAIT_PAGE, "offset": len(out)})
        items = page.get("items", []) or []
        out += items
        if not items or len(out) >= int(page.get("total", 0) or 0):
            break
    return out


def _bad_ids(api: Any, slug: str, base: dict[str, Any]) -> set[str]:
    """Ids of the matching runs that failed, or that are lost (running, no sign of life)."""
    failed = _all_items(api, slug, {**base, "status": "failed"})
    running = _all_items(api, slug, {**base, "status": "running"})
    return {r["id"] for r in failed} | {r["id"] for r in running if r.get("lost")}


def wait_for_group(
    project: str | None,
    group: str | None,
    where: str | None,
    timeout: str,
    every: float,
    *,
    sleep: Any = time.sleep,
) -> int:
    """Poll until no matching run is planned or running. Returns the exit code: 0 all done,
    1 a run failed (or is lost), 2 the timeout passed. Every matching run counts (all pages).
    When runs were still open at the start, runs that had failed before the wait do not count
    (a group used again); when none was open, the exit code tells how the whole group went."""
    cli = _cli()
    if not group and not where:
        cli.fail("--wait needs --group (or --where) to know which runs to wait for.")
    api, slug = cli.connection(project)
    limit_s = parse_duration(timeout)
    start = time.monotonic()
    base: dict[str, Any] = {}
    if group:
        base["group"] = group
    if where:
        base["where"] = where
    first = True
    before: set[str] | None = None
    while True:
        params = {**base, "status": "planned,running"}
        page = _fetch(api, slug, {**params, "limit": WAIT_PAGE})
        items = page.get("items", []) or []
        total = int(page.get("total", 0) or 0)
        if total > len(items):
            items = _all_items(api, slug, params)
        lost = sum(1 for r in items if r.get("lost"))
        open_n = total - lost  # a lost run will not finish by itself
        if first:
            # what had failed already: a group used again keeps its old failures out
            before = _bad_ids(api, slug, base) if open_n > 0 else None
        if open_n <= 0:
            break
        if time.monotonic() - start > limit_s:
            typer.secho(
                f"Timeout: {open_n} run(s) still planned or running after {timeout}.",
                fg=typer.colors.YELLOW,
                err=True,
            )
            return 2
        if first:
            typer.echo(f"Waiting for {open_n} run(s) to finish (checking every {every:g} s)...")
            first = False
        sleep(every)
    page = _fetch(api, slug, {**base, "limit": 200, "columns": "varying", "sort": "new"})
    print_table(page.get("items", []), page.get("varying_config", []), page.get("total", 0))
    bad = _bad_ids(api, slug, base)
    old = len(bad & before) if before is not None else 0
    if before is not None:
        bad -= before
    if old:
        typer.echo(f"{old} run(s) had failed before the wait; they do not count.")
    if bad:
        typer.secho(f"{len(bad)} run(s) failed or lost.", fg=typer.colors.RED, err=True)
        return 1
    typer.echo("All runs finished.")
    return 0


@runs_app.callback(invoke_without_command=True)
def runs_main(
    ctx: typer.Context,
    where: WhereOpt = None,
    group: GroupOpt = None,
    status: StatusOpt = None,
    sort: SortOpt = "new",
    limit: LimitOpt = 50,
    as_json: Annotated[bool, typer.Option("--json", help="Print the JSON answer")] = False,
    as_csv: Annotated[bool, typer.Option("--csv", help="Print CSV (all matching runs)")] = False,
    wait: Annotated[
        bool, typer.Option("--wait", help="Wait until no run of the group is planned or running")
    ] = False,
    timeout: Annotated[str, typer.Option("--timeout", help="--wait: give up after this")] = "12h",
    every: Annotated[float, typer.Option("--every", min=1, help="--wait: seconds per check")] = 60,
    project: ProjectOpt = None,
) -> None:
    """Find runs (same query as the web runs box and the MCP tool find_runs)."""
    if ctx.invoked_subcommand is not None:
        return
    if wait:
        raise typer.Exit(wait_for_group(project, group, where, timeout, every))
    _show(project, where, group, status, sort, limit, as_json, as_csv)


@runs_app.command("ls")
def runs_ls(
    where: WhereOpt = None,
    group: GroupOpt = None,
    status: StatusOpt = None,
    sort: SortOpt = "new",
    limit: LimitOpt = 50,
    as_json: Annotated[bool, typer.Option("--json", help="Print the JSON answer")] = False,
    as_csv: Annotated[bool, typer.Option("--csv", help="Print CSV (all matching runs)")] = False,
    project: ProjectOpt = None,
) -> None:
    """List runs that match a query."""
    _show(project, where, group, status, sort, limit, as_json, as_csv)


@runs_app.command("export")
def runs_export(
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="File to write (default: print)")
    ] = None,
    where: WhereOpt = None,
    group: GroupOpt = None,
    status: StatusOpt = None,
    fold: Annotated[bool, typer.Option("--fold", help="Add mean/std per seed group")] = False,
    project: ProjectOpt = None,
) -> None:
    """All matching runs as CSV: id, name, group, status, seed, created, commit, tracker_url,
    config.<key> and metric.<name> columns. Edit it and `cairn import runs` it back."""
    cli = _cli()
    api, slug = cli.connection(project)
    params: dict[str, Any] = {"format": "csv"}
    if where:
        params["where"] = where
    if group:
        params["group"] = group
    if status:
        params["status"] = status
    if fold:
        params["fold"] = "true"
    text = cli.call(lambda: api.text(cli.proj(slug, "/runs"), params=params))
    if output is None:
        typer.echo(text, nl=False)
        return
    output.write_text(text, encoding="utf-8")
    n = max(0, len(text.splitlines()) - 1)
    typer.echo(f"Wrote {n} run(s) to {output}")


def register(app: typer.Typer) -> None:
    """Called by cairn.cli: adds `cairn runs`."""
    app.add_typer(runs_app, name="runs")
