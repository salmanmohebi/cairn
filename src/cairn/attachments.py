"""Attachments: small figures, PDFs and run files attached to any entity (SPEC intro, section 3).

Bytes are stored on disk under CAIRN_ATTACHMENTS_DIR as <project_id>/<sha[:2]>/<id><ext>; the row
keeps a relative `storage_path`. Allowed types: png, jpg, gif, webp, svg, pdf, and (night build,
item 8: the files runs make) the download-only types in DOWNLOAD_ONLY: csv, tsv, json, txt, log,
md, yaml, yml, ipynb, parquet, html, jsonl.gz. The type is checked by file extension AND by the
content: images and PDF by their first bytes, text types must be UTF-8 without NUL bytes,
parquet must start with `PAR1`, gzip with its magic bytes. Size limit: CAIRN_MAX_ATTACHMENT_MB
(default 10). Every row keeps the sha256 of its bytes.

Storage quotas (PLAN A6): CAIRN_MAX_PROJECT_STORAGE_MB (attachments + the project folder) and
CAIRN_MAX_USER_STORAGE_MB (attachments a person uploaded in all projects); 0 = no limit. An
upload over a quota is refused with 413. Other upload paths (the vault) call `check_quota`.

Downloads: images (not SVG) and PDF are served inline; SVG and every download-only type are
always served as a download (`Content-Disposition: attachment`) so scripts inside them never run
on our origin. Every response has `X-Content-Type-Options: nosniff` and a strict CSP sandbox.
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
# Night build (item 8): files that runs make. Never shown inline, always downloaded.
DOWNLOAD_ONLY: dict[str, str] = {
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".json": "application/json",
    ".txt": "text/plain",
    ".log": "text/plain",
    ".md": "text/markdown",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
    ".ipynb": "application/x-ipynb+json",
    ".parquet": "application/vnd.apache.parquet",
    ".html": "text/html",
    ".jsonl.gz": "application/gzip",
}
TEXT_TYPES = {
    "text/csv",
    "text/tab-separated-values",
    "application/json",
    "text/plain",
    "text/markdown",
    "application/yaml",
    "application/x-ipynb+json",
    "text/html",
}
TYPE_WORDS = "png, jpg, gif, webp, svg, pdf, csv, tsv, json, txt, log, md, yaml, ipynb, parquet, html or jsonl.gz"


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
        case "application/vnd.apache.parquet":
            return data[:4] == b"PAR1"
        case "application/gzip":
            return data[:2] == b"\x1f\x8b"
    if content_type in TEXT_TYPES:
        return is_utf8_text(data)
    return False


def is_utf8_text(data: bytes) -> bool:
    """Valid UTF-8 with no NUL bytes (a text file, not a binary renamed .txt)."""
    if b"\x00" in data:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def file_ext(filename: str) -> str:
    """The extension that decides the type: ".jsonl.gz" for a gzipped JSON lines file."""
    name = (filename or "").lower()
    if name.endswith(".jsonl.gz"):
        return ".jsonl.gz"
    return Path(name).suffix


def is_download_only(content_type: str) -> bool:
    return content_type in DOWNLOAD_ONLY.values()


def detect_type(filename: str, data: bytes) -> str:
    ext = file_ext(filename)
    content_type = ALLOWED.get(ext) or DOWNLOAD_ONLY.get(ext)
    if content_type is None:
        raise AttachmentError(f"This file type is not allowed. Use {TYPE_WORDS}.", 415)
    if not _sniff_ok(content_type, data):
        if content_type in TEXT_TYPES:
            raise AttachmentError(
                "The file content does not match its extension: a text file must be UTF-8.", 415
            )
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


def refuse_secret(filename: str, content_type: str, data: bytes) -> None:
    """Raise AttachmentError (422) when a text file (or the text in a .jsonl.gz) looks like it
    holds a secret: the same rule `cairn run --save` applies, so REST, upload URLs and MCP
    uploads cannot store what the CLI refuses. Images and PDF are not scanned."""
    from cairn.vault.secretscan import SCAN_LIMIT, has_secret

    if content_type in TEXT_TYPES or content_type == "image/svg+xml":
        text = data
    elif content_type == "application/gzip":
        import gzip
        import io
        import zlib

        try:
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as fh:
                text = fh.read(SCAN_LIMIT)
        except (OSError, EOFError, zlib.error):
            text = b""
    else:
        return
    if has_secret(text):
        raise AttachmentError(
            f'Not saved: "{filename}" looks like it holds a secret (a token or a private key). '
            "Remove the secret and upload the file again.",
            422,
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
    *,
    att_id: str | None = None,
    produced_by_run_id: str | None = None,
) -> Attachment:
    """Validate, store the bytes and add the row (flushes, does not commit or record events).
    `att_id`: a pre-made id (a signed upload URL holds it, so the URL works once);
    `produced_by_run_id`: the run that made the file."""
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
    refuse_secret(filename, content_type, data)
    check_quota(db, project_id, actor.user_id, len(data))
    sha = hashlib.sha256(data).hexdigest()
    att_id = att_id or new_id()
    rel = Path(project_id) / sha[:2] / f"{att_id}{file_ext(filename)}"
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
        produced_by_run_id=produced_by_run_id,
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


# --------------------------------------------------------------------------- upload URLs (item 8)
#
# An agent asks for a one-time upload URL (MCP get_upload_url) and sends the file with
# `curl -T fig.png <url>` instead of base64 over MCP. The URL holds a signed token: project,
# target, file name, who (the token's person and agent, checked when the URL is made), the
# attachment id to create (so the URL works once: a second PUT finds the id taken), a size cap
# and an end time (15 minutes). Signed with HMAC-SHA256 under a key derived from
# CAIRN_SECRET_KEY.

UPLOAD_URL_SECONDS = 15 * 60


class UploadTokenError(AttachmentError):
    pass


def _upload_key() -> bytes:
    import hmac

    secret = (get_settings().secret_key or "").encode("utf-8")
    return hmac.new(secret, b"cairn-upload-url-v1", hashlib.sha256).digest()


def _b64(data: bytes) -> str:
    import base64

    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    import base64

    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign_upload(
    *,
    project_id: str,
    target_type: str,
    target_id: str,
    filename: str,
    user_id: str | None,
    agent_id: str | None,
    produced_by_run_id: str | None = None,
    caption: str = "",
    seconds: int = UPLOAD_URL_SECONDS,
    now: float | None = None,
    token_id: str | None = None,
) -> tuple[str, str, int]:
    """(token, attachment id, expires at as a unix time) for one upload. `token_id`: the API
    token that asked for it (the PUT refuses once that token is revoked or expired)."""
    import hmac
    import json
    import time

    att_id = new_id()
    exp = int((now if now is not None else time.time()) + seconds)
    payload = {
        "p": project_id,
        "t": target_type,
        "i": target_id,
        "n": safe_filename(filename),
        "a": att_id,
        "u": user_id,
        "g": agent_id,
        "r": produced_by_run_id,
        "c": (caption or "")[:500],
        "m": max_bytes(),
        "e": exp,
    }
    if token_id:
        payload["k"] = token_id
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = _b64(hmac.new(_upload_key(), body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{sig}", att_id, exp


def verify_upload(token: str, now: float | None = None) -> dict:
    """The payload of a valid, unexpired upload token. Raises UploadTokenError (403/410)."""
    import hmac
    import json
    import time

    body, dot, sig = (token or "").partition(".")
    if not dot or not body or not sig or len(token) > 4000:
        raise UploadTokenError("This upload link is not valid.", 403)
    want = _b64(hmac.new(_upload_key(), body.encode("ascii"), hashlib.sha256).digest())
    if not hmac.compare_digest(want, sig):
        raise UploadTokenError("This upload link is not valid.", 403)
    try:
        payload = json.loads(_unb64(body))
    except (ValueError, UnicodeDecodeError):
        raise UploadTokenError("This upload link is not valid.", 403) from None
    if not isinstance(payload, dict) or int(payload.get("e") or 0) < (
        now if now is not None else time.time()
    ):
        raise UploadTokenError("This upload link has expired. Ask for a new one.", 410)
    return payload
