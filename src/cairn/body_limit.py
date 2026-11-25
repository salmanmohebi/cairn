"""Request body size limits (an ASGI middleware, installed by app.create_app).

Every HTTP request body is limited, also when the client sends no Content-Length (chunked
transfer): the bytes are counted while they stream in, and reading stops as soon as the limit is
passed. The request then gets 413 and nothing more is read into memory.

Limits:
- import (POST /api/projects/{slug}/import/...): the importer text limit + 64 KB for the form
- check reports and bulk pointers: the same (a big report is sent in parts of 1000 results)
- attachment upload (POST /api/projects/{slug}/attachments, POST .../runs/{id}/attachments,
  PUT /api/uploads/{token}): CAIRN_MAX_ATTACHMENT_MB + 64 KB
- everything else (also /mcp): CAIRN_MAX_BODY_MB (default 2 MB)
"""

from __future__ import annotations

import json
import re
from typing import Any

from fastapi import HTTPException

from cairn.config import Settings
from cairn.importers.common import MAX_TEXT_BYTES

MB = 1024 * 1024
FORM_OVERHEAD = 64 * 1024  # multipart headers, the options field, JSON quoting

_IMPORT = re.compile(r"^/api/projects/[^/]+/import(/|$)")
_BIG_DATA = re.compile(r"^/api/projects/[^/]+/pointers/(check|bulk)/?$")
_ATTACHMENTS = re.compile(r"^/api/projects/[^/]+/(runs/[^/]+/)?attachments/?$")
_UPLOAD = re.compile(r"^/api/uploads/[^/]+$")  # signed upload URL (MCP get_upload_url)


class BodyTooLarge(HTTPException):
    """Raised from `receive` when a body passes its limit. It is an HTTPException, so the app's
    normal error handling turns it into a 413 JSON answer {"detail": ...}."""

    def __init__(self, limit: int):
        super().__init__(413, too_large_message(limit))
        self.limit = limit


def too_large_message(limit: int) -> str:
    size = f"{limit / MB:.1f}".rstrip("0").rstrip(".")
    return f"The request body is too large (at most {size} MB)"


def body_limit(method: str, path: str, settings: Settings) -> int:
    """The largest body (in bytes) the server reads for this request."""
    if _IMPORT.match(path) or _BIG_DATA.match(path):
        return MAX_TEXT_BYTES + FORM_OVERHEAD
    if (method == "POST" and _ATTACHMENTS.match(path)) or (method == "PUT" and _UPLOAD.match(path)):
        return int(settings.max_attachment_mb * MB) + FORM_OVERHEAD
    return int(settings.max_body_mb * MB)


class BodyLimitMiddleware:
    """Pure ASGI middleware: refuse a body above the limit, counting the bytes as they come."""

    def __init__(self, app: Any, settings: Settings):
        self.app = app
        self.settings = settings

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = body_limit(scope.get("method", "GET"), scope.get("path", ""), self.settings)
        declared = _content_length(scope)
        if declared is not None and declared > limit:
            await _send_413(send, limit)  # do not read any of it
            return

        received = 0
        exceeded = False
        started = False  # the client got a response start (from the app or from us)
        replaced = False  # we answered 413 in place of the app's answer

        async def limited_receive() -> dict[str, Any]:
            nonlocal received, exceeded
            if exceeded:
                raise BodyTooLarge(limit)
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b"") or b"")
                if received > limit:
                    exceeded = True
                    raise BodyTooLarge(limit)
            return message

        async def guarded_send(message: dict[str, Any]) -> None:
            nonlocal started, replaced
            if replaced:
                return  # the client already has our 413
            if exceeded and not started and message["type"] == "http.response.start":
                # Some layers wrap the error (task groups, "error parsing the body" -> 400):
                # whatever the app answers after the limit was passed, the client gets 413.
                replaced = started = True
                await _send_413(send, limit)
                return
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except Exception:
            if not exceeded:
                raise
            # The limit was passed and the error went up unhandled (often inside an exception
            # group). Answer 413 if nothing was sent yet; never let it reach the server log.
            if not started:
                started = True
                await _send_413(send, limit)


def _content_length(scope: dict[str, Any]) -> int | None:
    for name, value in scope.get("headers", []):
        if name == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None


async def _send_413(send: Any, limit: int) -> None:
    body = json.dumps({"detail": too_large_message(limit)}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"connection", b"close"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
