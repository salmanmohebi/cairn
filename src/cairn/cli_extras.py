"""Module O: extra commands (SPEC-V2 O): `cairn import wandb <entity>/<project> [--group G]`
and the `cairn extras ...` sub-app.

`cairn import wandb` is dispatched here by cairn/cli.py (import_ command): implement
import_wandb(). Other commands go on extras_app.
"""

from __future__ import annotations

import typer

extras_app = typer.Typer(
    help="Extras: Weights & Biases import, weekly digest, templates.", no_args_is_help=True
)


def import_wandb(
    target: str,
    *,
    group: str | None,
    project: str | None,
    dry_run: bool,
    quiet: bool,
) -> None:
    """Create or update Cairn runs from a W&B project ("<entity>/<project>"). Idempotent."""
    typer.secho("cairn import wandb is not available yet.", fg=typer.colors.RED, err=True)
    raise typer.Exit(1)
