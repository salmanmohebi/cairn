"""`cairn export` and `cairn handover` (release 0.2.0, lane B).

    cairn export [-o FILE.zip] [--history] [-p PROJECT]
        Download the project folder as a .zip (members only). --history adds the git history
        (a git bundle), tables/runs.csv, tables/results.csv, papers.bib and a README with the
        restore steps. The download is streamed to the file, never held in memory.

    cairn handover PERSON [-p PROJECT] [--json]
        List the open work of a member: tasks, data issues, ideas, running steps, datasets,
        unchecked results and agent tokens (the MCP tool `handover` gives the same list).

    cairn handover PERSON --to PERSON [--remove] [--stop-steps] [--yes]
        Hand it over to another member in one action (owners, or the person themselves; a
        personal token, not an agent token). --remove also removes PERSON from the project.

PERSON is a handle (lena or @lena), an email or a user id; "me" is you. `cairn.cli` registers
this module (`register(app)`).
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Annotated, Any

import typer

ProjectOpt = Annotated[
    str | None, typer.Option("--project", "-p", help="Project slug (default: from config)")
]


def _cli() -> Any:
    from cairn import cli

    return cli


def _size(n: int) -> str:
    size = float(n)
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{int(size)} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} bytes"


def export(
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Where to save the .zip (default: <project>.zip)"),
    ] = None,
    history: Annotated[
        bool,
        typer.Option(
            "--history",
            help="Also the git history (bundle), runs and results as CSV, papers as BibTeX",
        ),
    ] = False,
    project: ProjectOpt = None,
) -> None:
    """Download the project as a .zip (members only). --history makes it a full copy you can
    restore: see the README.md inside."""
    import httpx

    cli = _cli()
    api, slug = cli.connection(project)
    name = f"{slug}-with-history.zip" if history else f"{slug}.zip"
    dest = output or Path(name)
    if dest.is_dir():
        dest = dest / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    path = cli.proj(slug, "/export.zip")
    params = {"history": "1"} if history else None
    fd, tmp_name = tempfile.mkstemp(prefix=".cairn-export-", suffix=".zip", dir=dest.parent)
    tmp = Path(tmp_name)
    total = 0
    try:
        with os.fdopen(fd, "wb") as fh:
            try:
                with api.client.stream("GET", path, params=params, timeout=None) as r:
                    if r.status_code >= 400:
                        r.read()
                        try:
                            detail = r.json().get("detail")
                        except ValueError:
                            detail = None
                        cli.fail(f"{r.status_code}: {detail or r.reason_phrase}")
                    for chunk in r.iter_bytes():
                        fh.write(chunk)
                        total += len(chunk)
            except httpx.HTTPError as e:
                cli.fail(f"Cannot reach {api.url}: {e}")
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    what = "with history, tables and papers" if history else "the project folder"
    typer.echo(f"Saved {dest} ({_size(total)}, {what}).")
    if history:
        typer.echo("Restore steps: README.md in the .zip.")


def _print_list(out: dict[str, Any]) -> None:
    typer.echo(out.get("text") or out.get("summary") or "")
    targets = out.get("targets") or []
    if out.get("total") and targets:
        names = ", ".join(t["name"] for t in targets)
        typer.echo(f"Can take over: {names}")


def handover(
    person: Annotated[str, typer.Argument(help='Handle, email or user id ("me" for you)')],
    to: Annotated[
        str | None, typer.Option("--to", help="The member who takes over (handle or email)")
    ] = None,
    remove: Annotated[
        bool, typer.Option("--remove", help="Also remove PERSON from the project")
    ] = False,
    stop_steps: Annotated[
        bool, typer.Option("--stop-steps", help="Mark their running steps abandoned")
    ] = False,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Do not ask")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON")] = False,
    project: ProjectOpt = None,
) -> None:
    """List the open work of a member, or hand it over to another member with --to."""
    cli = _cli()
    api, slug = cli.connection(project)
    key = person
    if person.strip().lower() == "me":
        me = cli.call(lambda: api.get("/api/me"))
        key = ((me or {}).get("user") or {}).get("id") or person
    base = cli.proj(slug, f"/members/{key}/handover")
    out = cli.call(lambda: api.get(base))
    if not to:
        if as_json:
            typer.echo(json.dumps(out, indent=2))
        else:
            _print_list(out)
        return
    name = (out.get("person") or {}).get("name") or person
    if not as_json:
        _print_list(out)
    if not yes:
        steps = " (running steps are marked abandoned)" if stop_steps else ""
        also = f" and remove {name}" if remove else ""
        typer.confirm(f"Hand over the open work of {name} to {to}{steps}{also}?", abort=True)
    body = {"to": to, "stop_steps": stop_steps, "remove": remove}
    res = cli.call(lambda: api.post(base, json=body))
    if as_json:
        typer.echo(json.dumps(res, indent=2))
        return
    typer.echo(res.get("message", "Done."))
    doc = res.get("doc")
    if doc:
        typer.echo(f"Handover doc: {doc.get('title')} {cli.link(api, doc.get('url', ''))}")


def register(app: typer.Typer) -> None:
    app.command("export")(export)
    app.command("handover")(handover)
