"""A small JSON client for the Cairn REST API, with the outbox on the way (like the CLI's Api).

Writes of runs, steps, metrics and run files go to the local outbox when Cairn cannot be reached
(no answer, or 429 / 502 / 503 / 504), or always in offline mode. They then answer
`{"id": "local:<id>", "offline": true}`. Reads and heartbeats are never queued.
"""

from __future__ import annotations

import os
import uuid
from typing import Any

import httpx

from . import __version__
from ._config import CairnError
from ._ids import new_id
from ._outbox import Outbox, Record, json_safe, new_local_id, token_who, uses_local_id

RETRY_LATER = (429, 502, 503, 504)
CONNECT_TIMEOUT = 10.0

# One work session per Python process, like one `cairn` CLI process: the "cli-" prefix makes
# Cairn treat it as the CLI (its runs join the person's or agent's open CLI session).
SESSION_ID = os.environ.get("CAIRN_SESSION") or f"cli-{uuid.uuid4().hex[:16]}"


def offline_forced() -> bool:
    return os.environ.get("CAIRN_OFFLINE", "").strip().lower() in ("1", "true", "yes", "on")


def new_client_key(prefix: str = "nb") -> str:
    return f"{prefix}:{new_id()}"


class Api:
    def __init__(
        self,
        url: str,
        token: str,
        project: str,
        *,
        offline: bool | None = None,
        timeout: float = 60.0,
    ):
        self.url = url.rstrip("/")
        self.project = project
        self.who = token_who(token)
        self.client = httpx.Client(
            base_url=self.url,
            headers={
                "Authorization": f"Bearer {token}",
                "User-Agent": f"cairn-client/{__version__}",
                "Accept": "application/json",
                "X-Cairn-Session": SESSION_ID,
            },
            timeout=httpx.Timeout(timeout, connect=min(timeout, CONNECT_TIMEOUT)),
        )
        self.offline = offline_forced() if offline is None else bool(offline)
        self.queued = 0
        self.box = Outbox(project)

    def close(self) -> None:
        self.client.close()

    def proj(self, tail: str = "") -> str:
        return f"/api/projects/{self.project}{tail}"

    # ------------------------------------------------------------------ raw

    def _send(self, method: str, path: str, **kw: Any) -> httpx.Response:
        if self.offline:
            raise CairnError(f"Offline mode: {self.url} was not called")
        try:
            r = self.client.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise CairnError(f"Cannot reach {self.url}: {e}") from None
        except (ValueError, TypeError) as e:
            raise CairnError(f"Cannot send {method} {path}: {e}", 400) from None
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail")
            except (ValueError, AttributeError):
                detail = None
            if isinstance(detail, list):
                detail = "; ".join(
                    f"{'.'.join(str(x) for x in d.get('loc', [])[1:])}: {d.get('msg')}"
                    for d in detail
                    if isinstance(d, dict)
                )
            raise CairnError(f"{r.status_code}: {detail or r.reason_phrase}", r.status_code)
        return r

    @staticmethod
    def _answer(r: httpx.Response) -> Any:
        if r.status_code == 204 or not r.content:
            return None
        try:
            return r.json()
        except ValueError:
            return None

    def get(self, path: str, **kw: Any) -> Any:
        return self._answer(self._send("GET", path, **kw))

    # ------------------------------------------------------------------ writes

    def _queue(
        self, method: str, path: str, body: Any, upload: dict[str, Any] | None
    ) -> dict[str, Any]:
        local_id = new_local_id() if method == "POST" else None
        self.box.add(
            method,
            path,
            body,
            body.get("client_key") if isinstance(body, dict) else None,
            server=self.url,
            session=SESSION_ID,
            who=self.who,
            local_id=local_id,
            upload=upload,
        )
        self.queued += 1
        out: dict[str, Any] = {"offline": True, "queued": True}
        if local_id:
            out["id"] = local_id
        return out

    def write(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        upload: dict[str, Any] | None = None,
    ) -> Any:
        """POST / PATCH that waits in the outbox when Cairn cannot be reached. `upload` =
        {name, data, content_type, form} for a multipart file (field "file")."""
        method = method.upper()
        if body is not None:
            body = json_safe(body)
        if method == "POST" and isinstance(body, dict) and not body.get("client_key"):
            # a retry or a replay never makes a second row
            body = {**body, "client_key": new_client_key()}
        if self.offline or uses_local_id(path, body):
            return self._queue(method, path, body, upload)  # never before its create
        kw: dict[str, Any] = {}
        if upload is not None:
            kw["files"] = {"file": (upload["name"], upload["data"], upload.get("content_type"))}
            kw["data"] = upload.get("form") or {}
        elif body is not None:
            kw["json"] = body
        try:
            r = self._send(method, path, **kw)
        except CairnError as e:
            if e.status is None or e.status in RETRY_LATER:
                return self._queue(method, path, body, upload)
            raise
        return self._answer(r)

    def heartbeat(self, path: str) -> None:
        """A sign of life of a running run (never queued; a failure is ignored)."""
        if self.offline:
            return
        try:
            self._send("PATCH", path, json={"heartbeat": True})
        except CairnError:
            pass

    # ------------------------------------------------------------------ outbox

    def send_record(self, rec: Record, body: Any, upload: dict[str, Any] | None) -> Any:
        """Send one outbox record (as the CLI's Api.send_record: no outbox on the way)."""
        kw: dict[str, Any] = {}
        if rec.data.get("session"):
            kw["headers"] = {"X-Cairn-Session": rec.data["session"]}
        if rec.data.get("params"):
            kw["params"] = rec.data["params"]
        if upload is not None:
            kw["files"] = {
                upload.get("field", "file"): (
                    upload["name"],
                    upload["data"],
                    upload.get("content_type"),
                )
            }
            kw["data"] = upload.get("form") or {}
        elif body is not None:
            kw["json"] = body
        return self._answer(self._send(rec.method, rec.path, **kw))

    def sync(self, budget_s: float | None = None, wait: bool = True) -> Any:
        """Send what this token wrote for this server and project from the outbox."""
        from ._outbox import SyncResult

        if self.offline:
            raise CairnError("Offline mode (CAIRN_OFFLINE): unset it to send the outbox.")
        with self.box.lock(wait=wait) as got:
            if not got:
                return SyncResult(left=self.box.count())
            return self.box.replay(
                self.send_record, server=self.url, who=self.who, budget_s=budget_s
            )
