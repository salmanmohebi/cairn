"""Module H: the `cairn` command line tool (Typer). Talks to the API with a token.

TODO(module H): login, run, step log, log, issue report, import ..., check.
"""

from __future__ import annotations

import typer

from cairn import __version__

app = typer.Typer(
    help="Cairn: a shared space for research teams and their agents.", no_args_is_help=True
)


@app.command()
def version() -> None:
    """Print the Cairn version."""
    typer.echo(__version__)


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8810, reload: bool = False) -> None:
    """Run the Cairn server."""
    import uvicorn

    uvicorn.run("cairn.app:create_app", factory=True, host=host, port=port, reload=reload)


if __name__ == "__main__":
    app()
