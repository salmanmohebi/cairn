"""`cairn numbers`: the live numbers of a paper as LaTeX macros (functional plan item 10).

    cairn numbers --doc paper-numbers --tex -o numbers.tex [--strict]
    cairn numbers --submission neurips-2026 --json
    cairn numbers --refs "run:unet-v3#val_rmse,result:4#acc"

`--strict` exits with code 2 when a number is stale (not checked, needs a new check, or an open
data issue affects it), so a Makefile stops before it builds the PDF with old numbers. Every
number is still written; stale ones are wrapped in \\cairnStale{...}.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Annotated, Any

import typer

from cairn.cli import call, connection, fail, proj

ProjectOpt = Annotated[
    str | None, typer.Option("--project", "-p", help="Project slug (default: from config)")
]


def numbers(
    doc: Annotated[str | None, typer.Option(help="The doc with the live numbers.")] = None,
    submission: Annotated[str | None, typer.Option(help="A submission (slug or id).")] = None,
    refs: Annotated[
        str | None, typer.Option(help='Refs, e.g. "run:x#rmse,result:3#acc" (comma separated).')
    ] = None,
    tex: Annotated[bool, typer.Option("--tex", help="numbers.tex (the default).")] = False,
    as_json: Annotated[bool, typer.Option("--json", help="JSON instead of LaTeX.")] = False,
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="Write to this file.")
    ] = None,
    strict: Annotated[
        bool, typer.Option("--strict", help="Exit 2 when a number is stale (for a Makefile).")
    ] = False,
    project: ProjectOpt = None,
) -> None:
    """The live numbers of a doc or a submission as LaTeX macros (or JSON), with their trust."""
    given = [x for x in (doc, submission, refs) if (x or "").strip()]
    if len(given) != 1:
        fail("Give exactly one of --doc, --submission or --refs.")
    if tex and as_json:
        fail("Choose --tex or --json.")
    api, slug = connection(project)
    params: dict[str, Any] = {}
    if doc:
        params["doc"] = doc
    elif submission:
        params["submission"] = submission
    else:
        params["refs"] = refs
    data = call(lambda: api.get(proj(slug, "/numbers.json"), params=params)) or {}
    if as_json:
        text = json.dumps(data, indent=2) + "\n"
    else:
        text = call(lambda: api.text(proj(slug, "/numbers.tex"), params=params))
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        # write to a temp file, then move: make never sees half a file
        fd, tmp = tempfile.mkstemp(dir=output.parent, prefix=".numbers-", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, output)
    else:
        typer.echo(text, nl=False)
    stale = [n for n in data.get("numbers") or [] if n.get("stale")]
    count = data.get("count", 0)
    if output is not None:
        typer.echo(f"Wrote {output}: {count} numbers, {len(stale)} stale.", err=True)
    for n in stale[:20]:
        typer.secho(
            f"stale: \\{n.get('macro', '?')} {n['ref']}#{n.get('metric', '')}: {n.get('reason')}",
            fg=typer.colors.YELLOW,
            err=True,
        )
    if strict and stale:
        raise typer.Exit(2)


def register(app: typer.Typer) -> None:
    """Called by cairn.cli: adds `cairn numbers`."""
    app.command("numbers")(numbers)
