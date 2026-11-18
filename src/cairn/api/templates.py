"""Module O3: project and doc templates (SPEC-V2 O). Prefix: /api/templates

Templates are Markdown files in src/cairn/templates/ (see the README there):
  docs/<id>.md      doc templates (front matter: title, description, kind, doc_title, order)
  projects/<id>.md  project templates (front matter: title, description, order, chapters, docs;
                    body = the "Start here" text)

Routes (reading templates needs no login; they hold no project data):
  GET  "/docs"                      list doc templates
  GET  "/docs/{id}"                 one doc template with its body ({date} filled in)
  GET  "/projects"                  list project templates
  GET  "/projects/{id}"             one project template
  POST "/projects/{id}/apply"       apply to a project {project: slug} (editor): fills an empty
                                    Start here, adds the story chapters and the docs. Idempotent:
                                    chapters and docs that already exist are skipped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cairn import entities, search
from cairn.auth import Actor, current_actor
from cairn.db import get_db, next_number
from cairn.enums import STAGES
from cairn.events import record_event
from cairn.models.core import Project
from cairn.models.docs import Doc
from cairn.models.story import Chapter
from cairn.permissions import PROJECT_WIDE, require_project_role

router = APIRouter(tags=["templates"])

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
DOC_KINDS = ("note", "report", "paper", "rebuttal", "readme", "other")
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
_FM = re.compile(r"\A---\n(.*?)\n---\n?(.*)\Z", re.S)


# --------------------------------------------------------------------------- loading


@dataclass(frozen=True)
class DocTemplate:
    id: str
    title: str
    description: str
    kind: str
    doc_title: str
    body: str
    order: int = 100


@dataclass(frozen=True)
class ChapterSpec:
    stage: str
    title: str
    summary: str = ""


@dataclass(frozen=True)
class ProjectTemplate:
    id: str
    title: str
    description: str
    start_here: str
    chapters: tuple[ChapterSpec, ...] = ()
    docs: tuple[str, ...] = ()
    order: int = 100
    extra: dict[str, Any] = field(default_factory=dict)


def _read(path: Path) -> tuple[dict[str, Any], str]:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    m = _FM.match(text)
    if not m:
        return {}, text
    fm = yaml.safe_load(m.group(1)) or {}
    if not isinstance(fm, dict):
        raise ValueError(f"{path.name}: the front matter must be a mapping")
    return fm, m.group(2).lstrip("\n")


@lru_cache(maxsize=4)
def _load(folder: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    base = TEMPLATES_DIR / folder
    for path in sorted(base.glob("*.md")) if base.is_dir() else []:
        tid = path.stem
        if not _ID.match(tid):
            continue
        fm, body = _read(path)
        title = str(fm.get("title") or tid.replace("-", " ").capitalize())
        order = int(fm.get("order") or 100)
        if folder == "docs":
            kind = str(fm.get("kind") or "note")
            out[tid] = DocTemplate(
                id=tid,
                title=title,
                description=str(fm.get("description") or ""),
                kind=kind if kind in DOC_KINDS else "note",
                doc_title=str(fm.get("doc_title") or title),
                body=body,
                order=order,
            )
        else:
            chapters = []
            for ch in fm.get("chapters") or []:
                stage = str(ch.get("stage") or "other")
                chapters.append(
                    ChapterSpec(
                        stage=stage if stage in STAGES else "other",
                        title=str(ch.get("title") or stage.capitalize()),
                        summary=str(ch.get("summary") or ""),
                    )
                )
            out[tid] = ProjectTemplate(
                id=tid,
                title=title,
                description=" ".join(str(fm.get("description") or "").split()),
                start_here=body,
                chapters=tuple(chapters),
                docs=tuple(str(d) for d in fm.get("docs") or []),
                order=order,
            )
    return dict(sorted(out.items(), key=lambda kv: (kv[1].order, kv[0])))


def doc_templates() -> dict[str, DocTemplate]:
    return _load("docs")


def project_templates() -> dict[str, ProjectTemplate]:
    return _load("projects")


def fill(text: str, *, project: str = "", today: date | None = None) -> str:
    """Fill the placeholders {date} and {project}."""
    return text.replace("{date}", (today or date.today()).isoformat()).replace(
        "{project}", project or "This project"
    )


def get_doc_template(tid: str) -> DocTemplate:
    t = doc_templates().get(tid)
    if t is None:
        raise HTTPException(404, "Template not found")
    return t


def get_project_template(tid: str) -> ProjectTemplate:
    t = project_templates().get(tid)
    if t is None:
        raise HTTPException(404, "Template not found")
    return t


# --------------------------------------------------------------------------- schemas


class DocTemplateOut(BaseModel):
    id: str
    title: str
    description: str
    kind: str
    doc_title: str
    body: str | None = None


class ChapterSpecOut(BaseModel):
    stage: str
    title: str
    summary: str


class ProjectTemplateOut(BaseModel):
    id: str
    title: str
    description: str
    chapters: list[ChapterSpecOut]
    docs: list[DocTemplateOut]
    start_here: str | None = None


class ApplyIn(BaseModel):
    project: str = Field(min_length=1, max_length=100)


class ApplyOut(BaseModel):
    template: str
    project: str
    start_here: bool
    chapters: list[dict[str, Any]]
    docs: list[dict[str, Any]]
    skipped: list[str]


def _doc_out(t: DocTemplate, *, body: bool = False, project: str = "") -> DocTemplateOut:
    return DocTemplateOut(
        id=t.id,
        title=t.title,
        description=t.description,
        kind=t.kind,
        doc_title=fill(t.doc_title, project=project),
        body=fill(t.body, project=project) if body else None,
    )


def _project_out(t: ProjectTemplate, *, full: bool = False) -> ProjectTemplateOut:
    docs = doc_templates()
    return ProjectTemplateOut(
        id=t.id,
        title=t.title,
        description=t.description,
        chapters=[
            ChapterSpecOut(stage=c.stage, title=c.title, summary=c.summary) for c in t.chapters
        ],
        docs=[_doc_out(docs[d]) for d in t.docs if d in docs],
        start_here=t.start_here if full else None,
    )


# --------------------------------------------------------------------------- apply


def apply_project_template(
    db: Session, project: Project, actor: Actor, t: ProjectTemplate
) -> ApplyOut:
    """Apply `t` to `project` (no permission check, no commit). Skips what already exists."""
    from cairn.api.docs import create_doc

    skipped: list[str] = []
    filled_start = False
    start_here = fill(t.start_here, project=project.name).strip()
    if start_here and not (project.start_here or "").strip():
        project.start_here = start_here + "\n"
        filled_start = True
        record_event(
            db,
            project.id,
            actor,
            "project.updated",
            "project",
            project.id,
            f'Wrote "Start here" from the template "{t.title}"',
            {"fields": ["start_here"], "template": t.id},
        )
        search.index_entity(
            db,
            project.id,
            "project",
            project.id,
            project.name,
            f"{project.description}\n{project.start_here}",
        )
    elif start_here:
        skipped.append("Start here (already written)")

    chapters_out: list[dict[str, Any]] = []
    have = {
        (c.stage, c.title.lower())
        for c in db.scalars(select(Chapter).where(Chapter.project_id == project.id))
    }
    position = db.scalar(select(func.max(Chapter.position)).where(Chapter.project_id == project.id))
    position = float(position or 0)
    for spec in t.chapters:
        if (spec.stage, spec.title.lower()) in have:
            skipped.append(f"Chapter {spec.title!r} (already there)")
            continue
        position += 1.0
        ch = Chapter(
            project_id=project.id,
            number=next_number(db, Chapter, project.id),
            title=spec.title,
            stage=spec.stage,
            summary=spec.summary,
            status="planned",
            position=position,
            **actor.creator_fields(),
        )
        db.add(ch)
        db.flush()
        record_event(
            db,
            project.id,
            actor,
            "chapter.created",
            "chapter",
            ch.id,
            f'Added chapter {ch.number} "{ch.title}" to the story',
            {"stage": ch.stage, "number": ch.number, "title": ch.title, "template": t.id},
        )
        search.index_entity(db, project.id, "chapter", ch.id, ch.title, ch.summary)
        chapters_out.append(
            {
                "id": ch.id,
                "number": ch.number,
                "title": ch.title,
                "stage": ch.stage,
                "url": entities.entity_url(db, project.slug, "chapter", ch),
            }
        )

    docs_out: list[dict[str, Any]] = []
    templates = doc_templates()
    for did in t.docs:
        dt = templates.get(did)
        if dt is None:
            continue
        # the template name, not doc_title: no date in it, so a second apply finds the doc
        title = dt.title
        taken = db.scalar(
            select(Doc.id).where(
                Doc.project_id == project.id, func.lower(Doc.title) == title.lower()
            )
        )
        if taken:
            skipped.append(f"Doc {title!r} (already there)")
            continue
        doc = create_doc(
            db,
            project,
            actor,
            title=title,
            body=fill(dt.body, project=project.name),
            kind=dt.kind,
            message=f"From the template {dt.title!r}",
        )
        docs_out.append(
            {
                "id": doc.id,
                "title": doc.title,
                "kind": doc.kind,
                "url": entities.entity_url(db, project.slug, "doc", doc),
            }
        )
    return ApplyOut(
        template=t.id,
        project=project.slug,
        start_here=filled_start,
        chapters=chapters_out,
        docs=docs_out,
        skipped=skipped,
    )


# --------------------------------------------------------------------------- routes


@router.get("/docs", response_model=list[DocTemplateOut])
def list_doc_templates() -> list[DocTemplateOut]:
    return [_doc_out(t) for t in doc_templates().values()]


@router.get("/docs/{tid}", response_model=DocTemplateOut)
def get_doc_template_route(tid: str, project: str | None = None) -> DocTemplateOut:
    return _doc_out(get_doc_template(tid), body=True, project=project or "")


@router.get("/projects", response_model=list[ProjectTemplateOut])
def list_project_templates() -> list[ProjectTemplateOut]:
    return [_project_out(t) for t in project_templates().values()]


@router.get("/projects/{tid}", response_model=ProjectTemplateOut)
def get_project_template_route(tid: str) -> ProjectTemplateOut:
    return _project_out(get_project_template(tid), full=True)


@router.post("/projects/{tid}/apply", response_model=ApplyOut)
def apply_project_template_route(
    tid: str,
    data: ApplyIn,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> ApplyOut:
    t = get_project_template(tid)
    project = require_project_role(db, data.project, actor, "editor", section=PROJECT_WIDE)
    out = apply_project_template(db, project, actor, t)
    db.commit()
    return out
