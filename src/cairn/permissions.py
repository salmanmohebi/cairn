"""Project access rules.

Role ladder (SPEC-V2 L): guest < viewer < commenter < editor < owner (enums.ROLE_RANK).
- viewer = read, commenter = read + comment-like actions (comments, reactions, idea votes,
  brainstorm notes, discussion posts), editor = write, owner = members, settings, delete.
- guest = a viewer limited to Membership.scopes: sections ("results"), entity refs ("doc:<id>",
  "file:notes/plan.md") and the flag "comment" (may comment and react where they can read).
  `_check_section` refuses other sections with 404; mixed views (feed, search, graph, events,
  timeline, overview, entity resolver, impact, links) filter with `visibility_for(...)`.
  In a public project a guest reads everything, like any visitor.
- Share links (/s/<token>) use the same `Visibility` with a GuestScope built from the share.
- Public projects can be read by everyone, also anonymous visitors.
- Private projects you cannot see give 404 (never 403), so their existence is not leaked.
- A token with only the `read` scope can never write.
- A token with the `log` scope (and without `write`) may only add work (PLAN D6): the REST
  routes in LOG_ROUTES (create steps, runs, draft results, comments, ideas, issues, notes;
  change its own steps, runs, comments, posts and notes). MCP marks log-allowed tools with
  `allow_log_writes()`. Everything else needs `write`.
- A token limited to some projects (`ApiToken.project_ids`) gets 404 for every other project.
- A paused agent (`Agent.paused_at`) cannot write ("paused by its owner").
- An agent has the same role as the user it acts for.
- An archived project is read-only: commenter/editor writes give 409 (owners can still manage
  it). Member writes that need only the viewer role (comments, discussions, reactions) call
  `refuse_if_archived` and give 409 too.

Every check names the part of the project it is about with `section=` (one of enums.SECTIONS, or
PROJECT_WIDE for things that span the whole project: settings, members, links, search, graph,
events). See `section_for_entity` for the section of an entity type.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import cache
from typing import Any
from urllib.parse import parse_qs, unquote

from fastapi import Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, object_session

from cairn.auth import Actor, current_actor
from cairn.db import get_db
from cairn.enums import ROLE_RANK, SECTIONS
from cairn.models.core import Membership, Project


def get_project_by_slug(db: Session, slug: str) -> Project | None:
    return db.scalar(select(Project).where(Project.slug == slug))


def project_role(db: Session, project: Project, actor: Actor) -> str | None:
    """The actor's role in the project (owner/editor/commenter/viewer/guest), None if no member."""
    if actor.user is None:
        return None
    return db.scalar(
        select(Membership.role).where(
            Membership.project_id == project.id, Membership.user_id == actor.user.id
        )
    )


# --------------------------------------------------------------------------- sections

# Section for checks that span the whole project (settings, members, links, search, graph,
# events, entity lookup). Guests never get it as a scope; module L filters their results instead.
PROJECT_WIDE = "project"
KNOWN_SECTIONS: frozenset[str] = frozenset((*SECTIONS, PROJECT_WIDE))

# entity type -> section (SPEC-V2 L scopes). Comments, reactions, attachments and links take the
# section of the entity they are on.
ENTITY_SECTIONS: dict[str, str] = {
    "project": "home",
    "idea": "ideas",
    "board": "boards",
    "note": "boards",
    "thread": "discussions",
    "post": "discussions",
    "paper": "literature",
    "suggestion": "literature",
    "finding": "results",
    "task": "tasks",
    "meeting": "meetings",
    "decision": "decisions",
    "doc": "docs",
    "file": "files",
    "location": "data",
    "dataset": "data",
    "pointer": "data",
    "annotation": "data",
    "issue": "issues",
    "run": "runs",
    "step": "steps",
    "chapter": "story",
    "repo": "repos",
    "github_issue": "repos",
    "submission": "submissions",
    "review_point": "submissions",
}


def section_for_entity(entity_type: str | None) -> str:
    """The section an entity type belongs to (PROJECT_WIDE when unknown or not given)."""
    return ENTITY_SECTIONS.get(entity_type or "", PROJECT_WIDE)


# --------------------------------------------------------------------------- guests (module L)

# The scope flag that lets a guest comment (and react) on what they can see. Other scope
# strings are sections ("results") or entity refs ("doc:<id>", "file:notes/plan.md").
COMMENT_SCOPE = "comment"

# Child rows take the visibility of the row they belong to.
_PARENT_COLUMNS: dict[str, tuple[str, str]] = {
    # type -> (parent type column or fixed type, parent id column)
    "comment": ("target_type", "target_id"),
    "attachment": ("target_type", "target_id"),
    "annotation": ("target_type", "target_id"),
    "pointer": ("owner_type", "owner_id"),
    "post": ("=thread", "thread_id"),
    "note": ("=board", "board_id"),
    "review_point": ("=submission", "submission_id"),
    "github_issue": ("=repo", "repo_id"),
}


# Markdown files that Cairn generates from items of many sections (Status curation, decks).
# They are not "free notes people added": the Files section alone does not show them.
GENERATED_FILES = frozenset({"status.md"})
GENERATED_DIRS = ("presentations/",)


def generated_file(path: str | None) -> bool:
    """status.md and decks in presentations/ (they quote titles and text of other items)."""
    p = (path or "").strip().lstrip("/")
    return p in GENERATED_FILES or p.startswith(GENERATED_DIRS)


@dataclass(frozen=True)
class GuestScope:
    """What a guest (or a share link) may see: whole sections, single entities, and whether
    comments are allowed."""

    sections: frozenset[str] = frozenset()
    refs: frozenset[tuple[str, str]] = frozenset()
    comment: bool = False

    @classmethod
    def parse(cls, scopes: list[str] | tuple[str, ...] | None) -> GuestScope:
        sections: set[str] = set()
        refs: set[tuple[str, str]] = set()
        comment = False
        for raw in scopes or []:
            item = str(raw).strip()
            if item == COMMENT_SCOPE:
                comment = True
            elif item in SECTIONS:
                sections.add(item)
            elif ":" in item:
                t, key = item.split(":", 1)
                if t.strip() and key.strip():
                    refs.add((t.strip(), key.strip()))
        return cls(frozenset(sections), frozenset(refs), comment)

    def as_list(self) -> list[str]:
        out = sorted(self.sections) + sorted(f"{t}:{k}" for t, k in self.refs)
        return out + ([COMMENT_SCOPE] if self.comment else [])


class Visibility:
    """What one actor (or share link) may read in one project.

    `full` = everything (members other than guests, and everyone in a public project).
    Otherwise only the sections and entity refs of `scope` (and the rows that belong to them:
    comments, posts, notes, pointers, ...). Use `allows(type, id)` to filter mixed views.
    """

    def __init__(
        self, db: Session, project: Project, scope: GuestScope | None = None, full: bool = False
    ):
        self.db, self.project, self.full = db, project, full or scope is None
        self.scope = scope or GuestScope()
        self._cache: dict[tuple[str, str], bool] = {}
        self._ids: set[tuple[str, str]] | None = None

    # refs in scopes may use keys (numbers, slugs, paths); compare on real ids
    @property
    def ref_ids(self) -> set[tuple[str, str]]:
        if self._ids is None:
            from cairn import entities

            ids: set[tuple[str, str]] = set()
            for t, key in self.scope.refs:
                ids.add((t, key))
                row = entities.get_entity(self.db, self.project.id, t, key)
                if row is not None:
                    ids.add((t, row.id))
                    if t == "file" and getattr(row, "path", None):
                        ids.add((t, row.path))
            self._ids = ids
        return self._ids

    def section(self, section: str | None) -> bool:
        """The whole section is visible."""
        return self.full or (section is not None and section in self.scope.sections)

    def touches(self, section: str) -> bool:
        """Something in this section is visible (the whole section, or a single entity)."""
        if self.section(section):
            return True
        return any(section_for_entity(t) == section for t, _ in self.scope.refs)

    def allows(self, entity_type: str | None, entity_id: str | None, _depth: int = 0) -> bool:
        if self.full:
            return True
        if not entity_type or not entity_id:
            return False
        key = (entity_type, entity_id)
        if key in self._cache:
            return self._cache[key]
        ok = self._allows(entity_type, entity_id, _depth)
        self._cache[key] = ok
        return ok

    def _allows(self, entity_type: str, entity_id: str, depth: int) -> bool:
        if entity_type in _PARENT_COLUMNS:
            if self.section(section_for_entity(entity_type)):
                return True
            parent = self._parent(entity_type, entity_id)
            return parent is not None and depth < 4 and self.allows(*parent, _depth=depth + 1)
        if entity_type == "project":
            return entity_id == self.project.id and self.section("home")
        if entity_type == "file" and generated_file(entity_id):
            # decks and status.md hold titles and text of items from every section: only
            # when that exact file is shared
            return (entity_type, entity_id) in self.ref_ids
        if self.section(section_for_entity(entity_type)):
            return True
        return (entity_type, entity_id) in self.ref_ids

    def _parent(self, entity_type: str, entity_id: str) -> tuple[str, str] | None:
        from cairn import entities

        kind = entities.REGISTRY.get(entity_type)
        if kind is None:
            return None
        row = self.db.get(kind.model, entity_id)
        if row is None or getattr(row, "project_id", None) != self.project.id:
            return None
        type_col, id_col = _PARENT_COLUMNS[entity_type]
        ptype = type_col[1:] if type_col.startswith("=") else getattr(row, type_col, None)
        pid = getattr(row, id_col, None)
        return (ptype, pid) if ptype and pid else None

    def filter(self, refs: list[tuple[str, str]]) -> list[tuple[str, str]]:
        return [r for r in refs if self.allows(*r)]

    def event(self, e: Any) -> bool:
        """May this viewer see an event? Events about the project itself (members, settings,
        share links, invites) are for full members only."""
        if self.full:
            return True
        if e.entity_type == "project":
            return False
        return self.allows(e.entity_type, e.entity_id)


def membership_of(db: Session, project: Project, actor: Actor) -> Membership | None:
    if actor.user is None:
        return None
    return db.scalar(
        select(Membership).where(
            Membership.project_id == project.id, Membership.user_id == actor.user.id
        )
    )


def guest_scope(db: Session, project: Project, actor: Actor) -> GuestScope | None:
    """The actor's guest scope in a private project, or None when they are not limited."""
    if project.visibility == "public":
        return None
    m = membership_of(db, project, actor)
    if m is None or m.role != "guest":
        return None
    return GuestScope.parse(m.scopes)


def visibility_for(db: Session, project: Project, actor: Actor) -> Visibility:
    """What `actor` may read in `project` (full for everyone except guests in private projects)."""
    scope = guest_scope(db, project, actor)
    vis = Visibility(db, project, scope, full=scope is None)
    remember_visibility(db, vis)
    return vis


# The limited Visibility of the request (guests, share links), kept on the DB session per
# project. `entities.resolve_many` uses it, so related items in detail and list answers
# (evidence, inputs, open issues, links) never show titles of items that are not shared.
VISIBILITY_KEY = "cairn_visibility"


def remember_visibility(db: Session, vis: Visibility) -> None:
    """Keep a limited Visibility on the session (a full one is not stored)."""
    if vis.full:
        return
    db.info.setdefault(VISIBILITY_KEY, {})[vis.project.id] = vis


def session_visibility(db: Session, project_id: str) -> Visibility | None:
    """The limited Visibility remembered for this project on this session, if any."""
    return (db.info.get(VISIBILITY_KEY) or {}).get(project_id)


# The request path and query of the current HTTP request, set by RequestContextMiddleware.
# Guests whose scopes name single entities use it: "GET /docs/<id>" is allowed when that doc is
# in their scopes, "GET /docs" (the whole list) is not.
_request_ctx: ContextVar[tuple[str, dict[str, list[str]]] | None] = ContextVar(
    "cairn_request_ctx", default=None
)

# URL segment -> entity type for "/api/projects/{slug}/<segment>/<key>/..."
COLLECTION_TYPES: dict[str, str] = {
    "docs": "doc",
    "meetings": "meeting",
    "ideas": "idea",
    "boards": "board",
    "threads": "thread",
    "findings": "finding",
    "tasks": "task",
    "decisions": "decision",
    "datasets": "dataset",
    "issues": "issue",
    "runs": "run",
    "steps": "step",
    "papers": "paper",
    "suggestions": "suggestion",
    "submissions": "submission",
    "attachments": "attachment",
    "comments": "comment",
    "annotations": "annotation",
    "pointers": "pointer",
    "locations": "location",
    "chapters": "chapter",
    "repos": "repo",
}


# The HTTP method of the current request (for the "log" token rules).
_request_method: ContextVar[str | None] = ContextVar("cairn_request_method", default=None)


class RequestContextMiddleware:
    """ASGI middleware: remember the path, query and method of each request (for guest checks
    and the log-token rules).

    Install with `install_request_context(app)`.
    """

    def __init__(self, app: Any):
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        query = parse_qs((scope.get("query_string") or b"").decode("latin-1"))
        token = _request_ctx.set((scope.get("path") or "", query))
        mtoken = _request_method.set(scope.get("method"))
        try:
            await self.app(scope, receive, send)
        finally:
            _request_method.reset(mtoken)
            _request_ctx.reset(token)


def install_request_context(app: Any) -> Any:
    """Wrap a FastAPI app's middleware stack with RequestContextMiddleware (idempotent)."""
    if getattr(app.state, "cairn_request_context", False):
        return app
    original = app.build_middleware_stack

    def build() -> Any:
        return RequestContextMiddleware(original())

    app.build_middleware_stack = build
    app.state.cairn_request_context = True
    return app


# Routes ("/api/projects/{slug}/<segment>[/<sub>]") whose query parameters name the item the
# route reads, and which parameters. Only these query refs may let a guest in; any other route
# ignores them, so a ref in the query would open a whole list ("/pointers?type=dataset&id=<x>"
# lists every pointer). Key: (segment, sub path or ""). Value: (type param, id param) pairs;
# "target" is the presence form "type:key", and an id param "ids" is a comma-separated list.
QUERY_TARGET_PARAMS: dict[tuple[str, str], tuple[tuple[str, str], ...]] = {
    ("comments", ""): (("target_type", "target_id"),),
    ("comments", "context"): (("target_type", "target_id"),),
    ("comments", "counts"): (("target_type", "ids"),),
    ("attachments", ""): (("target_type", "target_id"),),
    ("reactions", ""): (("target_type", "target_id"),),
    ("follows", ""): (("target_type", "target_id"),),
    ("links", ""): (("type", "id"),),
    ("presence", ""): (("target", "target"),),
    ("presence", "beat"): (("target", "target"),),
    ("annotations", ""): (("target_type", "target_id"),),
    ("pointers", ""): (("owner_type", "owner_id"),),
    ("github", "tracked"): (("type", "id"),),
    ("github", "draft"): (("type", "id"),),
    ("story", "item"): (("type", "id"),),
}
# (kept for callers that only need the segment names)
QUERY_TARGET_SEGMENTS: frozenset[str] = frozenset(
    {seg for seg, _sub in QUERY_TARGET_PARAMS} | {"files"}
)

_ALL_QUERY_PAIRS = (("target_type", "target_id"), ("type", "id"), ("owner_type", "owner_id"))


def _query_refs(query: dict[str, list[str]], pairs: tuple[tuple[str, str], ...]) -> list:
    """Every ref the query names with these parameter pairs. A repeated parameter names one ref
    per value AND the last values together (FastAPI hands the route the LAST value), so a check
    that needs all of them visible cannot be fooled by `?id=<shared>&id=<secret>`."""
    refs: list[tuple[str, str]] = []
    for t_key, i_key in pairs:
        if t_key == "target" and i_key == "target":
            for v in query.get("target", []):
                t, _sep, k = v.partition(":")
                refs.append((t.strip(), k.strip()))
            continue
        types, ids = query.get(t_key, []), query.get(i_key, [])
        if not types or not ids:
            continue
        if i_key == "ids":
            for raw in ids:
                for i in raw.split(","):
                    if i.strip():
                        for t in types:
                            refs.append((t, i.strip()))
            continue
        for t in types:
            for i in ids:
                refs.append((t, i))
    return refs


def request_refs(slug: str, *, granting: bool = False) -> list[tuple[str, str]] | None:
    """Entity refs named by the current request's URL (path and query), or None when the request
    is not known (no RequestContextMiddleware, or not an HTTP request).

    `granting=True`: only refs that the route really reads (the path of the project's API, and
    query refs only for the routes and parameters in QUERY_TARGET_PARAMS), because these refs
    may let a guest in."""
    ctx = _request_ctx.get()
    if ctx is None:
        return None
    path, query = ctx
    prefix = f"/api/projects/{slug}/"
    refs: list[tuple[str, str]] = []
    if granting and not path.startswith(prefix):
        return refs
    segs = (
        [unquote(s) for s in path[len(prefix) :].split("/") if s] if path.startswith(prefix) else []
    )
    if path.startswith(prefix):
        if len(segs) >= 2 and segs[0] in COLLECTION_TYPES:
            etype = COLLECTION_TYPES[segs[0]]
            key = f"{segs[1]}/{segs[2]}" if etype == "repo" and len(segs) >= 3 else segs[1]
            refs.append((etype, key))
        if len(segs) >= 3 and segs[0] == "story" and segs[1] == "chapters":
            refs.append(("chapter", segs[2]))
        # (entity lookups "/entities/<type>/<key>" answer "private item" themselves)
        if len(segs) >= 3 and segs[0] == "impact":
            refs.append((segs[1], "/".join(segs[2:])))
        if segs and segs[0] == "files":
            for p in query.get("path", []):
                refs.append(("file", p))
            if len(segs) >= 2 and segs[1] not in ("raw", "tree", "history", "at", "diff"):
                refs.append(("file", "/".join(segs[1:])))
    if granting:
        key = (segs[0], "/".join(segs[1:])) if segs else ("", "")
        pairs = QUERY_TARGET_PARAMS.get(key, ())
        refs.extend(_query_refs(query, pairs))
    else:
        refs.extend(_query_refs(query, _ALL_QUERY_PAIRS))
    return refs


def _resolve_ref(db: Session, project: Project, t: str, key: str) -> tuple[str, str] | None:
    from cairn import entities

    row = entities.get_entity(db, project.id, t, key)
    if row is None:
        return None
    return (t, key) if t == "file" else (t, row.id)


NOT_SHARED_MESSAGE = "This part of the project is not shared with you"


def _check_section(
    db: Session,
    project: Project,
    actor: Actor,
    actual_role: str | None,
    role: str,
    section: str | None,
) -> None:
    """Guests (in private projects) see only their scopes; anything else is 404 like a private
    project. Other roles pass (the role ladder is checked by the caller).

    - section in the guest's sections: allowed.
    - PROJECT_WIDE (search, graph, events, members, ...): allowed; those views filter what a
      guest sees. When the URL names one entity (/attachments/<id>, /comments/<id>,
      /links?type=&id=), that entity must be visible.
    - a section the guest has only single entities of: allowed when the URL names one of them
      (/docs/<id>/...), so lists of the section stay hidden.
    - no section (old callers, v1 MCP tools): refused.
    """
    if actual_role != "guest" or project.visibility == "public":
        return
    scope = GuestScope.parse(membership_scopes(db, project, actor))
    vis = Visibility(db, project, scope)
    remember_visibility(db, vis)
    if section is not None and vis.section(section):
        return
    named = request_refs(project.slug, granting=section != PROJECT_WIDE)
    if section == PROJECT_WIDE:
        for t, key in named or []:
            if t not in _REF_CHECK_TYPES:
                continue
            ref = _resolve_ref(db, project, t, key)
            if ref is not None and not vis.allows(*ref):
                raise HTTPException(404, NOT_SHARED_MESSAGE)
        return
    if section is not None and named:
        opens = False
        for t, key in named:
            try:
                ref = _resolve_ref(db, project, t, key)
            except Exception:  # noqa: BLE001 - an unknown type names nothing
                ref = None
            if ref is None:
                continue
            # EVERY named item must be visible (a route may read any of them, e.g. the last
            # value of a repeated parameter)
            if not vis.allows(*ref):
                raise HTTPException(404, NOT_SHARED_MESSAGE)
            # a child row (comment, post, attachment, ...) counts only for the section of the
            # item it belongs to: a visible comment on a doc never opens the ideas list
            if _top_section(vis, ref) == section:
                opens = True
        if opens:
            return
    raise HTTPException(404, NOT_SHARED_MESSAGE)


def _top_section(vis: Visibility, ref: tuple[str, str]) -> str:
    """The section of an item; for a child row, the section of the item it belongs to."""
    t, i = ref
    for _ in range(5):
        if t not in _PARENT_COLUMNS:
            break
        parent = vis._parent(t, i)
        if parent is None:
            return section_for_entity(t)
        t, i = parent
    return section_for_entity(t)


# Entity types whose single-item URLs under PROJECT_WIDE checks must be visible to guests.
# ("entities" lookups are answered softly by the resolver itself.)
_REF_CHECK_TYPES = frozenset(set(ENTITY_SECTIONS) | set(_PARENT_COLUMNS)) - {"project"}


def membership_scopes(db: Session, project: Project, actor: Actor) -> list[str]:
    m = membership_of(db, project, actor)
    return list(m.scopes or []) if m is not None else []


def require_ref_access(
    db: Session, project: Project, actor: Actor, entity_type: str, entity_id: str, action: str
) -> None:
    """Raise unless `actor` may `action` ("read" | "comment" | "write" | "manage") the entity.

    For routers that get the target in the body (comments, reactions): 404 when a guest cannot
    see it, 403 when they can see but not do it.
    """
    if not can(actor, project, "read", (entity_type, entity_id), db=db):
        raise HTTPException(404, NOT_SHARED_MESSAGE)
    if action != "read" and not can(actor, project, action, (entity_type, entity_id), db=db):
        raise HTTPException(403, "You cannot do this here")


def can_see(db: Session, project: Project, actor: Actor) -> bool:
    if not actor.allows_project(project.id):
        return False
    return project.visibility == "public" or project_role(db, project, actor) is not None


def visible_to(project_id_col: Any, user_id: str | None) -> Any:
    """SQL condition: the project in `project_id_col` is public, or `user_id` is a member.

    Use it to filter rows that outlive access (follows, notifications) by what the user may
    still see: after a project turns private or the user leaves it, they must not leak.
    """
    cond = project_id_col.in_(select(Project.id).where(Project.visibility == "public"))
    if user_id:
        member_of = select(Membership.project_id).where(Membership.user_id == user_id)
        cond = or_(cond, project_id_col.in_(member_of))
    return cond


# --------------------------------------------------------------------------- token rules (A9)

PAUSED_MESSAGE = (
    "This agent is paused by its owner. Ask them to resume it on the Agents & tokens page."
)
LOG_ONLY_MESSAGE = (
    "This token can only log work (steps, runs, draft results, comments, ideas, issues, notes). "
    "Ask its owner for a token with full access to do this."
)
READ_ONLY_MESSAGE = "This token is read-only"
# Where a person makes a token that acts as them (scripts, the cairn CLI, seeding a project).
PERSONAL_TOKEN_WHERE = "in the project: Agents & tokens → New personal token"
PERSONAL_TOKEN_HINT = f"Use a personal token with full access ({PERSONAL_TOKEN_WHERE})."


def agent_token_refused(what: str) -> HTTPException:
    """403 for an agent token on an action only a person may do. Says so plainly and how to get
    the right token; the rule itself stays (callers decide when to raise it)."""
    return HTTPException(403, f"Agent tokens cannot {what}. {PERSONAL_TOKEN_HINT}")


# REST writes a "log" token may make: (method, path after /api/projects/{slug}/, own type).
# With an own type the item named by the `id` group must have been made by this token's agent
# (or by the user, for a token without an agent): log tokens never change other people's text.
_ID = r"(?P<id>[^/]+)"
LOG_ROUTES: tuple[tuple[str, re.Pattern[str], str | None], ...] = tuple(
    (method, re.compile("^" + pattern + "$"), own)
    for method, pattern, own in (
        ("POST", r"steps", None),
        ("POST", r"steps/start", None),
        ("PATCH", rf"steps/{_ID}", "step"),
        ("POST", rf"steps/{_ID}/finish", "step"),
        ("POST", r"runs", None),
        ("PATCH", rf"runs/{_ID}", "run"),
        ("POST", rf"runs/{_ID}/metrics", "run"),
        ("POST", rf"runs/{_ID}/attachments", "run"),  # files of its own runs
        ("POST", rf"runs/{_ID}/reproductions", None),  # a reproduction verdict (MCP twin)
        ("POST", r"findings", None),  # draft results; checking is for people (PLAN D5)
        ("POST", rf"findings/{_ID}/evidence", "finding"),
        ("POST", rf"findings/{_ID}/request-check", None),  # asking is fine (MCP request_check)
        ("POST", r"decisions", None),  # proposed only (create_decision_route)
        ("POST", r"tasks", None),  # never as done (create_task_route)
        ("POST", r"tasks/[^/]+/claim", None),  # not a task of someone else (claim_task_route)
        ("POST", r"task-agent-state/[^/]+", None),  # "I finished / wait" (update_task state=)
        ("POST", r"meetings", None),  # meeting notes (MCP create_meeting_notes)
        ("POST", r"docs/[^/]+/append", None),  # add to a doc, never rewrite it (append_to_doc)
        ("POST", r"issues", None),
        ("POST", rf"issues/{_ID}/affects", "issue"),
        ("POST", r"ideas", None),
        ("POST", rf"ideas/{_ID}/evidence", "idea"),
        ("POST", r"ideas/[^/]+/vote", None),
        ("POST", r"comments", None),
        ("PATCH", rf"comments/{_ID}", "comment"),
        ("POST", r"threads", None),
        ("POST", r"threads/[^/]+/posts", None),
        ("PATCH", rf"threads/[^/]+/posts/{_ID}", "post"),
        ("POST", r"follows", None),
        ("POST", r"attachments", None),
        ("POST", r"pointers/check", None),  # `cairn check` reports what it found
        # adding (never changing) data records, links and papers, like the MCP log tools
        ("POST", r"datasets", None),
        ("POST", r"pointers", None),
        ("POST", r"pointers/bulk", None),
        ("POST", r"links", None),
        ("POST", r"papers", None),
        ("POST", r"suggestions", None),
    )
)

# Set by MCP (`allow_log_writes()`) around a tool that only logs work.
_log_write_ok: ContextVar[bool] = ContextVar("cairn_log_write_ok", default=False)


@contextmanager
def allow_log_writes() -> Iterator[None]:
    """Let a "log" token write inside this block. MCP's run_tool wraps the log-allowed tools
    in it (the tool list is in mcp_server); REST uses LOG_ROUTES instead."""
    token = _log_write_ok.set(True)
    try:
        yield
    finally:
        _log_write_ok.reset(token)


def _own(db: Session, project: Project, actor: Actor, entity_type: str, key: str) -> bool:
    from cairn import entities

    try:
        row = entities.get_entity(db, project.id, entity_type, key)
    except Exception:  # noqa: BLE001 - an unknown type is not "own"
        return False
    if row is None:
        return True  # the route answers 404 itself
    return (
        getattr(row, "created_by_user_id", None) == actor.user_id
        and getattr(row, "created_by_agent_id", None) == actor.agent_id
    )


def log_write_allowed(db: Session, project: Project, actor: Actor) -> bool:
    """May this "log" token make the current write (LOG_ROUTES, or an MCP log tool)?"""
    if _log_write_ok.get():
        return True
    ctx, method = _request_ctx.get(), _request_method.get()
    if ctx is None or method is None:
        return False
    path = ctx[0]
    prefix = f"/api/projects/{project.slug}/"
    if not path.startswith(prefix):
        return False
    rest = path[len(prefix) :].rstrip("/")
    for m, pattern, own in LOG_ROUTES:
        if m != method:
            continue
        found = pattern.match(rest)
        if found is None:
            continue
        if own is None:
            return True
        return _own(db, project, actor, own, unquote(found.group("id")))
    return False


def token_may_write(db: Session, project: Project, actor: Actor) -> bool:
    """The token scopes allow this write: "write", or "log" for a log-allowed write."""
    if "write" in actor.scopes:
        return True
    return "log" in actor.scopes and log_write_allowed(db, project, actor)


def require_token_write(db: Session, project: Project, actor: Actor) -> None:
    """403 unless the token may make this write (and its agent is not paused)."""
    if actor.is_paused:
        raise HTTPException(403, PAUSED_MESSAGE)
    if not token_may_write(db, project, actor):
        raise HTTPException(403, LOG_ONLY_MESSAGE if "log" in actor.scopes else READ_ONLY_MESSAGE)


def require_project_role(
    db: Session, slug: str, actor: Actor, role: str = "viewer", *, section: str | None = None
) -> Project:
    """Return the project if `actor` has at least `role` in it, else raise.

    `section`: the part of the project the request is about (enums.SECTIONS or PROJECT_WIDE);
    module L uses it to limit guests to their scopes. None = not said (old callers).

    404 if the project does not exist or is private and the actor is not a member.
    401 if anonymous and role > viewer. 403 if logged in but the role or token scope is too low.
    409 for commenter/editor writes in an archived project.
    """
    if section is not None and section not in KNOWN_SECTIONS:
        raise ValueError(f"Unknown section {section!r}")
    project = get_project_by_slug(db, slug)
    if project is None or not actor.allows_project(project.id):
        raise HTTPException(404, "Project not found")
    actual = project_role(db, project, actor)
    if actual is None and project.visibility != "public":
        raise HTTPException(404, "Project not found")
    _check_section(db, project, actor, actual, role, section)
    if ROLE_RANK[role] <= ROLE_RANK["viewer"]:
        return project
    if actor.is_anonymous:
        raise HTTPException(401, "Please log in to make changes")
    require_token_write(db, project, actor)
    if actual is None or ROLE_RANK[actual] < ROLE_RANK[role]:
        raise HTTPException(403, f"You need the {role} role in this project")
    if project.archived_at is not None and role in ("commenter", "editor"):
        raise HTTPException(409, ARCHIVED_MESSAGE)
    return project


# The lowest role that may write comments, react, follow-up in discussions. v1 let every member
# (also viewers) do this and v1 tests rely on it, so it stays "viewer" for now. Module L may raise
# it to "commenter" (SPEC-V2: viewer = read only) together with the v1 tests that need it.
COMMENT_ROLE = "viewer"


def require_comment_access(
    db: Session,
    slug: str,
    actor: Actor,
    *,
    section: str | None,
    login_message: str = "Please log in to comment",
    member_message: str = "Only project members can comment",
    ref: tuple[str, str] | None = None,
) -> tuple[Project, str]:
    """Project + role of a member who may write comments, reactions or discussion posts.

    Needs a logged-in member with at least COMMENT_ROLE and a write-capable token, in a project
    that is not archived. Returns (project, role).

    `ref` (type, id) is the target when it comes in the request body: a guest whose scopes list
    single items (doc:<id>) may then comment on those items, and only on those.
    """
    if ref is not None:
        project = require_project_role(db, slug, actor, "viewer", section=PROJECT_WIDE)
        if project_role(db, project, actor) == "guest" and project.visibility != "public":
            require_ref_access(db, project, actor, ref[0], ref[1], "read")
    else:
        project = require_project_role(db, slug, actor, "viewer", section=section)
    if actor.is_anonymous:
        raise HTTPException(401, login_message)
    require_token_write(db, project, actor)
    role = project_role(db, project, actor)
    if role is None:
        raise HTTPException(403, member_message)
    if ROLE_RANK.get(role, 0) < ROLE_RANK[COMMENT_ROLE]:
        raise HTTPException(403, f"You need the {COMMENT_ROLE} role in this project")
    if role == "guest" and not GuestScope.parse(membership_scopes(db, project, actor)).comment:
        raise HTTPException(403, "Guests can only read here. Ask an owner to allow comments.")
    refuse_if_archived(project)
    return project, role


# --------------------------------------------------------------------------- can()

# action -> the lowest role that may do it
ACTION_ROLES: dict[str, str] = {
    "read": "viewer",
    "comment": COMMENT_ROLE,
    "write": "editor",
    "manage": "owner",
}


def _ref_of(value: str | tuple[str, str] | None) -> tuple[str | None, tuple[str, str] | None]:
    """(section, ref) from a section name, an entity ref tuple or a "type:id" string."""
    if value is None:
        return None, None
    if isinstance(value, tuple):
        return section_for_entity(value[0]), (value[0], value[1])
    if value in KNOWN_SECTIONS:
        return value, None
    if ":" in value:
        t, i = value.split(":", 1)
        return section_for_entity(t), (t, i)
    raise ValueError(f"Unknown section or ref {value!r}")


def can(
    actor: Actor,
    project: Project,
    action: str,
    ref_or_section: str | tuple[str, str] | None = None,
    *,
    db: Session | None = None,
) -> bool:
    """May `actor` do `action` ("read" | "comment" | "write" | "manage") on a section
    ("results", ...) or an entity ref (("doc", id) or "doc:<id>") of `project`?

    - read: members and (public projects) everyone. A guest of a private project only the
      sections and refs in their scopes (None or PROJECT_WIDE = "can open the project at all").
    - comment: members with COMMENT_ROLE or more; a guest only with the "comment" scope and only
      where they can read.
    - write: editors and owners. manage: owners. Never with a read-only token, never anonymous.
    - archived projects: only "read" and "manage".
    """
    db = db or object_session(project)
    if db is None:
        raise ValueError("can() needs a session: pass db=")
    if action not in ACTION_ROLES:
        raise ValueError(f"Unknown action {action!r}")
    section, ref = _ref_of(ref_or_section)
    if not actor.allows_project(project.id):
        return False
    m = membership_of(db, project, actor)
    actual = m.role if m is not None else None
    scope: GuestScope | None = None
    if actual == "guest" and project.visibility != "public":
        scope = GuestScope.parse(m.scopes if m is not None else [])

    def readable() -> bool:
        if scope is None:
            return actual is not None or project.visibility == "public"
        if section is None or section == PROJECT_WIDE:
            return True
        vis = Visibility(db, project, scope)
        return vis.allows(*ref) if ref is not None else vis.section(section)

    if action == "read":
        return readable()
    if actor.is_anonymous or actual is None or actor.is_paused:
        return False
    if not token_may_write(db, project, actor):
        return False
    if project.archived_at is not None and action != "manage":
        return False
    if actual == "guest":
        if action != "comment":
            return False
        own = scope if scope is not None else GuestScope.parse(m.scopes if m else [])
        return own.comment and readable()
    return ROLE_RANK.get(actual, 0) >= ROLE_RANK[ACTION_ROLES[action]]


ARCHIVED_MESSAGE = "This project is archived. An owner can unarchive it in Settings."


def refuse_if_archived(project: Project) -> None:
    """409 for writes to an archived project (it is read-only)."""
    if project.archived_at is not None:
        raise HTTPException(409, ARCHIVED_MESSAGE)


@dataclass
class ProjectContext:
    """What project-scoped endpoints get from the `project_viewer/editor/owner` dependencies."""

    project: Project
    actor: Actor
    role: str | None  # the actor's membership role, None for non-members of public projects
    db: Session


def _ctx_dependency(min_role: str, section: str | None = None):
    def dep(
        slug: str, actor: Actor = Depends(current_actor), db: Session = Depends(get_db)
    ) -> ProjectContext:
        project = require_project_role(db, slug, actor, min_role, section=section)
        return ProjectContext(
            project=project, actor=actor, role=project_role(db, project, actor), db=db
        )

    dep.__name__ = f"project_{min_role}" + (f"_{section}" if section else "")
    return dep


@cache
def project_dep(min_role: str, section: str | None = None):  # noqa: ANN201
    """FastAPI dependency giving a ProjectContext for `min_role` in `section`.

    Use as: ctx: ProjectContext = Depends(project_dep("editor", "ideas"))
    (the route path must contain {slug}). Cached, so each (role, section) is one function.
    """
    if section is not None and section not in KNOWN_SECTIONS:
        raise ValueError(f"Unknown section {section!r}")
    return _ctx_dependency(min_role, section)


# Without a section (old style). New code uses project_dep(role, section).
project_viewer = _ctx_dependency("viewer")
project_editor = _ctx_dependency("editor")
project_owner = _ctx_dependency("owner")


def normalize_scopes(db: Session, project: Project, scopes: list[str] | None) -> list[str]:
    """Check and clean guest scopes. Sections stay as they are; refs are turned into
    "type:<id>" (files keep their path). Raises 422 with a simple message for a bad item."""
    from cairn import entities
    from cairn.wikilinks import normalize_type

    out: list[str] = []
    for raw in scopes or []:
        item = str(raw).strip()
        if not item:
            continue
        if item == COMMENT_SCOPE or item in SECTIONS:
            norm = item
        elif ":" in item:
            t, key = item.split(":", 1)
            etype = normalize_type(t)
            if etype is None or etype in ("project", "comment"):
                raise HTTPException(422, f"Unknown item type in scope {item!r}")
            row = entities.get_entity(db, project.id, etype, key.strip())
            if row is None:
                raise HTTPException(422, f"Scope {item!r}: no such item in this project")
            norm = f"file:{row.path}" if etype == "file" else f"{etype}:{row.id}"
        else:
            raise HTTPException(
                422, f"Unknown scope {item!r}. Use a section ({', '.join(SECTIONS)}) or type:id."
            )
        if norm not in out:
            out.append(norm)
    return out
