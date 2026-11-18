"""Module S: `cairn vault ...` commands (SPEC-V2 S.3): export, rebuild, import, status.

Registered in cairn/cli.py as the `vault` sub-app. These commands run on the server machine
against the database and CAIRN_VAULT_DIR (like `python -m cairn.manage`), not over the API.
"""

from __future__ import annotations

import typer

vault_app = typer.Typer(
    help="Project folders (Markdown files in git): export, rebuild, import.",
    no_args_is_help=True,
)
