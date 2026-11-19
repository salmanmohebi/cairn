"""Attachments: small figures and PDFs attached to any entity (SPEC intro, section 3).

Bytes are stored on disk under CAIRN_ATTACHMENTS_DIR as <project_id>/<sha[:2]>/<id><ext>; the row
keeps a relative `storage_path`. Allowed types: png, jpg, gif, webp, svg, pdf. The type is checked by
file extension AND by the first bytes of the file. Size limit: CAIRN_MAX_ATTACHMENT_MB (default 10).

Storage quotas (PLAN A6): CAIRN_MAX_PROJECT_STORAGE_MB (attachments + the project folder) and
CAIRN_MAX_USER_STORAGE_MB (attachments a person uploaded in all projects); 0 = no limit. An
upload over a quota is refused with 413. Other upload paths (the vault) call `check_quota`.

Downloads: images (not SVG) and PDF are served inline; SVG is always served as a download
(`Content-Disposition: attachment`) so scripts inside it never run on our origin. Every response
has `X-Content-Type-Options: nosniff` and a strict CSP sandbox.
"""

from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import quote

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cairn.auth import Actor
from cairn.config import get_settings
from cairn.ids import new_id
from cairn.models.core import Attachment, Project

# extension -> content type
ALLOWED: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
}
INLINE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf"}


class AttachmentError(ValueError):
    """Bad upload. `status` is the HTTP status the API should return."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def max_bytes() -> int:
    return int(get_settings().max_attachment_mb * 1024 * 1024)


def storage_root() -> Path:
    return Path(get_settings().attachments_dir).resolve()


def safe_filename(name: str) -> str:
    """Strip folders and odd characters; keep something readable."""
    name = unicodedata.normalize("NFKC", os.path.basename((name or "").replace("\\", "/")))
    name = re.sub(r"[^\w.\- ()+]", "_", name).strip(" .")
    return (name or "file")[:200]


def _sniff_ok(content_type: str, data: bytes) -> bool:
    head = data[:512]
    match content_type:
        case "image/png":
            return head.startswith(b"\x89PNG\r\n\x1a\n")
        case "image/jpeg":
            return head.startswith(b"\xff\xd8\xff")
        case "image/gif":
            return head.startswith((b"GIF87a", b"GIF89a"))
        case "image/webp":
            return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
        case "application/pdf":
            return head.lstrip().startswith(b"%PDF-")
        case "image/svg+xml":
            text = data[:4096].decode("utf-8", errors="ignore").lstrip("﻿ \t\r\n").lower()
            return text.startswith("<") and "<svg" in text
    return False


def detect_type(filename: str, data: bytes) -> str:
    ext = Path(filename).suffix.lower()
    content_type = ALLOWED.get(ext)
    if content_type is None:
        raise AttachmentError(
            "This file type is not allowed. Use png, jpg, gif, webp, svg or pdf.", 415
        )
    if not _sniff_ok(content_type, data):
        raise AttachmentError("The file content does not match its extension.", 415)
    return content_type


# --------------------------------------------------------------------------- quotas

MB = 1024 * 1024


def folder_bytes(path: Path) -> int:
    """Size of the files in a folder (no symlinks; .git and .cairn/cache are not counted)."""
    total = 0
    if not path.is_dir():
        return 0
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        dirnames[:] = [
            d for d in dirnames if d != ".git" and not (d == "cache" and dirpath.endswith(".cairn"))
        ]
        for name in filenames:
            try:
                st = os.lstat(os.path.join(dirpath, name))
            except OSError:
                continue
            if not os.path.islink(os.path.join(dirpath, name)):
                total += st.st_size
    return total


def project_usage(db: Session, project: Project) -> tuple[int, int]:
    """(attachment bytes, project folder bytes) of a project."""
    att = db.scalar(
        select(func.coalesce(func.sum(Attachment.size_bytes), 0)).where(
            Attachment.project_id == project.id
        )
    )
    vault = Path(get_settings().vault_dir) / project.slug
    return int(att or 0), folder_bytes(vault)


def user_usage(db: Session, user_id: str | None) -> int:
    """Bytes of the attachments a person uploaded (also through their agents), all projects."""
    if not user_id:
        return 0
    used = db.scalar(
        select(func.coalesce(func.sum(Attachment.size_bytes), 0)).where(
            Attachment.created_by_user_id == user_id
        )
    )
    return int(used or 0)


def check_quota(db: Session, project_id: str, user_id: str | None, new_bytes: int) -> None:
    """Raise AttachmentError (413) when `new_bytes` more would pass a storage quota."""
    settings = get_settings()
    project = db.get(Project, project_id)
    if project is not None and settings.max_project_storage_mb > 0:
        att, files = project_usage(db, project)
        limit = settings.max_project_storage_mb * MB
        if att + files + new_bytes > limit:
            raise AttachmentError(
                f"This project is full: it uses {(att + files) / MB:.0f} MB of "
                f"{settings.max_project_storage_mb:g} MB. Delete old files or ask the server "
                "admin for more space.",
                413,
            )
    if user_id and settings.max_user_storage_mb > 0:
        used = user_usage(db, user_id)
        limit = settings.max_user_storage_mb * MB
        if used + new_bytes > limit:
            raise AttachmentError(
                f"You have used your space: {used / MB:.0f} MB of "
                f"{settings.max_user_storage_mb:g} MB. Delete old attachments or ask the server "
                "admin for more space.",
                413,
            )


def save_attachment(
    db: Session,
    project_id: str,
    actor: Actor,
    target_type: str,
    target_id: str,
    filename: str,
    data: bytes,
    caption: str = "",
) -> Attachment:
    """Validate, store the bytes and add the row (flushes, does not commit or record events)."""
    settings = get_settings()
    if not settings.attachments_enabled:
        raise AttachmentError("Attachments are turned off on this server.", 403)
    if len(data) == 0:
        raise AttachmentError("The file is empty.")
    if len(data) > max_bytes():
        raise AttachmentError(
            f"The file is too large (max {settings.max_attachment_mb:g} MB).", 413
        )
    filename = safe_filename(filename)
    content_type = detect_type(filename, data)
    check_quota(db, project_id, actor.user_id, len(data))
    sha = hashlib.sha256(data).hexdigest()
    att_id = new_id()
    rel = Path(project_id) / sha[:2] / f"{att_id}{Path(filename).suffix.lower()}"
    path = storage_root() / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    row = Attachment(
        id=att_id,
        project_id=project_id,
        target_type=target_type,
        target_id=target_id,
        filename=filename,
        content_type=content_type,
        size_bytes=len(data),
        sha256=sha,
        storage_path=rel.as_posix(),
        caption=caption or "",
        **actor.creator_fields(),
    )
    db.add(row)
    db.flush()
    return row


def file_path(att: Attachment) -> Path:
    """Absolute path of the stored file. Refuses paths that escape the storage root."""
    root = storage_root()
    path = (root / att.storage_path).resolve()
    if root not in path.parents:
        raise AttachmentError("Bad storage path", 500)
    return path


def delete_file(att: Attachment) -> None:
    try:
        file_path(att).unlink(missing_ok=True)
    except (AttachmentError, OSError):
        pass


def download_headers(att: Attachment, *, download: bool = False) -> dict[str, str]:
    """Safe headers for serving an attachment."""
    inline = att.content_type in INLINE_TYPES and not download
    ascii_name = att.filename.encode("ascii", "ignore").decode() or "file"
    ascii_name = ascii_name.replace('"', "").replace("\\", "")
    disposition = (
        f'{"inline" if inline else "attachment"}; filename="{ascii_name}"; '
        f"filename*=UTF-8''{quote(att.filename)}"
    )
    return {
        "Content-Disposition": disposition,
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox",
        "Cache-Control": "private, max-age=3600",
    }
