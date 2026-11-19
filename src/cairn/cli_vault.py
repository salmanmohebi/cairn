"""Module S: `cairn vault ...` commands (SPEC-V2 S.3): export, rebuild, import, status, lint,
migrate-format (SPEC-V2 S.5: the one-time move to the frozen file format).

Registered in cairn/cli.py as the `vault` sub-app. These commands run on the server machine
against the database and CAIRN_VAULT_DIR (like `python -m cairn.manage`), not over the API.
"""

from __future__ import annotations

import json
from pathlib import Path

import typer
from sqlalchemy import select

vault_app = typer.Typer(
    help="Project folders (Markdown files in git): export, rebuild, import.",
    no_args_is_help=True,
)

PROJECT_OPT = typer.Option(None, "--project", "-p", help="Project slug (default: all projects).")


def _setup() -> None:
    from cairn.app import init_database
    from cairn.config import get_settings, set_settings

    settings = get_settings()
    set_settings(settings)
    init_database(settings)


def _projects(db, slug: str | None):  # noqa: ANN001, ANN202
    from cairn.models import Project

    stmt = select(Project).order_by(Project.slug)
    if slug:
        stmt = stmt.where(Project.slug == slug)
    rows = list(db.scalars(stmt))
    if slug and not rows:
        typer.echo(f"No project with the slug '{slug}'.", err=True)
        raise typer.Exit(1)
    return rows


@vault_app.command("export")
def export(project: str | None = PROJECT_OPT) -> None:
    """Write every project file from the database (safe to run again)."""
    from cairn.db import session_scope
    from cairn.vault import engine, flush_commits, reader

    _setup()
    try:
        engine.acquire_owner(wait=5.0)
    except engine.VaultBusy as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    try:
        with session_scope() as db:
            slugs = [p.slug for p in _projects(db, project)]
        for slug in slugs:
            with session_scope(write=True) as db:
                p = _projects(db, slug)[0]
                out = reader.export_project(db, p)
            typer.echo(f"{slug}: {out['written']} files written -> {out['dir']}")
        flush_commits()
    finally:
        engine.release_owner()


@vault_app.command("rebuild")
def rebuild(project: str | None = PROJECT_OPT) -> None:
    """Rebuild the database index from the project folders (the files win)."""
    from cairn.vault import engine

    _setup()
    try:
        engine.acquire_owner(wait=5.0)
    except engine.VaultBusy as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    try:
        _rebuild_all(project)
    finally:
        engine.release_owner()


def _rebuild_all(project: str | None) -> None:
    from cairn.db import session_scope
    from cairn.vault import engine, reader

    with session_scope() as db:
        from cairn.models import Project

        stmt = select(Project.slug).order_by(Project.slug)
        if project:
            stmt = stmt.where(Project.slug == project)
        slugs = list(db.scalars(stmt))
        # folders whose project is not in the database (a deleted or new database)
        orphans = [d for d in reader.orphan_folders(db) if not project or d.name == project]
    if project and not slugs and not orphans:
        typer.echo(f"No project with the slug '{project}' and no folder for it.", err=True)
        raise typer.Exit(1)
    if not slugs and not orphans:
        typer.echo(f"No projects in the database and no project folders in {engine.vault_root()}.")
        return
    failed = False
    for pdir in orphans:
        try:
            with session_scope(write=True) as db, engine.mode(db, "off"):
                report = reader.import_folder(db, pdir, pdir.name)
        except ValueError as exc:
            typer.echo(f"{pdir.name}: could not read the folder: {exc}", err=True)
            failed = True
            continue
        typer.echo(f"{pdir.name}: not in the database; read from the folder.")
        failed = _report(pdir.name, report) or failed
    for slug in slugs:
        pdir = engine.project_dir(slug)
        if not (pdir / "project.md").exists():
            typer.echo(f"{slug}: no folder yet (run 'cairn vault export' first)")
            continue
        with session_scope(write=True) as db:
            p = _projects(db, slug)[0]
            report = reader.rebuild_project(db, pdir, p)
        failed = _report(slug, report) or failed
    if failed:
        raise typer.Exit(2)


def _report(slug: str, report: dict) -> bool:
    """Print a rebuild report. True when the event log has a problem."""
    ev = report.get("events") or {}
    chain = "ok" if ev.get("ok") else f"{ev.get('bad_lines', 0)} lines could not be read"
    typer.echo(
        f"{slug}: {report['entities']} items from {report['files']} files; "
        f"{ev.get('count', 0)} events (event log {chain}); {len(report['problems'])} problems"
    )
    made = report.get("placeholders") or {}
    if made.get("people") or made.get("agents"):
        typer.echo(
            f"  {made.get('people', 0)} people and {made.get('agents', 0)} agents of this project "
            "were not on this server (people live only in the database). Cairn made placeholder "
            "accounts with their ids and names, so authors, members and votes stay in the files. "
            "They cannot log in: give one a real email and password with "
            "'python -m cairn.manage set-email' and 'set-password'."
        )
    if ev.get("missing_people") or ev.get("missing_agents"):
        typer.echo(
            f"  {ev.get('missing_people', 0)} people and {ev.get('missing_agents', 0)} agents of "
            "this project are not on this server (people live only in the database). Their "
            "items and events have no author, and the hash chain was made again in the "
            "database. To keep them, restore the users and agents tables first."
        )
    if report.get("history") is False:
        typer.echo("  The folder had no git history (or git is off): history starts now.")
    for prob in report["problems"]:
        typer.echo(f"  ! {prob['path']}: {prob['error']}")
    return not ev.get("ok", True)


@vault_app.command("import")
def import_folder(
    path: Path = typer.Argument(..., help="A project folder (with project.md)."),
    slug: str | None = typer.Option(None, "--slug", help="Use another slug for the project."),
) -> None:
    """Copy a project folder (for example from another Cairn) into the vault and read it."""
    from cairn.db import session_scope
    from cairn.vault import engine, reader

    _setup()
    try:
        with session_scope(write=True) as db, engine.mode(db, "off"):
            report = reader.import_folder(db, path, slug)
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Imported {report['project']}" + (" (in place)" if report.get("in_place") else ""))
    _report(report["project"], report)
    typer.echo(
        "Members are taken from project.md; people unknown on this server get placeholder "
        "accounts that cannot log in."
    )


@vault_app.command("status")
def status(
    project: str | None = PROJECT_OPT, as_json: bool = typer.Option(False, "--json")
) -> None:
    """Folder, git state and files with problems, per project."""
    from cairn.db import session_scope
    from cairn.vault import engine, gitops, reader

    _setup()
    out = []
    with session_scope() as db:
        for p in _projects(db, project):
            pdir = engine.project_dir(p.slug)
            out.append(
                {
                    "project": p.slug,
                    "folder": str(pdir),
                    "exists": (pdir / "project.md").exists(),
                    "git": gitops.status(pdir) if pdir.is_dir() else None,
                    "last_commit": gitops.last_commit(pdir) if pdir.is_dir() else None,
                    "remote": p.vault_remote,
                    "problems": reader.problems_of(db, p),
                }
            )
    if as_json:
        typer.echo(json.dumps(out, indent=2))
        return
    for s in out:
        git = s["git"] or {}
        state = (
            "no folder"
            if not s["exists"]
            else (
                "git: " + ("dirty" if git.get("dirty") else "clean")
                if git.get("repo")
                else "no git"
            )
        )
        typer.echo(f"{s['project']}: {s['folder']} ({state})")
        if s["last_commit"]:
            lc = s["last_commit"]
            typer.echo(f"  last commit {lc['sha'][:7]} by {lc['author']}: {lc['message']}")
        if s["remote"]:
            typer.echo(f"  remote: {s['remote']}")
        for prob in s["problems"]:
            typer.echo(f"  ! {prob['path']}: {prob['error']}")


@vault_app.command("lint")
def lint(project: str | None = PROJECT_OPT) -> None:
    """Check every file and print the problems (nothing is changed)."""
    from cairn.db import session_scope
    from cairn.vault import reader

    _setup()
    n = 0
    with session_scope() as db:
        for p in _projects(db, project):
            for prob in reader.lint_project(db, p):
                n += 1
                typer.echo(f"{p.slug}/{prob['path']}: {prob['error']}")
    typer.echo("No problems found." if n == 0 else f"{n} file(s) with problems.")
    if n:
        raise typer.Exit(1)


@vault_app.command("migrate-format")
def migrate_format(project: str | None = PROJECT_OPT) -> None:
    """Move project folders to the file format of SPEC-V2 S.5 (once; safe to run again).

    Steps lose the id in their file name, attachments get date names, every file is written
    again (no cairn_type, by/via, dates, upvotes/downvotes, ...), the event log becomes monthly
    files. One git commit "Migrate file format" per project. Stop the server first (or, while
    it runs, call POST /api/projects/<slug>/vault/migrate-format as an owner).
    """
    from cairn.db import session_scope
    from cairn.vault import engine, reader

    _setup()
    try:
        engine.acquire_owner(wait=5.0)
    except engine.VaultBusy as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    try:
        with session_scope() as db:
            slugs = [p.slug for p in _projects(db, project)]
        for slug in slugs:
            with session_scope(write=True) as db:
                p = _projects(db, slug)[0]
                report = reader.migrate_format(db, p)
            sha = reader.commit_migration(slug)
            if not report["reasons"] and sha is None:
                typer.echo(f"{slug}: already in the new format, nothing to do.")
                continue
            typer.echo(
                f"{slug}: {report['written']} files written, {len(report['renamed'])} renamed, "
                f"{len(report['removed'])} removed"
                + (f"; git commit {sha[:7]} '{reader.MIGRATE_MESSAGE}'" if sha else "")
            )
            for why in report["reasons"]:
                typer.echo(f"  was: {why}")
            for left in report.get("reasons_left") or []:
                typer.echo(f"  ! still: {left}", err=True)
    finally:
        engine.release_owner()
