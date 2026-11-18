"""Vault serializers of module L: share-link settings (shares/<id>.md; never the secret).

Register with cairn.vault.registry.register_serializer(...) at import time. This module is
imported by registry.load_serializers(); do not import it elsewhere.

A share file looks like this (people may edit title, comments, expires, revoked):

    ---
    title: Results for the review panel
    shared: section results
    allow_comments: true
    password: false
    expires: 2026-12-31T10:00:00Z
    revoked: null
    created: 2026-11-18
    created_by: lena
    target:
      kind: section
      section: results
    id: 01JC...
    cairn_type: share
    ---
    A share link (made in Cairn). The link itself and its password are not stored in this file.

What is NOT in the file: the token (only its hash, in the database), the password hash, the
view count. When a share is rebuilt from a file into an empty database, its old link cannot be
known, so the share gets a new unknown token: make a new link in Cairn to share again.
"""

from __future__ import annotations

import secrets
from datetime import UTC, date, datetime, time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn.auth import sha256_hex
from cairn.models.core import Membership, User
from cairn.models.sharing import Share
from cairn.vault.registry import register_serializer

BODY = (
    "A share link (made in Cairn). The link itself and its password are not stored in this file.\n"
)


def _day(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).date().isoformat()


def _ts(value: datetime | None) -> str | None:
    """A time where it matters (expiry): '2026-12-31T10:00:00Z' (seconds, UTC)."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_day(value: Any) -> datetime | None:
    """'2026-12-31' (or a date / datetime) -> the end of that day in UTC; None stays None."""
    if value in (None, "", False):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, date):
        return datetime.combine(value, time(23, 59, 59), tzinfo=UTC)
    text = str(value).strip()
    try:
        if len(text) == 10:
            return datetime.combine(date.fromisoformat(text), time(23, 59, 59), tzinfo=UTC)
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except ValueError as e:
        raise ValueError(f"bad date {text!r}: use YYYY-MM-DD") from e


def _describe(target: dict[str, Any]) -> str:
    kind = target.get("kind", "")
    if kind == "section":
        return f"section {target.get('section', '')}"
    refs = target.get("refs") or []
    if kind == "entity" and refs:
        return f"item {refs[0]}"
    return f"{len(refs)} items"


def _handle(db: Session, project_id: str, user_id: str | None) -> str | None:
    if not user_id:
        return None
    m = db.scalar(
        select(Membership).where(Membership.project_id == project_id, Membership.user_id == user_id)
    )
    if m is not None and m.handle:
        return m.handle
    user = db.get(User, user_id)
    return user.name if user is not None else None


def share_path(share: Share) -> str:
    return f"shares/{share.id}.md"


def share_to_file(db: Session, share: Share) -> tuple[dict[str, Any], str]:
    target = dict(share.target or {})
    fm: dict[str, Any] = {
        "title": share.title or "",
        "shared": _describe(target),
        "allow_comments": bool(share.allow_comments),
        "password": share.password_hash is not None,
        "expires": _ts(share.expires_at),
        "revoked": _ts(share.revoked_at),
        "created": _ts(share.created_at),
        "created_by": _handle(db, share.project_id, share.created_by_user_id),
        "target": target,
        "id": share.id,
        "cairn_type": "share",
    }
    return fm, BODY


def share_from_file(db: Session, project: Any, fm: dict[str, Any], body: str) -> dict[str, Any]:
    """Column values from a share file. Secrets never come from the file."""
    target = fm.get("target") or {}
    if not isinstance(target, dict) or target.get("kind") not in (
        "entity",
        "section",
        "collection",
    ):
        raise ValueError("target must have kind: entity, section or collection")
    values: dict[str, Any] = {
        "title": str(fm.get("title") or ""),
        "target": {k: target[k] for k in ("kind", "section", "refs") if k in target},
        "allow_comments": bool(fm.get("allow_comments")),
        "expires_at": _parse_day(fm.get("expires")),
        "revoked_at": _parse_day(fm.get("revoked")),
    }
    if fm.get("id"):
        values["id"] = str(fm["id"])
    existing = db.get(Share, values["id"]) if values.get("id") else None
    if existing is None:
        # a share rebuilt from its file: nobody knows its old link (or password)
        values["token_hash"] = sha256_hex(secrets.token_urlsafe(24))
        if fm.get("password"):
            values["password_hash"] = None
            values["revoked_at"] = values["revoked_at"] or datetime.now(UTC)
    elif not fm.get("password"):
        values["password_hash"] = None  # "password: false" written by a person removes it
    return values


register_serializer(
    "share",
    "shares",
    share_path,
    share_to_file,
    share_from_file,
    model=Share,
    options={
        "instance_secrets": ["token_hash", "password_hash"],
        "keys": {
            "title",
            "shared",
            "allow_comments",
            "password",
            "expires",
            "revoked",
            "created",
            "created_by",
            "target",
            "id",
            "cairn_type",
        },
    },
)
