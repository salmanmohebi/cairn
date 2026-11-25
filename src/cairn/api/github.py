"""Module K: GitHub (SPEC-V2 K). Router prefix "/api".

Your GitHub token (account settings; never returned, only login/scopes/last4/checked_at):
  GET    /api/me/github                 status of your token
  PUT    /api/me/github                 {token}: check it with GitHub (GET /user), then save it encrypted
  POST   /api/me/github/test            check the saved token again
  DELETE /api/me/github                 remove it

Connected repos (section "repos"; read = viewer, change = editor):
  GET    /api/projects/{slug}/repos
  POST   /api/projects/{slug}/repos                         {repo: "owner/name" | URL, why, auto_import_label?, sync?}
  GET    /api/projects/{slug}/repos/{owner}/{name}          details + README + releases
  PATCH  /api/projects/{slug}/repos/{owner}/{name}          {why, default_branch, auto_import_label, use_my_token}
  DELETE /api/projects/{slug}/repos/{owner}/{name}
  POST   /api/projects/{slug}/repos/{owner}/{name}/sync     "Sync now"
  GET    /api/projects/{slug}/repos/{owner}/{name}/items    ?kind=issue|pr&state=open|closed|merged|all&q=&label=
  GET    /api/projects/{slug}/repos/{owner}/{name}/items/{number}
  POST   /api/projects/{slug}/repos/{owner}/{name}/items/{number}/import   {as: issue|task} (idempotent)
  GET    /api/projects/{slug}/repos/{owner}/{name}/commits  with the Cairn steps that log each commit

GitHub issues and Cairn entities:
  GET    /api/projects/{slug}/github/tracked?type=&id=      GitHub issues an entity tracks (+ commit of a step)
  GET    /api/projects/{slug}/github/draft?type=&id=        title + body (Cairn text + back-link) for the modal
  POST   /api/projects/{slug}/github/issues                 {repo, title, body, link_to?: {type, id}}
  GET    /api/projects/{slug}/github/item?key=owner/name#12 one cached GitHub issue or PR

Network calls run with the database lock released (db.released_write_lock); permissions are
checked again afterwards. GitHub issues of a repo that is private on GitHub are shown only to
project members (a public Cairn project does not leak them).
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from cairn import entities
from cairn import github as gh
from cairn.auth import Actor, current_actor, require_user, require_writer
from cairn.config import public_base_url
from cairn.db import PageParams, get_db, page_params, released_write_lock, utcnow
from cairn.events import record_event
from cairn.links import LinkError, add_link
from cairn.models import GhCommit, GhItem, Project, Repo, Step, User, UserSecret
from cairn.permissions import project_role, require_project_role, section_for_entity
from cairn.search import index_entity, remove_entity
from cairn.secrets import encrypt, last4

router = APIRouter(tags=["github"])

SECTION = "repos"
# Cairn entity types the "Create GitHub issue" button is meant for (the API accepts most types)
ISSUE_SOURCE_TYPES = ("issue", "task", "idea", "decision", "finding", "comment")
NOT_LINKABLE = ("project", "repo", "github_issue")


# --------------------------------------------------------------------------- schemas


class TokenIn(BaseModel):
    token: str = Field(min_length=8, max_length=400)

    @field_validator("token")
    @classmethod
    def _clean(cls, v: str) -> str:
        v = v.strip()
        if not v or any(c.isspace() for c in v):
            raise ValueError("Paste the token without spaces.")
        return v


class TokenOut(BaseModel):
    connected: bool
    login: str = ""
    scopes: list[str] = []
    last4: str = ""
    token_kind: str = ""
    checked_at: datetime | None = None
    error: str = ""


class UserRefOut(BaseModel):
    id: str
    name: str


class RepoIn(BaseModel):
    repo: str = Field(min_length=3, max_length=300, description='"owner/name" or a GitHub URL')
    why: str = Field("", max_length=20_000)
    auto_import_label: str | None = Field(None, max_length=50)
    default_branch: str | None = Field(None, max_length=200)
    sync: bool = True


class RepoPatch(BaseModel):
    why: str | None = Field(None, max_length=20_000)
    default_branch: str | None = Field(None, min_length=1, max_length=200)
    # "" or null with the key present turns auto-import off
    auto_import_label: str | None = Field(None, max_length=50)
    use_my_token: bool | None = None


class Counts(BaseModel):
    open_issues: int = 0
    closed_issues: int = 0
    open_prs: int = 0
    closed_prs: int = 0
    commits: int = 0


class RepoOut(BaseModel):
    id: str
    key: str
    owner: str
    name: str
    why: str
    default_branch: str
    url: str
    cairn_url: str
    description: str = ""
    private: bool | None = None
    archived: bool = False
    stars: int = 0
    connected_by: UserRefOut | None = None
    reads_with_token: bool = False
    auto_import_label: str = ""
    last_synced_at: datetime | None = None
    last_error: str = ""
    counts: Counts
    releases: list[dict[str, Any]] = []
    # details only (GET one repo)
    readme: str | None = None
    hidden: bool = False  # private on GitHub and you are not a project member
    created_at: datetime
    created_by: dict[str, Any]


class LinkedEntity(BaseModel):
    type: str
    id: str
    title: str
    url: str
    status: str | None = None
    number: int | None = None


class ItemOut(BaseModel):
    id: str
    key: str
    repo: str
    number: int
    kind: str
    title: str
    state: str
    labels: list[str]
    assignees: list[str]
    author: str
    comments: int
    url: str
    cairn_url: str
    created_at: datetime | None = None
    updated_at: datetime | None = None
    closed_at: datetime | None = None
    body: str | None = None
    tracked_by: list[LinkedEntity] = []


class ItemPage(BaseModel):
    items: list[ItemOut]
    total: int


class StepRef(BaseModel):
    id: str
    title: str
    url: str
    status: str


class CommitOut(BaseModel):
    sha: str
    short_sha: str
    title: str
    message: str
    author: str
    date: datetime | None = None
    url: str
    steps: list[StepRef] = []


class ImportIn(BaseModel):
    as_: Literal["issue", "task"] = Field("issue", alias="as")

    model_config = {"populate_by_name": True}


class ImportOut(BaseModel):
    created: bool
    entity: LinkedEntity
    item: ItemOut


class SyncOut(BaseModel):
    ok: bool
    error: str = ""
    new_items: int = 0
    updated_items: int = 0
    commits: int = 0
    imported: list[dict[str, Any]] = []
    repo: RepoOut


class RefIn(BaseModel):
    type: str = Field(min_length=1, max_length=32)
    id: str = Field(min_length=1, max_length=200)


class CreateIssueIn(BaseModel):
    repo: str = Field(min_length=3, max_length=300)
    title: str = Field(min_length=1, max_length=256)
    body: str = Field("", max_length=60_000)
    link_to: RefIn | None = None

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("Title cannot be empty")
        return v


class CreatedIssueOut(BaseModel):
    item: ItemOut
    linked: LinkedEntity | None = None


class DraftOut(BaseModel):
    title: str
    body: str
    back_link: str


class TrackedCommit(BaseModel):
    sha: str
    short_sha: str
    repo: str
    title: str
    url: str
    repo_url: str


class TrackedItem(BaseModel):
    link_id: str
    key: str
    repo: str
    number: int | None = None
    found: bool
    title: str = ""
    state: str = ""
    kind: str = ""
    url: str
    cairn_url: str = ""
    synced_at: datetime | None = None


class TrackedOut(BaseModel):
    items: list[TrackedItem]
    commits: list[TrackedCommit] = []


# --------------------------------------------------------------------------- helpers


def _http(e: gh.GitHubError, *, own_token: bool = False) -> HTTPException:
    msg = e.message
    if e.kind == "auth" and own_token:
        msg = "GitHub did not accept your token. Update it in Account settings."
    return HTTPException(gh.ERROR_HTTP_STATUS.get(e.kind, 502), msg)


def repo_or_404(db: Session, project: Project, owner: str, name: str) -> Repo:
    repo = entities.get_entity(db, project.id, "repo", f"{owner}/{name}")
    if repo is None:
        raise HTTPException(404, "This repo is not connected to the project")
    return repo


def repo_by_spec(db: Session, project: Project, spec: str) -> Repo:
    try:
        owner, name = gh.parse_repo_spec(spec)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    repo = entities.get_entity(db, project.id, "repo", f"{owner}/{name}")
    if repo is None:
        raise HTTPException(
            404,
            f"The repo {owner}/{name} is not connected to this project. Add it on the Repos page.",
        )
    return repo


def details_hidden(db: Session, project: Project, actor: Actor, repo: Repo) -> bool:
    """Issues, commits and README of a repo that is private on GitHub (or not checked yet) are
    for project members only."""
    if project_role(db, project, actor) is not None:
        return False
    return bool((repo.cache or {}).get("private", True))


HIDDEN_MESSAGE = (
    "This repo is private on GitHub. Only project members can see its issues and commits."
)


def _require_details(db: Session, project: Project, actor: Actor, repo: Repo) -> None:
    if details_hidden(db, project, actor, repo):
        raise HTTPException(404, HIDDEN_MESSAGE)


def _counts(db: Session, repo: Repo) -> Counts:
    c = Counts()
    for kind, state, n in db.execute(
        select(GhItem.kind, GhItem.state, func.count())
        .where(GhItem.repo_id == repo.id)
        .group_by(GhItem.kind, GhItem.state)
    ):
        if kind == "pr":
            if state == "open":
                c.open_prs += n
            else:
                c.closed_prs += n
        elif state == "open":
            c.open_issues += n
        else:
            c.closed_issues += n
    c.commits = db.scalar(select(func.count()).where(GhCommit.repo_id == repo.id)) or 0
    return c


def repo_out(
    db: Session, project: Project, repo: Repo, actor: Actor | None = None, *, detail: bool = False
) -> RepoOut:
    cache = repo.cache or {}
    user = db.get(User, repo.connected_by_user_id) if repo.connected_by_user_id else None
    hidden = actor is not None and details_hidden(db, project, actor, repo)
    has_token = (
        gh.secret_row(db, repo.connected_by_user_id) is not None if user is not None else False
    )
    return RepoOut(
        id=repo.id,
        key=repo.full_name,
        owner=repo.owner,
        name=repo.name,
        why=repo.why or "",
        default_branch=repo.default_branch or "",
        url=str(cache.get("html_url") or gh.repo_html_url(repo.owner, repo.name)),
        cairn_url=entities.entity_url(db, project.slug, "repo", repo),
        description="" if hidden else str(cache.get("description") or ""),
        private=cache.get("private") if "private" in cache else None,
        archived=bool(cache.get("archived")),
        stars=int(cache.get("stars") or 0),
        connected_by=UserRefOut(id=user.id, name=user.name) if user else None,
        reads_with_token=has_token,
        auto_import_label=str((repo.settings or {}).get("auto_import_label") or ""),
        last_synced_at=repo.last_synced_at,
        last_error=repo.last_error or "",
        counts=Counts() if hidden else _counts(db, repo),
        releases=[] if hidden else list(cache.get("releases") or []),
        readme=(None if hidden else cache.get("readme")) if detail else None,
        hidden=hidden,
        created_at=repo.created_at,
        created_by=repo.created_by,
    )


def _linked(db: Session, project: Project, etype: str, row: Any) -> LinkedEntity:
    info = entities.info_for(db, project.slug, etype, row)
    return LinkedEntity(
        type=etype,
        id=row.id,
        title=info.title,
        url=info.url,
        status=info.status,
        number=info.number,
    )


def tracked_by(db: Session, project: Project, items: list[GhItem]) -> dict[str, list[LinkedEntity]]:
    """{item.id: [Cairn entities that track it]}."""
    by_key: dict[str, str] = {}
    for it in items:
        for k in gh.item_keys(it):
            by_key[k] = it.id
    links = gh.tracking_links(db, project.id, by_key.keys())
    refs = [(lk.src_type, lk.src_id) for lk in links]
    infos = entities.resolve_many(db, project, refs)
    out: dict[str, list[LinkedEntity]] = {}
    for lk in links:
        info = infos.get((lk.src_type, lk.src_id))
        if info is None:
            continue
        out.setdefault(by_key[lk.dst_id], []).append(
            LinkedEntity(
                type=info.type,
                id=info.id,
                title=info.title,
                url=info.url,
                status=info.status,
                number=info.number,
            )
        )
    return out


def item_out(
    db: Session,
    project: Project,
    item: GhItem,
    *,
    body: bool = False,
    linked: dict[str, list[LinkedEntity]] | None = None,
) -> ItemOut:
    if linked is None:
        linked = tracked_by(db, project, [item])
    return ItemOut(
        id=item.id,
        key=item.ref_key,
        repo=item.repo.full_name,
        number=item.number,
        kind=item.kind,
        title=item.title,
        state=item.state,
        labels=list(item.labels or []),
        assignees=list(item.assignees or []),
        author=item.author,
        comments=item.comments,
        url=item.url or gh.item_html_url(item.repo.owner, item.repo.name, item.number),
        cairn_url=entities.entity_url(db, project.slug, "github_issue", item),
        created_at=item.gh_created_at,
        updated_at=item.gh_updated_at,
        closed_at=item.gh_closed_at,
        body=item.body if body else None,
        tracked_by=linked.get(item.id, []),
    )


def _step_ref(db: Session, project: Project, step: Step) -> StepRef:
    return StepRef(
        id=step.id,
        title=step.title,
        url=entities.entity_url(db, project.slug, "step", step),
        status=step.status,
    )


def commit_outs(db: Session, project: Project, commits: list[GhCommit]) -> list[CommitOut]:
    steps = gh.steps_for_commits(db, project.id, [c.sha for c in commits])
    return [
        CommitOut(
            sha=c.sha,
            short_sha=gh.short_sha(c.sha),
            title=(c.message or "").split("\n", 1)[0][:300],
            message=c.message or "",
            author=c.author,
            date=c.date,
            url=c.url,
            steps=[_step_ref(db, project, s) for s in steps.get(c.sha, [])],
        )
        for c in commits
    ]


def _event_repo(
    db: Session,
    project: Project,
    actor: Actor,
    kind: str,
    repo: Repo,
    summary: str,
    payload: dict[str, Any] | None = None,
) -> None:
    record_event(
        db,
        project.id,
        actor,
        kind,
        "repo",
        repo.id,
        summary,
        {"repo": repo.full_name, **(payload or {})},
        stage="code",
    )


def _index_repo(db: Session, project: Project, repo: Repo) -> None:
    cache = repo.cache or {}
    # the GitHub description of a private repo is not searchable (search can be public)
    desc = "" if cache.get("private", True) else str(cache.get("description") or "")
    index_entity(
        db, project.id, "repo", repo.id, repo.full_name, "\n".join(x for x in (repo.why, desc) if x)
    )


def _clean_label(value: str | None) -> str:
    return " ".join((value or "").split())[:50]


# --------------------------------------------------------------------------- services (API + MCP)


NOT_CHECKED = (
    "Not checked: GitHub cannot show this repo without a token (it may be private). "
    "Add a GitHub token in Account settings, then press Sync now."
)


def connect_repo(
    db: Session, slug: str, actor: Actor, data: RepoIn
) -> tuple[Project, Repo, gh.SyncResult]:
    """Connect a GitHub repo to a project (editor). Checks the repo with GitHub (with the actor's
    token when they have one) and, with data.sync, fetches its issues, commits and README.
    Commits nothing."""
    project = require_project_role(db, slug, actor, "editor", section=SECTION)
    try:
        owner, name = gh.parse_repo_spec(data.repo)
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    if entities.get_entity(db, project.id, "repo", f"{owner}/{name}") is not None:
        raise HTTPException(409, f"{owner}/{name} is already connected to this project")
    token = gh.token_for_user(db, actor.user_id)
    snap = gh.RepoSnapshot(
        id="",
        project_id=project.id,
        owner=owner,
        name=name,
        default_branch=(data.default_branch or "").strip(),
        etag={},
        token=token,
    )
    with released_write_lock(db):
        fetched = gh.fetch_repo(snap, full=data.sync)
    project = require_project_role(db, slug, actor, "editor", section=SECTION)
    unchecked = (
        fetched.fatal is not None
        and fetched.fatal.kind in ("not_found", "auth", "forbidden")
        and not data.sync
        and not token
    )
    if unchecked:
        # No token and no sync: GitHub cannot show the repo (it may be private). Keep the record,
        # so the project lists its code repos now; a token and "Sync now" fill it in later.
        fetched.etag = {}
    elif fetched.fatal is not None and fetched.fatal.kind in ("not_found", "auth", "forbidden"):
        err = fetched.fatal
        if err.kind == "not_found":
            raise HTTPException(
                404,
                f"GitHub cannot find {owner}/{name}. Check the name. For a private repo, add a "
                "GitHub token that can see it in Account settings.",
            )
        raise _http(err, own_token=bool(token))
    meta = fetched.meta or {}
    owner = meta.get("owner") or owner
    name = meta.get("name") or name
    if entities.get_entity(db, project.id, "repo", f"{owner}/{name}") is not None:
        raise HTTPException(409, f"{owner}/{name} is already connected to this project")
    settings: dict[str, Any] = {}
    label = _clean_label(data.auto_import_label)
    if label:
        settings["auto_import_label"] = label
    repo = Repo(
        project_id=project.id,
        owner=owner,
        name=name,
        why=data.why or "",
        default_branch=(data.default_branch or "").strip() or meta.get("default_branch") or "main",
        connected_by_user_id=actor.user_id,
        settings=settings,
        etag={},
        cache={},
        last_error="",
        **actor.creator_fields(),
    )
    db.add(repo)
    db.flush()
    _event_repo(
        db,
        project,
        actor,
        "repo.connected",
        repo,
        f"Connected GitHub repo {repo.full_name}",
        {"why": repo.why},
    )
    result = gh.apply_sync(db, repo, fetched)
    if unchecked:
        repo.last_error = NOT_CHECKED
        result.error = NOT_CHECKED
    _index_repo(db, project, repo)
    return project, repo, result


def update_repo(db: Session, project: Project, actor: Actor, repo: Repo, data: RepoPatch) -> Repo:
    changed: dict[str, Any] = {}
    fields = data.model_fields_set
    if "why" in fields and data.why is not None and data.why != repo.why:
        repo.why = data.why
        changed["why"] = data.why
    if (
        "default_branch" in fields
        and data.default_branch
        and data.default_branch.strip() != repo.default_branch
    ):
        repo.default_branch = data.default_branch.strip()
        changed["default_branch"] = repo.default_branch
    if "auto_import_label" in fields:
        label = _clean_label(data.auto_import_label)
        settings = dict(repo.settings or {})
        if label != str(settings.get("auto_import_label") or ""):
            if label:
                settings["auto_import_label"] = label
            else:
                settings.pop("auto_import_label", None)
            repo.settings = settings
            changed["auto_import_label"] = label
    if data.use_my_token and repo.connected_by_user_id != actor.user_id:
        repo.connected_by_user_id = actor.user_id
        changed["connected_by"] = actor.user_id
    if changed:
        _event_repo(
            db,
            project,
            actor,
            "repo.updated",
            repo,
            f"Updated GitHub repo {repo.full_name}",
            {"changed": sorted(changed)},
        )
        _index_repo(db, project, repo)
    return repo


def disconnect_repo(db: Session, project: Project, actor: Actor, repo: Repo) -> None:
    _event_repo(
        db, project, actor, "repo.disconnected", repo, f"Disconnected GitHub repo {repo.full_name}"
    )
    for model in (GhItem, GhCommit):
        for row in db.scalars(select(model).where(model.repo_id == repo.id)):
            db.delete(row)
    remove_entity(db, "repo", repo.id)
    db.delete(repo)
    db.flush()


def entity_text(row: Any) -> str:
    """The main Markdown text of a Cairn entity, for a GitHub issue body."""
    parts: list[str] = []
    for col in ("body", "description", "context", "decision", "text", "why", "intent", "notes"):
        val = getattr(row, col, None)
        if isinstance(val, str) and val.strip() and val.strip() not in parts:
            parts.append(val.strip())
    return "\n\n".join(parts)


_CODE_SPANS = re.compile(r"(```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)|`[^`\n]*`)")
# "@name" as Cairn writes mentions (not inside a word or an e-mail address)
_AT_MENTION = re.compile(r"(?<![\w@.+\-/])@(?=[\w])")


def github_safe_text(db: Session, project: Project, text: str) -> str:
    """Cairn text made safe for a GitHub issue draft: "@Lena" mentions lose the "@" (on GitHub
    it would notify whoever owns that login), and [[wikilinks]] become plain text (their label,
    else the item's title). Code is left as it is."""
    from cairn.wikilinks import WIKILINK, WikiRef, normalize_type, resolve_wikilink

    def wiki(m: re.Match[str]) -> str:
        target, label = m.group(1).strip(), (m.group(2) or "").strip()
        if label:
            return label
        etype, key = None, target
        if ":" in target:
            t, k = target.split(":", 1)
            if normalize_type(t):
                etype, key = normalize_type(t), k.strip()
        hit = resolve_wikilink(db, project.id, WikiRef(raw=m.group(0), type=etype, key=key))
        if hit is not None:
            return entities.entity_title(hit[0], hit[1])
        return key

    parts = _CODE_SPANS.split(text or "")
    out = []
    for n, part in enumerate(parts):
        if n % 2 == 1:
            out.append(part)
        else:
            out.append(_AT_MENTION.sub("", WIKILINK.sub(wiki, part)))
    return "".join(out)


def entity_plain_title(etype: str, row: Any) -> str:
    for col in ("title", "name"):
        val = getattr(row, col, None)
        if isinstance(val, str) and val.strip():
            return " ".join(val.split())[:256]
    return entities.entity_title(etype, row)[:256]


def back_link(db: Session, project: Project, etype: str, row: Any) -> str:
    return f"{public_base_url()}{entities.entity_url(db, project.slug, etype, row)}"


def with_back_link(body: str, title: str, url: str) -> str:
    if url in body:
        return body
    line = f"From Cairn: [{title}]({url})"
    return f"{body.rstrip()}\n\n---\n{line}" if body.strip() else line


def resolve_link_target(
    db: Session,
    project: Project,
    actor: Actor,
    ref: RefIn | None,
    role: str = "editor",
    slug: str | None = None,
) -> tuple[str, Any] | None:
    if ref is None:
        return None
    from cairn.wikilinks import normalize_type

    etype = normalize_type(ref.type) or ref.type
    if etype in NOT_LINKABLE or etype not in entities.REGISTRY:
        raise HTTPException(422, f"Cannot link a GitHub issue to a {ref.type}")
    require_project_role(db, slug or project.slug, actor, role, section=section_for_entity(etype))
    row = entities.get_entity(db, project.id, etype, ref.id)
    if row is None:
        raise HTTPException(404, f"{entities.REGISTRY[etype].type.capitalize()} not found")
    return etype, row


def create_github_issue(
    db: Session, slug: str, actor: Actor, data: CreateIssueIn
) -> CreatedIssueOut:
    """Create an issue on GitHub with the acting user's own token, cache it, and link it with
    `tracks` from `link_to`. Commits nothing."""
    project = require_project_role(db, slug, actor, "editor", section=SECTION)
    repo = repo_by_spec(db, project, data.repo)
    target = resolve_link_target(db, project, actor, data.link_to)
    body = data.body or ""
    if target is not None:
        etype, row = target
        body = with_back_link(
            body, entity_plain_title(etype, row), back_link(db, project, etype, row)
        )
    token = gh.token_for_user(db, actor.user_id)
    if not token:
        raise HTTPException(
            400,
            "Add your GitHub token in Account settings first. Cairn creates the issue with your "
            "own GitHub account.",
        )
    repo_id, owner, name = repo.id, repo.owner, repo.name
    target_ref = (target[0], target[1].id) if target else None
    with released_write_lock(db):
        try:
            with gh.GitHubClient(token) as client:
                raw = client.create_issue(owner, name, data.title, body)
        except gh.GitHubError as e:
            raise _http(e, own_token=True) from None
    project = require_project_role(db, slug, actor, "editor", section=SECTION)
    repo = db.get(Repo, repo_id)
    if repo is None:
        raise HTTPException(409, "The repo was disconnected. The GitHub issue was created anyway.")
    values = gh.parse_item(raw)
    if not values["number"]:
        raise HTTPException(502, "GitHub did not say which issue it created.")
    item, _created = gh.upsert_item(db, repo, values)
    db.flush()
    linked: LinkedEntity | None = None
    if target_ref is not None:
        etype, row_id = target_ref
        row = entities.get_entity(db, project.id, etype, row_id)
        if row is not None:
            try:
                add_link(
                    db,
                    project.id,
                    actor,
                    (etype, row.id),
                    "tracks",
                    ("github_issue", gh.link_id_for(repo, item.number, item)),
                    record=False,
                )
            except (LinkError, ValueError) as e:
                raise HTTPException(422, str(e)) from None
            linked = _linked(db, project, etype, row)
    record_event(
        db,
        project.id,
        actor,
        "github_issue.created",
        "github_issue",
        item.id,
        f"Created GitHub issue {item.ref_key}: {item.title[:80]}",
        {
            "key": item.ref_key,
            "url": item.url,
            **({"from": f"{linked.type}:{linked.id}"} if linked else {}),
        },
        stage="code",
    )
    return CreatedIssueOut(item=item_out(db, project, item, body=True), linked=linked)


def import_github_item(
    db: Session, slug: str, actor: Actor, owner: str, name: str, number: int, as_: str
) -> ImportOut:
    section = "issues" if as_ == "issue" else "tasks"
    project = require_project_role(db, slug, actor, "editor", section=section)
    require_project_role(db, slug, actor, "viewer", section=SECTION)
    repo = repo_or_404(db, project, owner, name)
    item = db.scalar(select(GhItem).where(GhItem.repo_id == repo.id, GhItem.number == number))
    if item is None:
        raise HTTPException(
            404, f"{repo.full_name}#{number} is not in the cache. Sync the repo first."
        )
    etype, row, created = gh.import_item(db, project, actor, item, as_)
    return ImportOut(
        created=created,
        entity=_linked(db, project, etype, row),
        item=item_out(db, project, item, body=True),
    )


def list_items_stmt(
    repo: Repo, kind: str | None, state: str | None, q: str | None, label: str | None
):
    stmt = select(GhItem).where(GhItem.repo_id == repo.id)
    if kind in ("issue", "pr"):
        stmt = stmt.where(GhItem.kind == kind)
    if state == "closed":
        stmt = stmt.where(GhItem.state != "open")
    elif state in ("open", "merged"):
        stmt = stmt.where(GhItem.state == state)
    if q:
        text = q.strip().lstrip("#")
        conds = [GhItem.title.ilike(f"%{q.strip()}%"), GhItem.author.ilike(f"%{q.strip()}%")]
        if text.isdigit():
            conds.append(GhItem.number == int(text))
        stmt = stmt.where(or_(*conds))
    rows_order = (GhItem.gh_updated_at.desc(), GhItem.number.desc())
    stmt = stmt.order_by(*rows_order)
    return stmt, (label or "").strip().lower()


# --------------------------------------------------------------------------- your token


def _token_out(row: UserSecret | None) -> TokenOut:
    if row is None:
        return TokenOut(connected=False)
    meta = row.meta or {}
    checked = meta.get("checked_at")
    error = str(meta.get("error") or "")
    if not error:
        from cairn.secrets import SecretError, decrypt

        try:
            decrypt(row.ciphertext)
        except SecretError:
            error = (
                "The saved token cannot be read any more (the server's secret key changed, "
                "for example after a restore). Please enter it again."
            )
    return TokenOut(
        connected=True,
        login=str(meta.get("login") or ""),
        scopes=list(meta.get("scopes") or []),
        last4=str(meta.get("last4") or ""),
        token_kind=str(meta.get("token_kind") or ""),
        checked_at=datetime.fromisoformat(checked)
        if isinstance(checked, str) and checked
        else None,
        error=error,
    )


def _no_agents(actor: Actor) -> None:
    if actor.agent is not None:
        raise HTTPException(
            403, "Agents cannot change the GitHub token. Do it in Account settings."
        )


def _check_token(token: str) -> tuple[dict[str, Any], gh.GitHubError | None]:
    try:
        with gh.GitHubClient(token) as client:
            return client.get_user(), None
    except gh.GitHubError as e:
        return {}, e


@router.get("/me/github", response_model=TokenOut)
def get_my_token(actor: Actor = Depends(require_user), db: Session = Depends(get_db)) -> TokenOut:
    """Status of your GitHub token. The token itself is never returned."""
    return _token_out(gh.secret_row(db, actor.user_id))


@router.put("/me/github", response_model=TokenOut)
def set_my_token(
    data: TokenIn, actor: Actor = Depends(require_writer), db: Session = Depends(get_db)
) -> TokenOut:
    """Check a token with GitHub (GET /user) and save it encrypted. A token GitHub does not
    accept is not saved."""
    _no_agents(actor)
    user_id = actor.user_id
    with released_write_lock(db):
        info, err = _check_token(data.token)
    if err is not None and err.kind in ("auth", "forbidden"):
        raise HTTPException(
            400,
            "GitHub did not accept this token. Check that you copied all of it "
            "and that it has not expired.",
        )
    meta = {
        "login": info.get("login", ""),
        "scopes": info.get("scopes", []),
        "last4": last4(data.token),
        "token_kind": gh.token_kind(data.token),
        "checked_at": utcnow().isoformat() if err is None else None,
        "error": f"Saved, but not checked: {err.message}" if err is not None else "",
    }
    row = gh.secret_row(db, user_id)
    if row is None:
        row = UserSecret(user_id=user_id, kind=gh.TOKEN_KIND, ciphertext="", meta={})
        db.add(row)
    row.ciphertext = encrypt(data.token)
    row.meta = meta
    db.commit()
    return _token_out(row)


@router.post("/me/github/test", response_model=TokenOut)
def test_my_token(
    actor: Actor = Depends(require_writer), db: Session = Depends(get_db)
) -> TokenOut:
    """Check the saved token with GitHub again (GET /user) and save what GitHub says."""
    row = gh.secret_row(db, actor.user_id)
    if row is None:
        raise HTTPException(404, "You have no GitHub token yet")
    token = gh.token_for_user(db, actor.user_id)
    row_id = row.id
    if token is None:
        info: dict[str, Any] = {}
        err: gh.GitHubError | None = gh.GitHubError(
            "The saved token cannot be read any more. Enter it again.", kind="auth"
        )
    else:
        with released_write_lock(db):
            info, err = _check_token(token)
    row = db.get(UserSecret, row_id)
    if row is None:
        raise HTTPException(404, "You have no GitHub token yet")
    meta = dict(row.meta or {})
    meta["checked_at"] = utcnow().isoformat()
    if err is None:
        meta.update(login=info.get("login", ""), scopes=info.get("scopes", []), error="")
    else:
        meta["error"] = err.message
    row.meta = meta
    db.commit()
    return _token_out(row)


@router.delete("/me/github", status_code=204)
def delete_my_token(
    actor: Actor = Depends(require_writer), db: Session = Depends(get_db)
) -> Response:
    _no_agents(actor)
    row = gh.secret_row(db, actor.user_id)
    if row is not None:
        db.delete(row)
        db.commit()
    return Response(status_code=204)


# --------------------------------------------------------------------------- repos


@router.get("/projects/{slug}/repos", response_model=list[RepoOut])
def list_repos(
    slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> list[RepoOut]:
    project = require_project_role(db, slug, actor, "viewer", section=SECTION)
    rows = db.scalars(
        select(Repo)
        .where(Repo.project_id == project.id)
        .order_by(func.lower(Repo.owner), func.lower(Repo.name))
    )
    return [repo_out(db, project, r, actor) for r in rows]


@router.post("/projects/{slug}/repos", response_model=SyncOut, status_code=201)
def add_repo(
    slug: str, data: RepoIn, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> SyncOut:
    project, repo, result = connect_repo(db, slug, actor, data)
    db.commit()
    return SyncOut(**result.as_dict(), repo=repo_out(db, project, repo, actor, detail=True))


@router.get("/projects/{slug}/repos/{owner}/{name}", response_model=RepoOut)
def get_repo(
    slug: str,
    owner: str,
    name: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> RepoOut:
    project = require_project_role(db, slug, actor, "viewer", section=SECTION)
    return repo_out(db, project, repo_or_404(db, project, owner, name), actor, detail=True)


@router.patch("/projects/{slug}/repos/{owner}/{name}", response_model=RepoOut)
def patch_repo(
    slug: str,
    owner: str,
    name: str,
    data: RepoPatch,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> RepoOut:
    project = require_project_role(db, slug, actor, "editor", section=SECTION)
    repo = update_repo(db, project, actor, repo_or_404(db, project, owner, name), data)
    db.commit()
    return repo_out(db, project, repo, actor, detail=True)


@router.delete("/projects/{slug}/repos/{owner}/{name}", status_code=204)
def delete_repo(
    slug: str,
    owner: str,
    name: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> Response:
    project = require_project_role(db, slug, actor, "editor", section=SECTION)
    disconnect_repo(db, project, actor, repo_or_404(db, project, owner, name))
    db.commit()
    return Response(status_code=204)


def run_sync(
    db: Session, slug: str, actor: Actor, repo: Repo
) -> tuple[Project, Repo, gh.SyncResult]:
    try:
        result = gh.sync_repo_in_request(db, repo)
    except LookupError as e:
        raise HTTPException(404, str(e)) from None
    project = require_project_role(db, slug, actor, "editor", section=SECTION)
    fresh = db.get(Repo, repo.id)
    assert fresh is not None
    return project, fresh, result


@router.post("/projects/{slug}/repos/{owner}/{name}/sync", response_model=SyncOut)
def sync_repo(
    slug: str,
    owner: str,
    name: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> SyncOut:
    """Fetch issues, PRs, commits, README and releases from GitHub now."""
    project = require_project_role(db, slug, actor, "editor", section=SECTION)
    project, repo, result = run_sync(db, slug, actor, repo_or_404(db, project, owner, name))
    db.commit()
    return SyncOut(**result.as_dict(), repo=repo_out(db, project, repo, actor, detail=True))


@router.get("/projects/{slug}/repos/{owner}/{name}/items", response_model=ItemPage)
def list_items(
    slug: str,
    owner: str,
    name: str,
    kind: Literal["issue", "pr", "all"] = "issue",
    state: Literal["open", "closed", "merged", "all"] = "open",
    label: str | None = None,
    page: PageParams = Depends(page_params),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> ItemPage:
    project = require_project_role(db, slug, actor, "viewer", section=SECTION)
    repo = repo_or_404(db, project, owner, name)
    _require_details(db, project, actor, repo)
    stmt, lab = list_items_stmt(repo, kind, state, page.q, label)
    if lab:
        rows = [r for r in db.scalars(stmt) if lab in {x.lower() for x in r.labels or []}]
        total = len(rows)
        rows = rows[page.offset : page.offset + page.limit]
    else:
        total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
        rows = list(db.scalars(stmt.limit(page.limit).offset(page.offset)))
    linked = tracked_by(db, project, rows)
    return ItemPage(items=[item_out(db, project, r, linked=linked) for r in rows], total=total)


@router.get("/projects/{slug}/repos/{owner}/{name}/items/{number}", response_model=ItemOut)
def get_item(
    slug: str,
    owner: str,
    name: str,
    number: int,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> ItemOut:
    project = require_project_role(db, slug, actor, "viewer", section=SECTION)
    repo = repo_or_404(db, project, owner, name)
    _require_details(db, project, actor, repo)
    item = db.scalar(select(GhItem).where(GhItem.repo_id == repo.id, GhItem.number == number))
    if item is None:
        raise HTTPException(
            404, f"{repo.full_name}#{number} is not in the cache. Sync the repo first."
        )
    return item_out(db, project, item, body=True)


@router.post(
    "/projects/{slug}/repos/{owner}/{name}/items/{number}/import", response_model=ImportOut
)
def import_item_route(
    slug: str,
    owner: str,
    name: str,
    number: int,
    data: ImportIn,
    response: Response,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> ImportOut:
    """Make a Cairn issue or task from a GitHub issue (tracks link). Idempotent: when one already
    tracks it, that one is returned (200, created=false)."""
    out = import_github_item(db, slug, actor, owner, name, number, data.as_)
    db.commit()
    response.status_code = 201 if out.created else 200
    return out


@router.get("/projects/{slug}/repos/{owner}/{name}/commits", response_model=list[CommitOut])
def list_commits(
    slug: str,
    owner: str,
    name: str,
    limit: int = Query(100, ge=1, le=100),
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> list[CommitOut]:
    project = require_project_role(db, slug, actor, "viewer", section=SECTION)
    repo = repo_or_404(db, project, owner, name)
    _require_details(db, project, actor, repo)
    rows = list(
        db.scalars(
            select(GhCommit)
            .where(GhCommit.repo_id == repo.id)
            .order_by(GhCommit.date.desc(), GhCommit.sha)
            .limit(limit)
        )
    )
    return commit_outs(db, project, rows)


# --------------------------------------------------------------------------- entities <-> GitHub


@router.get("/projects/{slug}/github/tracked", response_model=TrackedOut)
def tracked(
    slug: str,
    type: str,
    id: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> TrackedOut:
    """The GitHub issues an entity tracks (with the cached state) and, for a step, the commit."""
    from sqlalchemy import and_

    from cairn.models import Link

    project = require_project_role(db, slug, actor, "viewer", section=section_for_entity(type))
    row = entities.get_entity(db, project.id, type, id) if type in entities.REGISTRY else None
    if row is None:
        raise HTTPException(404, "Not found")
    links = list(
        db.scalars(
            select(Link)
            .where(
                and_(
                    Link.project_id == project.id,
                    Link.src_type == type,
                    Link.src_id == row.id,
                    Link.rel == "tracks",
                    Link.dst_type == "github_issue",
                )
            )
            .order_by(Link.created_at)
        )
    )
    items: list[TrackedItem] = []
    for lk in links:
        item = gh.find_item(db, project.id, lk.dst_id)
        if item is not None:
            hidden = details_hidden(db, project, actor, item.repo)
            items.append(
                TrackedItem(
                    link_id=lk.id,
                    key=item.ref_key,
                    repo=item.repo.full_name,
                    number=item.number,
                    found=not hidden,
                    title="" if hidden else item.title,
                    state="" if hidden else item.state,
                    kind=item.kind,
                    url=item.url or gh.item_html_url(item.repo.owner, item.repo.name, item.number),
                    cairn_url=entities.entity_url(db, project.slug, "github_issue", item),
                    synced_at=item.repo.last_synced_at,
                )
            )
            continue
        try:
            o, n, num = gh.parse_item_key(lk.dst_id)
            url, repo_key = gh.item_html_url(o, n, num), f"{o}/{n}"
        except ValueError:
            o = n = ""
            num, url, repo_key = None, "", ""
        items.append(
            TrackedItem(
                link_id=lk.id, key=lk.dst_id, repo=repo_key, number=num, found=False, url=url
            )
        )
    commits: list[TrackedCommit] = []
    if type == "step" and isinstance(row, Step):
        for c in gh.commits_for_step(db, row):
            repo = db.get(Repo, c.repo_id)
            if repo is None or details_hidden(db, project, actor, repo):
                continue
            commits.append(
                TrackedCommit(
                    sha=c.sha,
                    short_sha=gh.short_sha(c.sha),
                    repo=repo.full_name,
                    title=(c.message or "").split("\n", 1)[0][:200],
                    url=c.url,
                    repo_url=entities.entity_url(db, project.slug, "repo", repo),
                )
            )
    return TrackedOut(items=items, commits=commits)


@router.get("/projects/{slug}/github/draft", response_model=DraftOut)
def draft(
    slug: str,
    type: str,
    id: str,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> DraftOut:
    """Title and body for a new GitHub issue made from a Cairn entity: its text and a back-link."""
    project = require_project_role(db, slug, actor, "viewer", section=SECTION)
    etype, row = resolve_link_target(
        db, project, actor, RefIn(type=type, id=id), role="viewer"
    ) or ("", None)
    title = entity_plain_title(etype, row)
    url = back_link(db, project, etype, row)
    text = github_safe_text(db, project, entity_text(row))
    return DraftOut(title=title, body=with_back_link(text, title, url), back_link=url)


@router.post("/projects/{slug}/github/issues", response_model=CreatedIssueOut, status_code=201)
def create_issue_route(
    slug: str,
    data: CreateIssueIn,
    actor: Actor = Depends(current_actor),
    db: Session = Depends(get_db),
) -> CreatedIssueOut:
    """Create a GitHub issue with your own token; with link_to, the Cairn entity tracks it."""
    out = create_github_issue(db, slug, actor, data)
    db.commit()
    return out


@router.get("/projects/{slug}/github/item", response_model=ItemOut)
def item_by_key(
    slug: str, key: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
) -> ItemOut:
    """One cached GitHub issue or PR by "owner/name#12" (for [[gh:owner/name#12]] chips)."""
    project = require_project_role(db, slug, actor, "viewer", section=SECTION)
    item = gh.find_item(db, project.id, key)
    if item is None:
        raise HTTPException(404, "This GitHub issue is not in the cache")
    _require_details(db, project, actor, item.repo)
    return item_out(db, project, item, body=True)
