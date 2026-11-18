"""Module O: extra commands (SPEC-V2 O): `cairn import wandb <entity>/<project> [--group G]`
and the `cairn extras ...` sub-app.

`cairn import wandb` is dispatched here by cairn/cli.py (import_ command). The W&B calls are made
by the Cairn server with your stored W&B key (Account settings), or with WANDB_API_KEY from your
shell, which is sent once and never stored.

    cairn import wandb my-team/snow-model --group sweep-3
    cairn extras digest --since 2026-11-11          # the weekly digest as Markdown
    cairn extras digest --save                      # ... and save it as a doc
    cairn extras templates                          # list the doc and project templates
"""

from __future__ import annotations

import os
from typing import Annotated, Any

import httpx
import typer

extras_app = typer.Typer(
    help="Extras: Weights & Biases import, weekly digest, templates.", no_args_is_help=True
)


def _cli() -> Any:
    from cairn import cli  # late import: cairn.cli imports this module

    return cli


def import_wandb(
    target: str,
    *,
    group: str | None,
    project: str | None,
    dry_run: bool,
    quiet: bool,
) -> None:
    """Create or update Cairn runs from a W&B project ("<entity>/<project>"). Idempotent."""
    cli = _cli()
    target = target.strip().strip("/")
    if target.count("/") < 1 and not target.startswith("http"):
        cli.fail("Give the W&B project as <entity>/<project>, for example my-team/snow-model")
    api, slug = cli.connection(project)
    body: dict[str, Any] = {"target": target, "dry_run": dry_run}
    if group:
        body["group"] = group
    key = os.environ.get("WANDB_API_KEY", "").strip()
    if key:
        body["api_key"] = key
    res = cli.call(lambda: api.post(cli.proj(slug, "/wandb/import"), json=body))
    if not quiet:
        for item in res["items"]:
            if item["action"] == "skipped":
                continue
            typer.echo(f"  {item['action']:<8} run       {item['title']}")
    for w in res["warnings"]:
        typer.secho(f"  warning: {w}", fg=typer.colors.YELLOW)
    prefix = "Dry run (nothing saved): would import" if res["dry_run"] else "Imported"
    typer.echo(
        f"{prefix} {res['created']} new, {res['updated']} updated, {res['skipped']} unchanged."
    )


@extras_app.command("digest")
def digest(
    since: Annotated[str | None, typer.Option(help="First day, e.g. 2026-11-11")] = None,
    until: Annotated[str | None, typer.Option(help="Last day (default: today)")] = None,
    days: Annotated[int | None, typer.Option(help="Length of the period (default 7)")] = None,
    save: Annotated[bool, typer.Option("--save", help="Also save it as a doc")] = False,
    project: Annotated[
        str | None, typer.Option("--project", "-p", help="Project slug (default: from config)")
    ] = None,
) -> None:
    """Print what happened in the project (default: the last 7 days) as Markdown."""
    cli = _cli()
    api, slug = cli.connection(project)
    params = {k: v for k, v in {"since": since, "until": until, "days": days}.items() if v}
    try:
        r = api.client.get(cli.proj(slug, "/digest/markdown"), params=params)
    except httpx.HTTPError as e:
        cli.fail(f"Cannot reach {api.url}: {e}")
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail")
        except ValueError:
            detail = r.reason_phrase
        cli.fail(f"{r.status_code}: {detail}")
    typer.echo(r.text, nl=False)
    if save:
        d = cli.call(lambda: api.get(cli.proj(slug, "/digest"), params=params))
        doc = cli.call(
            lambda: api.post(
                cli.proj(slug, "/digest/doc"), json={"since": d["since"], "until": d["until"]}
            )
        )
        typer.echo(f"Saved as doc: {cli.link(api, doc['url'])}")


@extras_app.command("templates")
def templates() -> None:
    """List the doc and project templates."""
    cli = _cli()
    api, _slug = cli.connection(need_project=False)
    docs = cli.call(lambda: api.get("/api/templates/docs"))
    projects = cli.call(lambda: api.get("/api/templates/projects"))
    typer.echo("Project templates:")
    for t in projects:
        typer.echo(f"  {t['id']:<20} {t['title']}: {t['description']}")
    typer.echo("Doc templates:")
    for t in docs:
        typer.echo(f"  {t['id']:<20} {t['title']}: {t['description']}")
