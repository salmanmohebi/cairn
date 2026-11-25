"""Importers: turn existing material into Cairn entities (SPEC 6.H).

Each importer is a plain function `(db, project, actor, text, options) -> ImportResult` that
does not commit. All are idempotent (re-import matches on natural keys) and record events with
`"source": "import"` in the payload.

| kind     | input text                                   | creates                          |
|----------|----------------------------------------------|----------------------------------|
| minutes  | meeting minutes (Date / Attendees / Notes /   | meetings, tasks, decisions       |
|          | Action items blocks)                         |                                  |
| papers   | reading list, one link per line               | papers (headings become tags)    |
| manifest | cairn.yaml (docs/manifest.md)                 | locations, datasets, pointers,   |
|          |                                              | runs, issues, links              |
| git      | JSON bundle from git_log.collect(repo)        | steps                            |
| hydra    | JSON bundle from hydra.collect(runs_dir)      | runs + folder pointers           |
| runs     | a CSV / TSV table, one run per row            | runs (config, metrics, status)   |

`run_import(...)` runs one importer and records one summary event `import.completed`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from cairn.auth import Actor
from cairn.importers import git_log, hydra, manifest, minutes, papers, runs_table
from cairn.importers.common import ImportFormatError, ImportItem, ImportResult, record
from cairn.models.core import Project

__all__ = [
    "IMPORTERS",
    "ImportFormatError",
    "ImportItem",
    "ImportResult",
    "Importer",
    "record_summary",
    "run_import",
]

ImportFn = Callable[[Session, Project, Actor | None, Any, dict[str, Any] | None], ImportResult]


@dataclass(frozen=True)
class Importer:
    kind: str
    title: str
    description: str
    fn: ImportFn
    options: tuple[str, ...] = ()


IMPORTERS: dict[str, Importer] = {
    "minutes": Importer(
        "minutes",
        "Meeting minutes",
        "Meetings with Date, Attendees, Notes and Action items. Action items become tasks; "
        '"Decision:" lines become decisions.',
        minutes.import_minutes,
    ),
    "papers": Importer(
        "papers",
        "Reading list",
        "One paper link per line (arXiv, DOI, OpenReview or any URL). Headings become tags.",
        papers.import_papers,
        ("fetch",),
    ),
    "manifest": Importer(
        "manifest",
        "Manifest (cairn.yaml)",
        "Locations, datasets with pointers and cards, runs and issues in one YAML file.",
        manifest.import_manifest,
    ),
    "git": Importer(
        "git",
        "Git history",
        "Commits as steps. Made with `cairn import git <repo>` on your machine.",
        git_log.import_git_log,
        ("group", "stage", "no_merges"),
    ),
    "hydra": Importer(
        "hydra",
        "Hydra runs",
        "Hydra run folders as runs with config and a folder pointer. Made with "
        "`cairn import hydra <runs-dir>` on your machine.",
        hydra.import_hydra,
        ("location",),
    ),
    "runs": Importer(
        "runs",
        "Runs table (CSV)",
        "A spreadsheet of past runs as CSV or TSV, one run per row: name, group, status, date, "
        "seed, commit, notes, config.<key> and metric.<name> columns (other number columns are "
        "metrics). `cairn runs export` makes one; importing it again updates, never doubles.",
        runs_table.import_runs_table,
        ("filename",),
    ),
}


def record_summary(
    db: Session, project: Project, actor: Actor | None, kind: str, result: ImportResult
) -> ImportResult:
    """Record one `import.completed` event for a result (when something changed)."""
    result.kind = kind
    if result.created or result.updated:
        record(
            db,
            project,
            actor,
            kind,
            "import.completed",
            "project",
            project.id,
            f"Imported {IMPORTERS[kind].title.lower()}: {result.created} new, "
            f"{result.updated} updated, {result.skipped} unchanged",
            {
                "kind": kind,
                "created": result.created,
                "updated": result.updated,
                "skipped": result.skipped,
                "warnings": len(result.warnings),
            },
        )
    return result


def run_import(
    db: Session,
    project: Project,
    actor: Actor | None,
    kind: str,
    text: Any,
    options: dict[str, Any] | None = None,
) -> ImportResult:
    """Run one importer and record a summary event. Does not commit.

    Raises KeyError for an unknown kind and ImportFormatError for input it cannot read."""
    result = IMPORTERS[kind].fn(db, project, actor, text, options or {})
    return record_summary(db, project, actor, kind, result)
