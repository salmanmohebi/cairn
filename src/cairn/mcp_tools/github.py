"""MCP tools of module K (SPEC-V2 K): list_repos, list_github_issues, get_github_issue,
create_github_issue, import_github_issue, list_commits, sync_repo.

The tools reuse the services of cairn.api.github (same permission checks as the REST API).
GitHub calls run with the database lock released. create_github_issue uses the GitHub token of
the person the agent acts for (set in Account settings); the agent never sees the token.
"""

from __future__ import annotations

from typing import Any, Literal

from sqlalchemy import func, select

from cairn import entities
from cairn import github as gh
from cairn.api import github as api
from cairn.mcp_tools import (
    Actor,
    Session,
    ToolFailed,
    absolute_url,
    iso,
    project_for,
    tool,
)
from cairn.models import GhCommit, GhItem, Repo

SECTION = "repos"


def _repo_dict(r: api.RepoOut) -> dict[str, Any]:
    return {
        "repo": r.key,
        "why": r.why,
        "description": r.description,
        "default_branch": r.default_branch,
        "github_url": r.url,
        "url": absolute_url(r.cairn_url),
        "private": r.private,
        "connected_by": r.connected_by.name if r.connected_by else None,
        "auto_import_label": r.auto_import_label or None,
        "last_synced_at": iso(r.last_synced_at),
        "last_error": r.last_error or None,
        "open_issues": r.counts.open_issues,
        "open_prs": r.counts.open_prs,
        "commits": r.counts.commits,
    }


def _item_dict(i: api.ItemOut, *, body: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "ref": f"github_issue:{i.key}",
        "key": i.key,
        "number": i.number,
        "kind": i.kind,
        "title": i.title,
        "state": i.state,
        "labels": i.labels,
        "author": i.author,
        "assignees": i.assignees,
        "comments": i.comments,
        "github_url": i.url,
        "url": absolute_url(i.cairn_url),
        "updated_at": iso(i.updated_at),
        "tracked_by": [
            {
                "ref": f"{e.type}:{e.number if e.number is not None else e.id}",
                "title": e.title,
                "url": absolute_url(e.url),
            }
            for e in i.tracked_by
        ],
    }
    if body:
        out["body"] = i.body or ""
        out["created_at"] = iso(i.created_at)
        out["closed_at"] = iso(i.closed_at)
    return out


def _repo(db: Session, project: Any, repo: str) -> Repo:
    try:
        return api.repo_by_spec(db, project, repo)
    except Exception as e:  # HTTPException -> clear tool error
        raise ToolFailed(getattr(e, "detail", str(e))) from None


def _check_details(db: Session, project: Any, actor: Actor, repo: Repo) -> None:
    if api.details_hidden(db, project, actor, repo):
        raise ToolFailed(api.HIDDEN_MESSAGE)


def _parse_ref(ref: str) -> tuple[str, str]:
    raw = (ref or "").strip()
    t, sep, key = raw.partition(":")
    if not sep or not key.strip():
        raise ToolFailed('Give link_to as a ref like "issue:12", "task:3" or "finding:<id>".')
    return t.strip(), key.strip()


@tool(write=False, title="List connected GitHub repos")
def list_repos(db: Session, actor: Actor, project: str) -> dict:
    """List the GitHub repos connected to the project, with why they matter, open issue and PR
    counts, and when they were last synced."""
    p = project_for(db, actor, project, "viewer", section=SECTION)
    rows = db.scalars(
        select(Repo)
        .where(Repo.project_id == p.id)
        .order_by(func.lower(Repo.owner), func.lower(Repo.name))
    )
    return {"repos": [_repo_dict(api.repo_out(db, p, r, actor)) for r in rows]}


@tool(write=False, title="List GitHub issues")
def list_github_issues(
    db: Session,
    actor: Actor,
    project: str,
    repo: str,
    state: Literal["open", "closed", "merged", "all"] = "open",
    q: str = "",
    kind: Literal["issue", "pr", "all"] = "issue",
    label: str = "",
    limit: int = 30,
) -> dict:
    """List cached GitHub issues (kind="issue") or pull requests (kind="pr") of a connected repo
    ("owner/name"). Filter by state, text (q: title, author or #number) and label. The cache is
    refreshed every few minutes; call sync_repo for fresh data."""
    p = project_for(db, actor, project, "viewer", section=SECTION)
    r = _repo(db, p, repo)
    _check_details(db, p, actor, r)
    stmt, lab = api.list_items_stmt(r, kind, state, q or None, label or None)
    limit = max(1, min(int(limit or 30), 100))
    rows = list(db.scalars(stmt))
    if lab:
        rows = [x for x in rows if lab in {y.lower() for y in x.labels or []}]
    total = len(rows)
    rows = rows[:limit]
    linked = api.tracked_by(db, p, rows)
    return {
        "repo": r.full_name,
        "total": total,
        "items": [_item_dict(api.item_out(db, p, x, linked=linked)) for x in rows],
        "last_synced_at": iso(r.last_synced_at),
    }


@tool(write=False, title="Get a GitHub issue")
def get_github_issue(db: Session, actor: Actor, project: str, ref: str) -> dict:
    """Read one cached GitHub issue or PR with its body. ref is "owner/name#12" (also
    "gh:owner/name#12" or "github_issue:owner/name#12")."""
    p = project_for(db, actor, project, "viewer", section=SECTION)
    key = ref.strip()
    for prefix in ("github_issue:", "gh:"):
        if key.startswith(prefix):
            key = key[len(prefix) :]
    item = gh.find_item(db, p.id, key)
    if item is None:
        raise ToolFailed(f"{key} is not in the cache. Check the ref, or call sync_repo first.")
    _check_details(db, p, actor, item.repo)
    return _item_dict(api.item_out(db, p, item, body=True), body=True)


@tool(write=True, title="Create a GitHub issue")
def create_github_issue(
    db: Session,
    actor: Actor,
    project: str,
    repo: str,
    title: str,
    body: str = "",
    link_to: str = "",
) -> dict:
    """Create an issue on GitHub in a connected repo ("owner/name"), with the GitHub account of
    the person you act for (they add their token in Cairn's Account settings). With link_to (a
    Cairn ref like "issue:12", "task:3", "idea:4", "decision:2" or "finding:<id>") the Cairn
    entity tracks the new issue, and the body gets a link back to it.

    Agents write a draft: unless the repo allows agents to post (repo setting
    "agents_may_post"), Cairn makes a task "Post on GitHub: <title>" for your person with the
    text, and returns created=false and the draft. The person then posts it.

    Args:
        project: the project slug.
        repo: the connected repo, "owner/name".
        title: the issue title.
        body: the issue text (Markdown).
        link_to: optional Cairn ref that should track the new issue, e.g. "issue:<number>".
    """
    if actor.agent_id is not None:
        draft = _agent_draft(db, actor, project, repo, title, body, link_to)
        if draft is not None:
            return draft
    ref = None
    if link_to:
        t, k = _parse_ref(link_to)
        ref = api.RefIn(type=t, id=k)
    try:
        data = api.CreateIssueIn(repo=repo, title=title, body=body or "", link_to=ref)
    except ValueError as e:
        raise ToolFailed(str(e).splitlines()[-1] if str(e) else "Bad input") from None
    out = api.create_github_issue(db, project.strip(), actor, data)
    result = _item_dict(out.item, body=True)
    result["created"] = True
    if out.linked is not None:
        result["linked"] = {
            "ref": f"{out.linked.type}:{out.linked.number if out.linked.number is not None else out.linked.id}",
            "title": out.linked.title,
            "url": absolute_url(out.linked.url),
        }
    return result


def _agent_draft(
    db: Session, actor: Actor, project: str, repo: str, title: str, body: str, link_to: str
) -> dict | None:
    """A Cairn task with the GitHub issue text, for a person to post (None = agent may post)."""
    from cairn.mcp_server import create_task

    p = project_for(db, actor, project, "editor", section=SECTION)
    row = api.repo_by_spec(db, p, repo)
    if (row.settings or {}).get("agents_may_post"):
        return None
    if not (title or "").strip():
        raise ToolFailed("Please give a title.")
    text = (
        f"An agent drafted this GitHub issue for **{row.owner}/{row.name}**. Check it, then "
        "create it on GitHub (or from the item it is about) and close this task.\n\n"
        f"**Title:** {title.strip()}\n\n{(body or '').strip()}"
    )
    if link_to:
        text += f"\n\nAbout: [[{link_to.strip()}]]"
    task = create_task(
        db,
        actor,
        project,
        title=f"Post on GitHub: {title.strip()}"[:300],
        body=text,
        related=[link_to.strip()] if link_to else None,
    )
    return {
        "created": False,
        "draft": task,
        "hint": (
            f"Agents may not post to {row.owner}/{row.name} directly, so a task with your draft "
            "was made. Your person posts it. (A repo setting can allow agents to post.)"
        ),
    }


@tool(write=True, title="Import a GitHub issue")
def import_github_issue(
    db: Session,
    actor: Actor,
    project: str,
    ref: str,
    as_type: Literal["issue", "task"] = "issue",
) -> dict:
    """Make a Cairn issue or task from a cached GitHub issue ("owner/name#12"). The Cairn entity
    tracks the GitHub issue. Safe to call twice: when one already tracks it, that one is
    returned with created=false."""
    key = ref.strip().removeprefix("github_issue:").removeprefix("gh:")
    try:
        owner, name, number = gh.parse_item_key(key)
    except ValueError as e:
        raise ToolFailed(str(e)) from None
    out = api.import_github_item(db, project.strip(), actor, owner, name, number, as_type)
    return {
        "created": out.created,
        "entity": {
            "type": out.entity.type,
            "ref": f"{out.entity.type}:{out.entity.number if out.entity.number is not None else out.entity.id}",
            "id": out.entity.id,
            "title": out.entity.title,
            "url": absolute_url(out.entity.url),
        },
        "github_issue": _item_dict(out.item),
    }


@tool(write=False, title="List commits of a GitHub repo")
def list_commits(db: Session, actor: Actor, project: str, repo: str, limit: int = 30) -> dict:
    """Recent commits on the default branch of a connected repo (cached, last 100), with the
    Cairn steps that logged each commit (by git_commit)."""
    p = project_for(db, actor, project, "viewer", section=SECTION)
    r = _repo(db, p, repo)
    _check_details(db, p, actor, r)
    limit = max(1, min(int(limit or 30), 100))
    rows = list(
        db.scalars(
            select(GhCommit)
            .where(GhCommit.repo_id == r.id)
            .order_by(GhCommit.date.desc(), GhCommit.sha)
            .limit(limit)
        )
    )
    return {
        "repo": r.full_name,
        "branch": r.default_branch,
        "commits": [
            {
                "sha": c.sha,
                "title": c.title,
                "author": c.author,
                "date": iso(c.date),
                "github_url": c.url,
                "steps": [
                    {"ref": f"step:{s.id}", "title": s.title, "url": absolute_url(s.url)}
                    for s in c.steps
                ],
            }
            for c in api.commit_outs(db, p, rows)
        ],
    }


@tool(write=True, title="Sync a GitHub repo now")
def sync_repo(db: Session, actor: Actor, project: str, repo: str) -> dict:
    """Fetch the latest issues, PRs, commits, README and releases of a connected repo from
    GitHub now (editors). Returns counts and any error (for example the rate limit)."""
    slug = project.strip()
    p = project_for(db, actor, slug, "editor", section=SECTION)
    r = _repo(db, p, repo)
    p, r, result = api.run_sync(db, slug, actor, r)
    out = result.as_dict()
    out["repo"] = r.full_name
    out["last_synced_at"] = iso(r.last_synced_at)
    out["open_issues"] = db.scalar(
        select(func.count()).where(
            GhItem.repo_id == r.id, GhItem.kind == "issue", GhItem.state == "open"
        )
    )
    out["url"] = absolute_url(entities.entity_url(db, p.slug, "repo", r))
    return out


def register(mcp: Any) -> None:
    """Extra MCP resources or prompts of this module (tools need nothing here)."""
    return None
