"""Module L: the public side of a share link (SPEC-V2 L). Prefix: /api/share/{token}.

No account is needed. This router never uses the session cookie or API tokens: the token in the
URL is the permission, and the only write is a visitor comment (when the link allows comments).

Routes:
  GET  ""                                  what the link shows (title, project name, items)
  POST /unlock {password}                  for links with a password: gives a key (12 hours)
  GET  /items/{type}/{key}                 one shared item as Markdown (+ a few fields)
  GET  /entities/{type}/{key}              wikilink lookup inside the share (soft)
  GET  /comments?target_type=&target_id=   comments on a shared item (when comments are on)
  POST /comments                           add a visitor comment (name + text; rate-limited)
  GET  /attachments/{att_id}               a figure of a shared item

Links with a password: send the key from /unlock as header `X-Share-Key` (or `?k=` for images).

Least exposure (P9): Markdown is rewritten on the server. A wikilink or app link to an item
that is not shared becomes the plain text "private item" (no title). Images of items that are
not shared are removed.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import threading
import time
from collections import deque
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from cairn import entities
from cairn.api.shares import SECTION_TYPES, share_items, share_scope, share_status
from cairn.auth import LoginThrottle, sha256_hex, verify_password
from cairn.config import get_settings
from cairn.db import SessionLocal, begin_write, get_db, utcnow
from cairn.models.core import Agent, Attachment, Link, Project, User
from cairn.models.docs import Comment
from cairn.models.sharing import Share
from cairn.permissions import Visibility, remember_visibility
from cairn.schemas.core import EntityLookupOut
from cairn.wikilinks import WIKILINK, WikiRef, normalize_type, resolve_wikilink

router = APIRouter(tags=["sharing"])

PRIVATE = "*private item*"
KEY_HOURS = 12
MAX_COMMENT_CHARS = 2000
MAX_NAME_CHARS = 80


# --------------------------------------------------------------------------- schemas


class ShareItemRef(BaseModel):
    type: str
    id: str
    title: str
    status: str | None = None
    stage: str | None = None
    number: int | None = None


class ShareViewOut(BaseModel):
    title: str
    project_name: str
    kind: Literal["entity", "section", "collection", ""]
    section: str | None
    allow_comments: bool
    needs_password: bool
    locked: bool  # needs a password and no valid key was sent
    expires_at: datetime | None
    items: list[ShareItemRef]


class ShareField(BaseModel):
    label: str
    value: str


class ShareAttachmentOut(BaseModel):
    id: str
    filename: str
    content_type: str
    caption: str = ""
    url: str


class ShareItemOut(BaseModel):
    type: str
    id: str
    title: str
    markdown: str
    fields: list[ShareField]
    comments_allowed: bool
    comment_count: int
    updated_at: datetime | None
    # the item's own figures and files (a result's figure is its main content)
    attachments: list[ShareAttachmentOut] = []


class UnlockIn(BaseModel):
    password: str = Field(min_length=1, max_length=200)


class UnlockOut(BaseModel):
    key: str
    expires_at: datetime


class ShareCommentAuthor(BaseModel):
    name: str
    kind: Literal["person", "agent", "external"]


class ShareCommentOut(BaseModel):
    id: str
    parent_id: str | None
    anchor: dict[str, Any] | None
    body: str
    author: ShareCommentAuthor
    created_at: datetime
    resolved: bool


class ShareCommentIn(BaseModel):
    target_type: str
    target_id: str
    body: str = Field(min_length=1, max_length=MAX_COMMENT_CHARS)
    guest_name: str = Field(min_length=1, max_length=MAX_NAME_CHARS)
    parent_id: str | None = None
    anchor: dict[str, Any] | None = None


# --------------------------------------------------------------------------- access


def _aware(ts: datetime | None) -> datetime | None:
    if ts is None:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def share_by_token(db: Session, token: str) -> Share:
    """The share of a token. 404 when unknown or stopped, 410 when expired."""
    share = db.scalar(select(Share).where(Share.token_hash == sha256_hex(token.strip())))
    if share is None or share_status(share) == "revoked":
        raise HTTPException(404, "This link does not work. It may have been stopped.")
    if share_status(share) == "expired":
        raise HTTPException(
            410, "This link has expired. Ask the person who shared it for a new one."
        )
    return share


def _sign(share: Share, exp: int) -> str:
    secret = get_settings().secret_key.encode()
    msg = f"{share.id}.{share.password_hash or ''}.{exp}".encode()
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()[:40]


def make_key(share: Share) -> tuple[str, datetime]:
    exp_dt = utcnow() + timedelta(hours=KEY_HOURS)
    exp = int(exp_dt.timestamp())
    return f"{exp}.{_sign(share, exp)}", exp_dt


def key_ok(share: Share, key: str | None) -> bool:
    """A key from /unlock that is still valid (a new password makes old keys stop working)."""
    if share.password_hash is None:
        return True
    if not key or "." not in key:
        return False
    exp_s, sig = key.split(".", 1)
    if not exp_s.isdigit() or int(exp_s) < int(time.time()):
        return False
    return hmac.compare_digest(sig, _sign(share, int(exp_s)))


def _key_from(request: Request) -> str | None:
    return request.headers.get("x-share-key") or request.query_params.get("k")


class ShareAccess:
    """A share that the request may read: the share, its project and what it shows."""

    def __init__(
        self, db: Session, share: Share, project: Project, key: str | None, token: str = ""
    ):
        self.db, self.share, self.project, self.key, self.token = db, share, project, key, token
        self.vis: Visibility = Visibility(db, project, share_scope(share))
        remember_visibility(db, self.vis)

    def allows(self, entity_type: str, entity_id: str) -> bool:
        return self.vis.allows(entity_type, entity_id)


def share_access(token: str, request: Request, db: Session = Depends(get_db)) -> ShareAccess:
    """FastAPI dependency: the open share of the token, unlocked (401 if a password is needed)."""
    share = share_by_token(db, token)
    project = db.get(Project, share.project_id)
    if project is None:
        raise HTTPException(404, "This link does not work. It may have been stopped.")
    key = _key_from(request)
    if not key_ok(share, key):
        raise HTTPException(401, "This link needs a password.")
    return ShareAccess(db, share, project, key if share.password_hash else None, token.strip())


def _count_view(share_id: str) -> None:
    """views += 1 in its own short write (a Core update: no vault file change, no event)."""
    try:
        with SessionLocal() as s:
            begin_write(s)
            s.execute(
                update(Share)
                .where(Share.id == share_id)
                .values(views=Share.views + 1, last_viewed_at=utcnow())
            )
            s.commit()
    except Exception:  # noqa: BLE001
        return


# --------------------------------------------------------------------------- rate limits


class CommentLimiter:
    """At most `per_minute` and `per_hour` visitor comments per share and client address."""

    def __init__(self, per_minute: int = 5, per_hour: int = 30) -> None:
        self.per_minute, self.per_hour = per_minute, per_hour
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and q[0] <= now - 3600:
                q.popleft()
            if len(q) >= self.per_hour or sum(1 for t in q if t > now - 60) >= self.per_minute:
                return False
            q.append(now)
            if len(self._hits) > 20_000:
                for k in [k for k, v in self._hits.items() if not v]:
                    del self._hits[k]
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


comment_limiter = CommentLimiter()
unlock_throttle = LoginThrottle(per_email=10, per_address=50, window_s=900.0)


# --------------------------------------------------------------------------- Markdown


_CODE = re.compile(r"(```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)|`[^`\n]*`)")
_MD_LINK = re.compile(r"(!?)\[([^\]\n]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")


def item_path(token: str, entity_type: str, entity_id: str) -> str:
    """URL of a shared item in the shared view (frontend route /s/:token/*)."""
    return f"/s/{token}/i/{entity_type}/{quote(entity_id, safe='/')}"


def _ref_key(t: str, row: Any) -> str:
    return row.path if t == "file" else row.id


def rewrite_markdown(md: str, acc: ShareAccess, token: str) -> str:
    """Make Markdown safe to show in a share: links to items that are not shared become
    "private item"; links to shared items open them inside the share."""
    if not md:
        return ""
    parts = _CODE.split(md)
    out: list[str] = []
    for n, part in enumerate(parts):
        out.append(part if n % 2 == 1 else _rewrite_text(part, acc, token))
    return "".join(out)


def _rewrite_text(text: str, acc: ShareAccess, token: str) -> str:
    db, project = acc.db, acc.project

    def wiki(m: re.Match[str]) -> str:
        target = m.group(1).strip()
        label = (m.group(2) or "").strip() or None
        etype, key = None, target
        if ":" in target:
            t, k = target.split(":", 1)
            if normalize_type(t):
                etype, key = normalize_type(t), k.strip()
        hit = resolve_wikilink(db, project.id, WikiRef(raw=m.group(0), type=etype, key=key))
        if hit is None:
            return label or (key if etype is None else PRIVATE)
        t, row = hit
        if not acc.allows(t, _ref_key(t, row)) and not acc.allows(t, row.id):
            return PRIVATE
        title = label or entities.entity_title(t, row)
        return f"[{_md_escape(title)}]({item_path(token, t, _ref_key(t, row))})"

    def link(m: re.Match[str]) -> str:
        bang, label, url = m.group(1), m.group(2), m.group(3)
        base = get_settings().base_url.rstrip("/")
        path = url[len(base) :] if base and url.startswith(base + "/") else url
        att = re.match(
            rf"^/api/projects/{re.escape(project.slug)}/attachments/([A-Za-z0-9_-]+)(?:/download)?",
            path,
        )
        if att:
            att_id = att.group(1)
            if acc.allows("attachment", att_id):
                src = f"/api/share/{token}/attachments/{att_id}"
                if acc.key:
                    src += f"?k={acc.key}"
                return f"{bang}[{label}]({src})"
            return PRIVATE
        if path.startswith(f"/p/{project.slug}/") or path == f"/p/{project.slug}":
            hit = _app_url_ref(db, project, path)
            if hit is not None and bang == "" and acc.allows(*hit):
                return f"[{label}]({item_path(token, *hit)})"
            return PRIVATE
        if path.startswith("/api/"):
            return PRIVATE
        return m.group(0)

    text = WIKILINK.sub(wiki, text)
    return _MD_LINK.sub(link, text)


# app URL segment (/p/<slug>/<segment>/<key>) -> entity type
_APP_PATHS: dict[str, str] = {
    "results": "finding",
    "ideas": "idea",
    "discussions": "thread",
    "literature": "paper",
    "datasets": "dataset",
    "issues": "issue",
    "tasks": "task",
    "decisions": "decision",
    "docs": "doc",
    "meetings": "meeting",
    "runs": "run",
    "steps": "step",
    "boards": "board",
    "submissions": "submission",
    "files": "file",
}


def _app_url_ref(db: Session, project: Project, path: str) -> tuple[str, str] | None:
    """(type, key) of an app URL like /p/<slug>/ideas/3, if it names one entity."""
    rest = path.split("?", 1)[0].split("#", 1)[0][len(f"/p/{project.slug}") :].strip("/")
    segs = [s for s in rest.split("/") if s]
    if len(segs) < 2 or segs[0] not in _APP_PATHS:
        return None
    t = _APP_PATHS[segs[0]]
    key = "/".join(segs[1:]) if t == "file" else segs[1]
    row = entities.get_entity(db, project.id, t, key)
    return (t, _ref_key(t, row)) if row is not None else None


def _md_escape(text: str) -> str:
    return text.replace("[", "\\[").replace("]", "\\]")


def _fmt(value: Any) -> str:
    if value is None or value == "" or value == [] or value == {}:
        return ""
    if isinstance(value, datetime):
        return _aware(value).strftime("%Y-%m-%d")  # type: ignore[union-attr]
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return str(value)


def _sections(*pairs: tuple[str, str | None]) -> str:
    return "\n\n".join(
        f"## {name}\n\n{text.strip()}" for name, text in pairs if (text or "").strip()
    )


def _join(*parts: str) -> str:
    return "\n\n".join(p.strip() for p in parts if p and p.strip())


def _code(obj: Any) -> str:
    if not obj:
        return ""
    return "```json\n" + json.dumps(obj, indent=2, sort_keys=True, default=str) + "\n```"


def _read_vault_file(project: Project, path: str, keep_front: bool = False) -> str:
    """Text of a Markdown file of the project folder (module S), or "" when it cannot be read.
    With keep_front, the raw text (front matter included) is returned."""
    try:
        from cairn.vault.engine import project_dir

        root = Path(project_dir(project.slug)).resolve()
    except Exception:  # noqa: BLE001
        return ""
    target = (root / path).resolve()
    if root not in target.parents or target.suffix.lower() not in (".md", ".markdown", ".txt"):
        return ""
    if any(p.startswith(".") for p in Path(path).parts):
        return ""
    try:
        if target.stat().st_size > 2_000_000:
            return "*This file is too large to show here.*"
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    if keep_front:
        return text
    if text.startswith("---\n"):  # front matter: show the body only
        end = text.find("\n---", 4)
        if end != -1:
            text = text[end + 4 :].lstrip("\n")
    return text


def render_item(db: Session, project: Project, t: str, row: Any) -> tuple[str, list[ShareField]]:
    """(Markdown, fields) of one entity for the shared view. Never emails or user ids."""
    f: list[tuple[str, Any]] = []
    md = ""
    if t == "project":
        md = row.start_here or row.description or ""
    elif t == "doc":
        md, f = row.body, [("Kind", row.kind)]
    elif t == "meeting":
        md, f = row.notes, [("Date", row.date), ("Attendees", row.attendees)]
    elif t == "finding":
        md, f = row.body, [("Status", row.status), ("Stage", row.stage)]
    elif t == "idea":
        md = _join(
            row.body,
            _sections(
                ("Motivation", row.motivation),
                ("Hypothesis", row.hypothesis),
                ("Expected outcome", row.expected_outcome),
            ),
        )
        f = [("Status", row.status), ("Effort", row.effort), ("Risk", row.risk), ("Tags", row.tags)]
    elif t == "decision":
        md = _sections(
            ("Context", row.context), ("Decision", row.decision), ("Alternatives", row.alternatives)
        )
        f = [("Status", row.status), ("Decided on", row.decided_on)]
    elif t == "issue":
        md = _join(row.body, _sections(("Workaround", row.workaround)))
        f = [
            ("Status", row.status),
            ("Kind", row.kind),
            ("Severity", row.severity),
            ("Stage", row.stage),
        ]
    elif t == "task":
        md = row.body
        f = [
            ("Status", row.status),
            ("Priority", row.priority),
            ("Due", row.due_date),
            ("Stage", row.stage),
        ]
    elif t == "run":
        md = _join(
            row.intent,
            _sections(
                ("Model", row.model_summary),
                ("Config", _code(row.config)),
                ("Metrics", _code(row.metrics)),
            ),
        )
        f = [("Status", row.status), ("Group", row.group), ("Started", row.started_at)]
    elif t == "dataset":
        md = _join(row.description, _sections(("Card", _code(row.card))))
        f = [
            ("Role", row.role),
            ("Status", row.status),
            ("Version", row.version),
            ("License", row.license),
        ]
    elif t == "step":
        cmd = f"```bash\n{row.command}\n```" if row.command else ""
        md = _join(row.why, _sections(("How", row.how), ("Command", cmd)))
        f = [("Stage", row.stage), ("Status", row.status), ("Started", row.started_at)]
    elif t == "thread":
        from cairn.models.talk import Post

        posts = list(
            db.scalars(select(Post).where(Post.thread_id == row.id).order_by(Post.created_at))
        )
        chunks = []
        for p in posts:
            who = _actor_name(db, p.created_by_user_id, p.created_by_agent_id)
            chunks.append(f"### {who} · {_fmt(p.created_at)}\n\n{p.body}")
        md = _join(*chunks, _sections(("Resolution", row.resolution)))
        f = [("Category", row.category), ("Status", row.status)]
    elif t == "board":
        from cairn.models.ideas import BoardNote

        notes = list(
            db.scalars(
                select(BoardNote)
                .where(BoardNote.board_id == row.id)
                .order_by(BoardNote.cluster, BoardNote.created_at)
            )
        )
        lines: list[str] = []
        cluster = None
        for n in notes:
            if (n.cluster or "") != cluster:
                cluster = n.cluster or ""
                lines.append(f"\n### {cluster or 'Notes'}\n")
            votes = sum(int(v) for v in (n.votes or {}).values() if isinstance(v, int | float))
            lines.append(f"- {n.text}" + (f" ({votes} votes)" if votes else ""))
        md = _join(row.prompt, "\n".join(lines))
        f = [("Status", row.status)]
    elif t == "paper":
        md = _join(
            row.abstract or "",
            _sections(
                ("Why it matters", getattr(row, "why", "")), ("Notes", getattr(row, "notes", ""))
            ),
        )
        f = [
            ("Authors", getattr(row, "authors", None)),
            ("Year", getattr(row, "year", None)),
            ("Venue", getattr(row, "venue", None)),
            ("Status", row.status),
        ]
    elif t == "file":
        md = _read_vault_file(project, row.path)
    else:  # chapter, submission, repo and anything new: the main text + status
        for attr in ("summary", "why", "body", "notes", "description", "intent", "prompt"):
            value = getattr(row, attr, None)
            if isinstance(value, str) and value.strip():
                md = value
                break
        f = [
            (label, getattr(row, attr, None))
            for label, attr in (
                ("Status", "status"),
                ("Stage", "stage"),
                ("Venue", "venue"),
                ("Deadline", "deadline"),
            )
        ]
    fields = [ShareField(label=k, value=_fmt(v)) for k, v in f if _fmt(v)]
    return md or "", fields


def _actor_name(db: Session, user_id: str | None, agent_id: str | None) -> str:
    user = db.get(User, user_id) if user_id else None
    agent = db.get(Agent, agent_id) if agent_id else None
    if agent is not None:
        return f"{agent.name} (for {user.name})" if user else agent.name
    return user.name if user else "someone"


def _chapter_items(acc: ShareAccess, token: str, chapter_id: str) -> str:
    """For a shared chapter: the items that are part of it (only shared ones by name)."""
    rows = acc.db.scalars(
        select(Link).where(
            Link.project_id == acc.project.id,
            Link.rel == "part_of",
            Link.dst_type == "chapter",
            Link.dst_id == chapter_id,
        )
    )
    infos = entities.resolve_many(acc.db, acc.project, [(r.src_type, r.src_id) for r in rows])
    lines, hidden = [], 0
    for (t, i), info in sorted(infos.items(), key=lambda kv: kv[1].title.lower()):
        if acc.allows(t, i):
            lines.append(f"- [{_md_escape(info.title)}]({item_path(token, t, i)})")
        else:
            hidden += 1
    if hidden:
        lines.append(f"- {hidden} private item{'s' if hidden != 1 else ''}")
    return "## In this chapter\n\n" + "\n".join(lines) if lines else ""


# --------------------------------------------------------------------------- routes


@router.get("", response_model=ShareViewOut)
def open_share(
    token: str, request: Request, count: bool = True, db: Session = Depends(get_db)
) -> ShareViewOut:
    """What the link shows. With a password and no valid key: locked (no title, no items).

    `count=false`: a refetch by the same open page (after a comment, on focus), not a new view."""
    share = share_by_token(db, token)
    project = db.get(Project, share.project_id)
    if project is None:
        raise HTTPException(404, "This link does not work. It may have been stopped.")
    target = share.target or {}
    locked = not key_ok(share, _key_from(request))
    if locked:
        return ShareViewOut(
            title="",
            project_name="",
            kind="",
            section=None,
            allow_comments=False,
            needs_password=True,
            locked=True,
            expires_at=share.expires_at,
            items=[],
        )
    items = [ShareItemRef(**i.model_dump(exclude={"url"})) for i in share_items(db, project, share)]
    out = ShareViewOut(
        title=share.title or project.name,
        project_name=project.name,
        kind=target.get("kind", ""),
        section=target.get("section"),
        allow_comments=share.allow_comments,
        needs_password=share.password_hash is not None,
        locked=False,
        expires_at=share.expires_at,
        items=items,
    )
    if count:
        _count_view(share.id)
    return out


def _unlock_check(token: str, password: str, address: str) -> UnlockOut:
    with SessionLocal() as db:
        share = share_by_token(db, token)
        if share.password_hash is None:
            key, exp = make_key(share)
            return UnlockOut(key=key, expires_at=exp)
        throttle_key = "share:" + share.id
        if not unlock_throttle.start(throttle_key, address):
            raise HTTPException(429, "Too many tries. Please wait a few minutes.")
        if not verify_password(share.password_hash, password):
            raise HTTPException(403, "Wrong password")
        unlock_throttle.succeeded(throttle_key, address)
        key, exp = make_key(share)
        return UnlockOut(key=key, expires_at=exp)


@router.post("/unlock", response_model=UnlockOut)
async def unlock(token: str, body: UnlockIn, request: Request) -> UnlockOut:
    """Check the password of a link. The key opens the link for 12 hours (send it as the
    X-Share-Key header). No database write, no write lock."""
    from cairn.auth import hash_limiter

    address = request.client.host if request.client else ""
    return await anyio.to_thread.run_sync(
        _unlock_check, token, body.password, address, limiter=hash_limiter()
    )


def _visible_row(acc: ShareAccess, entity_type: str, key: str) -> tuple[str, Any]:
    t = normalize_type(entity_type) or entity_type
    row = entities.get_entity(acc.db, acc.project.id, t, key)
    if row is None or not (acc.allows(t, _ref_key(t, row)) or acc.allows(t, row.id)):
        raise HTTPException(404, "This item is not part of the link")
    if t not in SECTION_TYPES.get(_section_of(t), ()) and t != "project":
        raise HTTPException(404, "This item is not part of the link")
    if t == "file" and not shared_file_ok(acc.vis, row.path):
        raise HTTPException(404, "This item is not part of the link")
    return t, row


def shared_file_ok(vis: Visibility, path: str) -> bool:
    """A share of the Files section shows free Markdown files only (notes people added). Item
    files, comment files and other machine files of the folder are shown only when that exact
    file was shared (P9 least exposure)."""
    from cairn.vault import reader

    if ("file", path) in vis.ref_ids:
        return not any(x.startswith(".") for x in path.split("/"))
    from cairn.permissions import generated_file

    # decks and status.md quote items of every section: only when that exact file is shared
    return reader.kind_of(path)[0] == "free" and not generated_file(path)


def _attachments_of(acc: ShareAccess, t: str, row: Any) -> list[ShareAttachmentOut]:
    if t in ("file", "project"):
        return []
    rows = acc.db.scalars(
        select(Attachment)
        .where(
            Attachment.project_id == acc.project.id,
            Attachment.target_type == t,
            Attachment.target_id == row.id,
        )
        .order_by(Attachment.created_at, Attachment.id)
    )
    out = []
    for a in rows:
        if not acc.allows("attachment", a.id):
            continue
        url = f"/api/share/{acc.token}/attachments/{a.id}"
        if acc.key:
            url += f"?k={acc.key}"
        out.append(
            ShareAttachmentOut(
                id=a.id,
                filename=a.filename,
                content_type=a.content_type,
                caption=a.caption or "",
                url=url,
            )
        )
    return out


def _with_figures(md: str, atts: list[ShareAttachmentOut]) -> str:
    """Show the item's images after its text (unless the text embeds them already), so the
    shared view shows a result's figure like the result page does."""
    figs = [
        a for a in atts if a.content_type.startswith("image/") and f"/attachments/{a.id}" not in md
    ]
    if not figs:
        return md
    lines = []
    for a in figs:
        img = f"![{_md_escape(a.caption or a.filename)}]({a.url})"
        # the caption as visible text too (the alt text alone is not shown under the figure)
        cap = " ".join(a.caption.split()).replace("*", "\\*")
        lines.append(f"{img}\n\n*{_md_escape(cap)}*" if cap else img)
    return _join(md, "\n\n".join(lines))


# --------------------------------------------------------------------------- shared decks (P)
# A shared deck keeps the Marp display settings of its front matter (theme, size, footer, ...)
# and its figures (`../attachments/<file>` paths) load through the share. Other front matter
# keys (owner, sources, presented, ...) stay private (P9 least exposure).

DECK_DISPLAY_KEYS = (
    "marp",
    "theme",
    "paginate",
    "size",
    "math",
    "footer",
    "header",
    "class",
    "style",
)
_DECK_RE = re.compile(r"^presentations/[^/]+\.md$")


def is_deck_path(path: str | None) -> bool:
    return bool(path) and bool(_DECK_RE.match(path or ""))


def _deck_front(project: Project, path: str) -> dict[str, Any]:
    from cairn.presentations import _front

    text = _read_vault_file(project, path, keep_front=True)
    return _front(text) if text.startswith("---") else {}


def _deck_images(acc: ShareAccess, text: str) -> dict[str, str]:
    """{image path as written in the deck: attachment id} for figures of the project folder."""
    import posixpath

    from cairn.presentations import DECKS_DIR, IMAGE_SRC
    from cairn.vault import context as vctx

    out: dict[str, str] = {}
    for m in IMAGE_SRC.finditer(text or ""):
        src = m.group(1)
        if src in out or re.match(r"^([a-z]+:|/)", src):
            continue
        rel = posixpath.normpath(posixpath.join(DECKS_DIR, src))
        if rel.startswith("..") or not rel.startswith("attachments/"):
            continue
        ref = vctx.ref_of_path(acc.db, acc.project.id, rel)
        if ref and ref[0] == "attachment" and ref[1]:
            out[src] = ref[1]
    return out


def _shared_decks(acc: ShareAccess) -> list[str]:
    """Paths of the decks this share names one by one (a deck is shown only when that exact
    file is shared, see shared_file_ok)."""
    return sorted({k for t, k in acc.vis.ref_ids if t == "file" and is_deck_path(k)})


def _deck_attachment_ids(acc: ShareAccess) -> set[str]:
    """Attachment ids that a shared deck shows as figures: the share allows those files."""
    ids: set[str] = set()
    for path in _shared_decks(acc):
        ids.update(_deck_images(acc, _read_vault_file(acc.project, path)).values())
    return ids


def _shared_deck_markdown(acc: ShareAccess, path: str, body: str) -> str:
    """The deck as the shared view shows it: display front matter + body with figure URLs."""
    import yaml

    images = _deck_images(acc, body)
    if images:

        def fix(m: re.Match[str]) -> str:
            src = m.group(1)
            att_id = images.get(src)
            if att_id is None:
                return m.group(0)
            url = f"/api/share/{acc.token}/attachments/{att_id}"
            if acc.key:
                url += f"?k={quote(acc.key, safe='')}"
            return m.group(0).replace(src, url, 1)

        from cairn.presentations import IMAGE_SRC

        body = IMAGE_SRC.sub(fix, body)
    fm = _deck_front(acc.project, path)
    keep = {k: fm[k] for k in DECK_DISPLAY_KEYS if k in fm and isinstance(fm[k], str | int | bool)}
    if not keep:
        return body
    front = yaml.safe_dump(keep, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{front}\n---\n\n{body.lstrip()}"


def _section_of(t: str) -> str:
    from cairn.permissions import section_for_entity

    return section_for_entity(t)


@router.get("/items/{entity_type}/{key:path}", response_model=ShareItemOut)
def get_item(entity_type: str, key: str, acc: ShareAccess = Depends(share_access)) -> ShareItemOut:
    """One shared item, as Markdown that is safe to show (see rewrite_markdown)."""
    t, row = _visible_row(acc, entity_type, key)
    token = acc.token
    md, fields = render_item(acc.db, acc.project, t, row)
    md = rewrite_markdown(md, acc, token)
    if t == "file" and is_deck_path(row.path):
        md = _shared_deck_markdown(acc, row.path, md)
    atts = _attachments_of(acc, t, row)
    md = _with_figures(md, atts)
    if t == "chapter":
        md = _join(md, _chapter_items(acc, token, row.id))
    count = 0
    if acc.share.allow_comments:
        count = len(_comment_rows(acc, t, row.id))
    title = acc.project.name if t == "project" else entities.entity_title(t, row)
    return ShareItemOut(
        type=t,
        id=_ref_key(t, row),
        title=title,
        markdown=md,
        fields=fields,
        comments_allowed=acc.share.allow_comments,
        comment_count=count,
        updated_at=getattr(row, "updated_at", None),
        attachments=atts,
    )


@router.get("/entities/{entity_type}/{key:path}", response_model=EntityLookupOut)
def lookup(entity_type: str, key: str, acc: ShareAccess = Depends(share_access)) -> EntityLookupOut:
    """Wikilink lookup inside a share: shared items resolve (URL inside the share); everything
    else answers found=false with the title "private item" (nothing about it leaks)."""
    t = normalize_type(entity_type)
    if t is not None:
        hit = resolve_wikilink(acc.db, acc.project.id, WikiRef(raw=key, type=t, key=key))
        if hit is not None:
            ht, row = hit
            if acc.allows(ht, _ref_key(ht, row)) or acc.allows(ht, row.id):
                info = entities.info_for(acc.db, acc.project.slug, ht, row)
                out = EntityLookupOut(**info.as_dict())
                out.url = item_path(acc.token, ht, _ref_key(ht, row))
                return out
    return EntityLookupOut(type=t or entity_type, id="", title="private item", url="", found=False)


def _comment_rows(acc: ShareAccess, t: str, entity_id: str) -> list[Comment]:
    return list(
        acc.db.scalars(
            select(Comment)
            .where(
                Comment.project_id == acc.project.id,
                Comment.target_type == t,
                Comment.target_id == entity_id,
            )
            .order_by(Comment.created_at)
        )
    )


def _comment_out(acc: ShareAccess, c: Comment, token: str) -> ShareCommentOut:
    if c.guest_name and c.created_by_user_id is None:
        author = ShareCommentAuthor(name=c.guest_name, kind="external")
    else:
        name = _actor_name(acc.db, c.created_by_user_id, c.created_by_agent_id)
        author = ShareCommentAuthor(name=name, kind="agent" if c.created_by_agent_id else "person")
    return ShareCommentOut(
        id=c.id,
        parent_id=c.parent_id,
        anchor=c.anchor,
        body=rewrite_markdown(c.body, acc, token),
        author=author,
        created_at=c.created_at,
        resolved=c.resolved,
    )


@router.get("/comments", response_model=list[ShareCommentOut])
def list_comments(
    target_type: str = Query(...),
    target_id: str = Query(...),
    acc: ShareAccess = Depends(share_access),
) -> list[ShareCommentOut]:
    """Comments on a shared item. Only when the link allows comments."""
    if not acc.share.allow_comments:
        return []
    t, row = _visible_row(acc, target_type, target_id)
    token = acc.token
    return [_comment_out(acc, c, token) for c in _comment_rows(acc, t, row.id)]


@router.post("/comments", response_model=ShareCommentOut, status_code=201)
def add_comment(
    body: ShareCommentIn, request: Request, acc: ShareAccess = Depends(share_access)
) -> ShareCommentOut:
    """A visitor comment (marked external). Needs a name; limited per visitor and link."""
    if not acc.share.allow_comments:
        raise HTTPException(403, "Comments are turned off for this link")
    if acc.project.archived_at is not None:
        raise HTTPException(409, "This project is archived. Comments are closed.")
    name = " ".join(body.guest_name.split())
    text = body.body.strip()
    if not name or not text:
        raise HTTPException(422, "Please write your name and a comment")
    address = request.client.host if request.client else ""
    if not comment_limiter.allow(f"{acc.share.id}:{address}"):
        raise HTTPException(429, "You are commenting too fast. Please wait a minute.")
    t, row = _visible_row(acc, body.target_type, body.target_id)
    from cairn.api.comments import add_guest_comment

    # module N's service: checks the target and the reply, records "comment.added" (external),
    # indexes it and notifies @mentions; marks the comment with the visitor's name and the share
    c = add_guest_comment(
        acc.db,
        acc.project,
        share_id=acc.share.id,
        guest_name=name,
        target_type=t,
        target_id=row.id,
        body=text,
        parent_id=body.parent_id,
        anchor=body.anchor if not body.parent_id else None,
    )
    acc.db.commit()
    return _comment_out(acc, c, acc.token)


@router.get("/attachments/{att_id}")
def get_attachment(att_id: str, acc: ShareAccess = Depends(share_access)) -> FileResponse:
    """A figure of a shared item (images and PDFs, like the project attachment download)."""
    from cairn import attachments as att_service

    a = acc.db.scalar(
        select(Attachment).where(Attachment.id == att_id, Attachment.project_id == acc.project.id)
    )
    if a is None or not (acc.allows("attachment", a.id) or a.id in _deck_attachment_ids(acc)):
        raise HTTPException(404, "This file is not part of the link")
    try:
        path = att_service.file_path(a)
    except att_service.AttachmentError as e:
        raise HTTPException(404, "The file is missing") from e
    if not path.is_file():
        raise HTTPException(404, "The file is missing")
    return FileResponse(path, media_type=a.content_type, headers=att_service.download_headers(a))


# --------------------------------------------------------------------------- story (module M)
# A share of the Story section shows the story path with zoom, like the Story page: the path of
# stages (counts and abstracts only), the chapters of a stage, and the items of a chapter. Items
# that are not shared show as a count ("3 private items"), never by title (P9).


class ShareStoryGroupOut(BaseModel):
    group: Any
    items: list[Any]
    hidden: int = 0


def _story_access(acc: ShareAccess) -> None:
    if not acc.vis.section("story"):
        raise HTTPException(404, "The story is not part of this link")


def _share_item(acc: ShareAccess, item: Any) -> Any | None:
    if not acc.allows(item.type, item.id):
        return None
    return item.model_copy(update={"url": item_path(acc.token, item.type, item.id)})


def _share_group(acc: ShareAccess, g: Any) -> Any:
    keys = [x for x in (_share_item(acc, i) for i in g.key_items) if x is not None]
    return g.model_copy(
        update={
            "key_items": keys,
            "summary": rewrite_markdown(g.summary or "", acc, acc.token),
            "abstract": _plain_abstract(acc, g.abstract or ""),
        }
    )


def _plain_abstract(acc: ShareAccess, text: str) -> str:
    """An abstract is one plain line: wikilinks become their label, or "private item"."""

    def wiki(m: re.Match[str]) -> str:
        label = (m.group(2) or "").strip()
        target = m.group(1).strip()
        etype, key = None, target
        if ":" in target:
            t, k = target.split(":", 1)
            if normalize_type(t):
                etype, key = normalize_type(t), k.strip()
        hit = resolve_wikilink(acc.db, acc.project.id, WikiRef(raw=m.group(0), type=etype, key=key))
        if hit is None:
            return label or key
        t, row = hit
        if not acc.allows(t, _ref_key(t, row)) and not acc.allows(t, row.id):
            return "private item"
        return label or entities.entity_title(t, row)

    return WIKILINK.sub(wiki, text)


@router.get("/story")
def share_story(acc: ShareAccess = Depends(share_access)) -> Any:
    """Level 1 of a shared story: the path of stages (counts and abstracts, no item titles)."""
    from cairn.api.story import build_story

    _story_access(acc)
    out = build_story(acc.db, acc.project)
    stages = [
        s.model_copy(update={"abstract": _plain_abstract(acc, s.abstract)}) for s in out.stages
    ]
    return out.model_copy(update={"stages": stages})


@router.get("/story/stages/{stage}")
def share_story_stage(stage: str, acc: ShareAccess = Depends(share_access)) -> Any:
    """Level 2: the chapters (and automatic groups) of one stage."""
    from cairn.api.story import stage_view

    _story_access(acc)
    out = stage_view(acc.db, acc.project, stage)
    return out.model_copy(
        update={
            "stage": out.stage.model_copy(
                update={"abstract": _plain_abstract(acc, out.stage.abstract)}
            ),
            "chapters": [_share_group(acc, g) for g in out.chapters],
            "unsorted": [_share_group(acc, g) for g in out.unsorted],
        }
    )


@router.get("/story/groups/{key}", response_model=ShareStoryGroupOut)
def share_story_group(key: str, acc: ShareAccess = Depends(share_access)) -> ShareStoryGroupOut:
    """Level 3: the items of a chapter or group in time order; private ones only as a count."""
    from cairn.api.story import group_view

    _story_access(acc)
    out = group_view(acc.db, acc.project, key)
    items = [x for x in (_share_item(acc, i) for i in out.items) if x is not None]
    return ShareStoryGroupOut(
        group=_share_group(acc, out.group), items=items, hidden=len(out.items) - len(items)
    )
