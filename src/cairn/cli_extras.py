"""Module O (SPEC-V2 O): `cairn import wandb <entity>/<project> [--group G]`.

`cairn import wandb` is dispatched here by cairn/cli.py (import_ command). The W&B calls are made
by the Cairn server with your stored W&B key (Account settings), or with WANDB_API_KEY from your
shell, which is sent once and never stored.

    cairn import wandb my-team/snow-model --group sweep-3
"""

from __future__ import annotations

import os
from typing import Any

import typer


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
