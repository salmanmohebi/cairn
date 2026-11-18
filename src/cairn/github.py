"""Module K: the one GitHub HTTP client, repo sync, imports and the background scheduler.

SPEC-V2 K. Parts:

- `GitHubClient`: every GitHub call goes through it (httpx; base URL CAIRN_GITHUB_API_URL,
  default https://api.github.com; timeouts; ETag / If-None-Match). Errors become `GitHubError`
  with a `kind` (auth, rate_limit, not_found, forbidden, invalid, network, error) and a simple
  message that pages can show as is. Tests set `cairn.github.TRANSPORT` to an
  `httpx.MockTransport`; there is no network in tests.
- Tokens: `token_for_user(db, user_id)` reads the encrypted per-user token (cairn.secrets).
  The plain token never leaves this process: it is only put in the Authorization header.
- Sync in two parts, so no database lock is held during network calls:
  `snapshot(db, repo)` (DB) -> `fetch_repo(snap)` (network only) -> `apply_sync(db, repo, data)`
  (DB). `sync_repo_in_request(db, repo)` runs all three inside a write request with
  `db.released_write_lock`.
- `import_item(db, project, actor, item, as_)` makes a Cairn issue or task from a cached GitHub
  issue, with a `tracks` link (idempotent). Repos with `settings.auto_import_label` import open
  GitHub issues with that label on each sync.
- `scheduler(settings)`: async context manager for the app lifespan. It syncs every connected repo
  every CAIRN_GITHUB_SYNC_MINUTES when CAIRN_BACKGROUND_JOBS is true (both off in tests).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from cairn.auth import Actor
from cairn.config import Settings, get_settings
from cairn.db import released_write_lock, session_scope, utcnow, write_gate
from cairn.models import GhCommit, GhItem, Link, Project, Repo, Step, UserSecret
from cairn.secrets import SecretError, decrypt

log = logging.getLogger(__name__)

API_VERSION = "2022-11-28"
USER_AGENT = "cairn-research-log"
TIMEOUT = httpx.Timeout(20.0, connect=5.0)
MAX_ISSUE_PAGES = 5  # 5 x 100 most recently updated issues and PRs per sync
COMMIT_LIMIT = 100
RELEASE_LIMIT = 5
README_MAX_CHARS = 200_000
BODY_MAX_CHARS = 60_000

# Tests replace this with httpx.MockTransport(handler). None = real network.
TRANSPORT: httpx.BaseTransport | None = None

# Link keys are stored in links.dst_id (200 chars). Longer keys use the cached item's id.
LINK_KEY_MAX = 200

_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,99})"
_REPO_RE = re.compile(rf"^(?P<owner>{_NAME})/(?P<name>{_NAME})$")
# https://github.com/owner/name(.git)(/anything), http://host/owner/name, git@host:owner/name.git
_URL_PREFIX = re.compile(r"^(?:https?://[^/\s]+/|git@[^:\s]+:|ssh://git@[^/\s]+/)")
_KEY_RE = re.compile(rf"^(?P<owner>{_NAME})/(?P<name>{_NAME})#(?P<number>\d+)$")


# --------------------------------------------------------------------------- errors


class GitHubError(Exception):
    """A GitHub call failed. `message` is a simple sentence for people; `kind` is one of
    auth, rate_limit, not_found, forbidden, invalid, gone, network, error."""

    def __init__(self, message: str, *, kind: str = "error", status: int = 0) -> None:
        super().__init__(message)
        self.message = message
        self.kind = kind
        self.status = status


# HTTP status that each error kind maps to in Cairn's own API
ERROR_HTTP_STATUS = {
    "auth": 400,
    "rate_limit": 429,
    "not_found": 404,
    "forbidden": 403,
    "invalid": 422,
    "gone": 410,
    "network": 502,
    "error": 502,
}


def _reset_time(headers: httpx.Headers) -> str:
    raw = headers.get("x-ratelimit-reset")
    if raw and raw.isdigit():
        return datetime.fromtimestamp(int(raw), tz=UTC).strftime("%H:%M UTC")
    return ""


def _gh_message(resp: httpx.Response) -> str:
    try:
        data = resp.json()
    except ValueError:
        return ""
    if isinstance(data, dict):
        msg = str(data.get("message") or "")
        errors = data.get("errors")
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            extra = errors[0].get("message") or errors[0].get("code") or ""
            if extra:
                msg = f"{msg} ({extra})" if msg else str(extra)
        return msg[:300]
    return ""


def error_for(resp: httpx.Response) -> GitHubError:
    """Turn a failed GitHub response into a GitHubError with a clear message."""
    status = resp.status_code
    gh = _gh_message(resp)
    remaining = resp.headers.get("x-ratelimit-remaining")
    if status in (403, 429) and (remaining == "0" or "rate limit" in gh.lower()):
        when = _reset_time(resp.headers)
        msg = "GitHub rate limit reached."
        msg += f" It resets at {when}." if when else " Try again later."
        msg += " A GitHub token gives a higher limit."
        return GitHubError(msg, kind="rate_limit", status=status)
    if status == 401:
        return GitHubError(
            "GitHub did not accept the token. It may be wrong, expired or revoked.",
            kind="auth",
            status=status,
        )
    if status == 403:
        return GitHubError(
            "GitHub refused this request. The token may not have access"
            + (f": {gh}" if gh else "."),
            kind="forbidden",
            status=status,
        )
    if status == 404:
        return GitHubError(
            "GitHub cannot find it. Check the name, or use a token that can see private repos.",
            kind="not_found",
            status=status,
        )
    if status == 410:
        return GitHubError(
            "This is turned off on GitHub (for example, issues are disabled).",
            kind="gone",
            status=status,
        )
    if status == 422:
        return GitHubError(
            "GitHub did not accept the data" + (f": {gh}" if gh else "."),
            kind="invalid",
            status=status,
        )
    if status >= 500:
        return GitHubError(
            f"GitHub had a problem (HTTP {status}). Try again later.", kind="error", status=status
        )
    return GitHubError(
        f"GitHub answered HTTP {status}" + (f": {gh}" if gh else "."), kind="error", status=status
    )


# --------------------------------------------------------------------------- names and URLs


def parse_repo_spec(spec: str) -> tuple[str, str]:
    """ "owner/name", a GitHub URL (https or git@) -> (owner, name). Raises ValueError."""
    raw = (spec or "").strip()
    prefix = _URL_PREFIX.match(raw)
    if prefix is not None:
        rest = re.split(r"[?#]", raw[prefix.end() :], maxsplit=1)[0]
        raw = "/".join(rest.strip("/").split("/")[:2])
    raw = raw.removesuffix(".git")
    m = _REPO_RE.match(raw)
    if m is None or m.group("name") in (".", ".."):
        raise ValueError('Give the repo as "owner/name" or as its GitHub URL.')
    return m.group("owner"), m.group("name")


def parse_item_key(key: str) -> tuple[str, str, int]:
    """ "owner/name#12" -> ("owner", "name", 12). Raises ValueError."""
    m = _KEY_RE.match((key or "").strip())
    if m is None:
        raise ValueError('Give the GitHub issue as "owner/name#12".')
    return m.group("owner"), m.group("name"), int(m.group("number"))


def item_key(repo: Repo, number: int) -> str:
    return f"{repo.owner}/{repo.name}#{number}"


def link_id_for(repo: Repo, number: int, item: GhItem | None = None) -> str:
    """The dst_id of a `tracks` link to a GitHub issue: the key "owner/name#12" (SPEC-V2 K), or
    the cached item's id when the key is too long for the links table."""
    key = item_key(repo, number)
    if len(key) <= LINK_KEY_MAX:
        return key
    if item is None:
        raise ValueError("This repo name is too long to link to. Sync the repo first.")
    return item.id


def api_base_url(settings: Settings | None = None) -> str:
    return ((settings or get_settings()).github_api_url or "https://api.github.com").rstrip("/")


def html_base_url(settings: Settings | None = None) -> str:
    """https://github.com, or the web URL of a GitHub Enterprise server."""
    base = api_base_url(settings)
    if re.match(r"^https?://api\.github\.com$", base):
        return "https://github.com"
    return base.removesuffix("/api/v3").removesuffix("/api")


def repo_html_url(owner: str, name: str) -> str:
    return f"{html_base_url()}/{owner}/{name}"


def item_html_url(owner: str, name: str, number: int) -> str:
    """Works for issues and PRs (GitHub redirects /issues/N to /pull/N)."""
    return f"{repo_html_url(owner, name)}/issues/{number}"


def parse_time(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


# --------------------------------------------------------------------------- client


@dataclass
class GhResponse:
    status: int
    data: Any = None
    etag: str = ""
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def not_modified(self) -> bool:
        return self.status == 304


class GitHubClient:
    """Small sync client for the GitHub REST API. Use as a context manager.

    with GitHubClient(token) as gh:
        user = gh.get_user()
    """

    def __init__(
        self,
        token: str | None = None,
        *,
        base_url: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": USER_AGENT,
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._http = httpx.Client(
            base_url=base_url or api_base_url(),
            headers=headers,
            timeout=TIMEOUT,
            transport=transport or TRANSPORT,
            follow_redirects=True,
        )
        self.has_token = bool(token)

    def __enter__(self) -> GitHubClient:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    # -- low level

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        etag: str = "",
        accept: str | None = None,
        ok_404: bool = False,
    ) -> GhResponse:
        headers: dict[str, str] = {}
        if etag:
            headers["If-None-Match"] = etag
        if accept:
            headers["Accept"] = accept
        try:
            resp = self._http.request(method, path, params=params, json=json, headers=headers)
        except httpx.TimeoutException:
            raise GitHubError(
                "GitHub did not answer in time. Try again later.", kind="network"
            ) from None
        except httpx.HTTPError:
            raise GitHubError(
                "Cannot reach GitHub. Check the network and try again.", kind="network"
            ) from None
        out_headers = {k.lower(): v for k, v in resp.headers.items()}
        if resp.status_code == 304:
            return GhResponse(304, None, etag, out_headers)
        if resp.status_code == 404 and ok_404:
            return GhResponse(404, None, "", out_headers)
        if resp.status_code >= 400:
            raise error_for(resp)
        data: Any
        if accept and "raw" in accept:
            data = resp.text
        else:
            try:
                data = resp.json() if resp.content else None
            except ValueError:
                raise GitHubError("GitHub sent an answer Cairn cannot read.") from None
        return GhResponse(resp.status_code, data, resp.headers.get("etag", ""), out_headers)

    # -- endpoints

    def get_user(self) -> dict[str, Any]:
        """GET /user -> {"login", "name", "scopes": [...], "token_kind"} (the token's owner)."""
        r = self.request("GET", "/user")
        data = r.data if isinstance(r.data, dict) else {}
        scopes_raw = r.headers.get("x-oauth-scopes")
        scopes = [s.strip() for s in scopes_raw.split(",") if s.strip()] if scopes_raw else []
        return {
            "login": str(data.get("login") or ""),
            "name": str(data.get("name") or ""),
            "scopes": scopes,
        }

    def get_repo(self, owner: str, name: str, etag: str = "") -> GhResponse:
        return self.request("GET", f"/repos/{owner}/{name}", etag=etag)

    def list_issues(self, owner: str, name: str, etag: str = "") -> GhResponse:
        """Issues and PRs (state all), most recently updated first, up to MAX_ISSUE_PAGES pages.
        The ETag is the one of the first page: when it has not changed, nothing changed."""
        params = {"state": "all", "sort": "updated", "direction": "desc", "per_page": 100}
        first = self.request("GET", f"/repos/{owner}/{name}/issues", params=params, etag=etag)
        if first.not_modified:
            return first
        items = list(first.data or [])
        page = 1
        while len(items) == 100 * page and page < MAX_ISSUE_PAGES:
            page += 1
            more = self.request(
                "GET", f"/repos/{owner}/{name}/issues", params={**params, "page": page}
            )
            batch = list(more.data or [])
            items.extend(batch)
            if len(batch) < 100:
                break
        return GhResponse(first.status, items, first.etag, first.headers)

    def get_issue(self, owner: str, name: str, number: int) -> dict[str, Any]:
        r = self.request("GET", f"/repos/{owner}/{name}/issues/{number}")
        return r.data if isinstance(r.data, dict) else {}

    def list_commits(self, owner: str, name: str, branch: str, etag: str = "") -> GhResponse:
        params = {"per_page": COMMIT_LIMIT}
        if branch:
            params["sha"] = branch  # type: ignore[assignment]
        # an empty repo answers 409 ("Git Repository is empty"): treat it as no commits
        try:
            return self.request("GET", f"/repos/{owner}/{name}/commits", params=params, etag=etag)
        except GitHubError as e:
            if e.status == 409:
                return GhResponse(200, [], "", {})
            raise

    def get_readme(self, owner: str, name: str, etag: str = "") -> GhResponse:
        """The README as raw Markdown (status 404 = the repo has no README)."""
        return self.request(
            "GET",
            f"/repos/{owner}/{name}/readme",
            etag=etag,
            accept="application/vnd.github.raw+json",
            ok_404=True,
        )

    def list_releases(self, owner: str, name: str, etag: str = "") -> GhResponse:
        return self.request(
            "GET",
            f"/repos/{owner}/{name}/releases",
            params={"per_page": RELEASE_LIMIT},
            etag=etag,
        )

    def create_issue(self, owner: str, name: str, title: str, body: str) -> dict[str, Any]:
        r = self.request(
            "POST", f"/repos/{owner}/{name}/issues", json={"title": title, "body": body}
        )
        return r.data if isinstance(r.data, dict) else {}


# --------------------------------------------------------------------------- tokens

TOKEN_KIND = "github"


def secret_row(db: Session, user_id: str | None) -> UserSecret | None:
    if not user_id:
        return None
    return db.scalar(
        select(UserSecret).where(UserSecret.user_id == user_id, UserSecret.kind == TOKEN_KIND)
    )


def token_for_user(db: Session, user_id: str | None) -> str | None:
    """The user's GitHub token in plain text, or None (no token, or it cannot be decrypted).
    Use it only for the Authorization header; never return or log it."""
    row = secret_row(db, user_id)
    if row is None:
        return None
    try:
        return decrypt(row.ciphertext)
    except SecretError:
        return None


def token_kind(token: str) -> str:
    if token.startswith("github_pat_"):
        return "fine-grained"
    if token.startswith(("ghp_", "gho_", "ghu_", "ghs_")):
        return "classic"
    return "other"


# --------------------------------------------------------------------------- parse GitHub data


def parse_item(raw: dict[str, Any]) -> dict[str, Any]:
    """A GitHub issue (or PR from the issues API) -> GhItem column values."""
    pr = raw.get("pull_request")
    kind = "pr" if isinstance(pr, dict) else "issue"
    state = str(raw.get("state") or "open")
    if kind == "pr" and isinstance(pr, dict) and pr.get("merged_at"):
        state = "merged"
    body = str(raw.get("body") or "")
    return {
        "number": int(raw.get("number") or 0),
        "kind": kind,
        "title": str(raw.get("title") or "")[:1000],
        "state": state,
        "labels": [
            str(lab.get("name") if isinstance(lab, dict) else lab)
            for lab in raw.get("labels") or []
            if lab
        ],
        "assignees": [
            str(a.get("login")) for a in raw.get("assignees") or [] if isinstance(a, dict)
        ],
        "author": str((raw.get("user") or {}).get("login") or "")[:200],
        "body": body[:BODY_MAX_CHARS],
        "comments": int(raw.get("comments") or 0),
        "url": str(raw.get("html_url") or ""),
        "gh_created_at": parse_time(raw.get("created_at")),
        "gh_updated_at": parse_time(raw.get("updated_at")),
        "gh_closed_at": parse_time(raw.get("closed_at")),
    }


def parse_commit(raw: dict[str, Any]) -> dict[str, Any]:
    c = raw.get("commit") or {}
    author = (c.get("author") or {}) if isinstance(c, dict) else {}
    login = (raw.get("author") or {}).get("login") if isinstance(raw.get("author"), dict) else None
    return {
        "sha": str(raw.get("sha") or "")[:40].lower(),
        "message": str(c.get("message") or "")[:5000],
        "author": str(login or author.get("name") or "")[:200],
        "date": parse_time(author.get("date")),
        "url": str(raw.get("html_url") or ""),
    }


def parse_release(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "tag": str(raw.get("tag_name") or ""),
        "name": str(raw.get("name") or raw.get("tag_name") or ""),
        "url": str(raw.get("html_url") or ""),
        "published_at": str(raw.get("published_at") or ""),
        "prerelease": bool(raw.get("prerelease")),
        "draft": bool(raw.get("draft")),
    }


def parse_repo_meta(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "owner": str((raw.get("owner") or {}).get("login") or ""),
        "name": str(raw.get("name") or ""),
        "description": str(raw.get("description") or ""),
        "private": bool(raw.get("private")),
        "html_url": str(raw.get("html_url") or ""),
        "default_branch": str(raw.get("default_branch") or "main"),
        "stars": int(raw.get("stargazers_count") or 0),
        "open_issues": int(raw.get("open_issues_count") or 0),
        "pushed_at": str(raw.get("pushed_at") or ""),
        "archived": bool(raw.get("archived")),
        "has_issues": bool(raw.get("has_issues", True)),
    }


# --------------------------------------------------------------------------- sync


@dataclass
class RepoSnapshot:
    """What a sync needs from the DB, so the network part needs no session."""

    id: str
    project_id: str
    owner: str
    name: str
    default_branch: str
    etag: dict[str, str]
    token: str | None
    token_note: str = ""

    def __repr__(self) -> str:  # never show the token
        return f"RepoSnapshot({self.owner}/{self.name}, token={'yes' if self.token else 'no'})"


@dataclass
class SyncData:
    """What a sync fetched. None for a part = not changed (304) or not fetched."""

    meta: dict[str, Any] | None = None
    items: list[dict[str, Any]] | None = None
    commits: list[dict[str, Any]] | None = None
    readme: str | None = None
    readme_changed: bool = False
    releases: list[dict[str, Any]] | None = None
    etag: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    fatal: GitHubError | None = None

    @property
    def error_text(self) -> str:
        if self.fatal is not None:
            return self.fatal.message
        return " ".join(dict.fromkeys(self.errors))


@dataclass
class SyncResult:
    new_items: int = 0
    updated_items: int = 0
    commits: int = 0
    imported: list[dict[str, Any]] = field(default_factory=list)
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "new_items": self.new_items,
            "updated_items": self.updated_items,
            "commits": self.commits,
            "imported": self.imported,
            "error": self.error,
            "ok": not self.error,
        }


def snapshot(db: Session, repo: Repo) -> RepoSnapshot:
    """Read what a sync needs. The token is the one of `connected_by_user_id` (public repos also
    work without one)."""
    token = token_for_user(db, repo.connected_by_user_id)
    note = ""
    if token is None and secret_row(db, repo.connected_by_user_id) is not None:
        note = "The saved GitHub token cannot be read any more. Enter it again in Account settings."
    return RepoSnapshot(
        id=repo.id,
        project_id=repo.project_id,
        owner=repo.owner,
        name=repo.name,
        default_branch=repo.default_branch or "",
        etag=dict(repo.etag or {}),
        token=token,
        token_note=note,
    )


def fetch_repo(snap: RepoSnapshot, *, full: bool = True) -> SyncData:
    """All network work of a sync (no database). Never raises GitHubError: errors are in the
    result (`fatal` stops the sync; `errors` are for single parts)."""
    out = SyncData(etag=dict(snap.etag))
    if snap.token_note:
        out.errors.append(snap.token_note)
    try:
        with GitHubClient(snap.token) as gh:
            r = gh.get_repo(snap.owner, snap.name, etag=snap.etag.get("repo", ""))
            if not r.not_modified:
                out.meta = parse_repo_meta(r.data or {})
                out.etag["repo"] = r.etag
            if not full:
                return out
            branch = snap.default_branch or (out.meta or {}).get("default_branch", "")
            parts = (
                ("items", lambda e: gh.list_issues(snap.owner, snap.name, etag=e)),
                ("commits", lambda e: gh.list_commits(snap.owner, snap.name, branch, etag=e)),
                ("readme", lambda e: gh.get_readme(snap.owner, snap.name, etag=e)),
                ("releases", lambda e: gh.list_releases(snap.owner, snap.name, etag=e)),
            )
            for part, call in parts:
                etag_key = f"{part}:{branch}" if part == "commits" else part
                try:
                    r = call(snap.etag.get(etag_key, ""))
                except GitHubError as e:
                    if e.kind in ("rate_limit", "auth", "network"):
                        out.fatal = e
                        return out
                    if part == "items" and e.kind == "gone":
                        out.items = []  # issues are turned off: nothing to show
                        continue
                    out.errors.append(f"{part.capitalize()}: {e.message}")
                    continue
                if r.not_modified:
                    continue
                out.etag[etag_key] = r.etag
                if part == "items":
                    out.items = [parse_item(x) for x in r.data or [] if isinstance(x, dict)]
                elif part == "commits":
                    out.commits = [parse_commit(x) for x in r.data or [] if isinstance(x, dict)]
                elif part == "readme":
                    out.readme_changed = True
                    out.readme = (r.data or "")[:README_MAX_CHARS] if r.status != 404 else None
                elif part == "releases":
                    out.releases = [parse_release(x) for x in r.data or [] if isinstance(x, dict)]
    except GitHubError as e:
        out.fatal = e
    return out


def upsert_item(db: Session, repo: Repo, values: dict[str, Any]) -> tuple[GhItem, bool]:
    """Insert or update one cached item. Returns (item, created)."""
    item = db.scalar(
        select(GhItem).where(GhItem.repo_id == repo.id, GhItem.number == values["number"])
    )
    created = item is None
    if item is None:
        item = GhItem(project_id=repo.project_id, repo_id=repo.id, number=values["number"])
        db.add(item)
    for k, v in values.items():
        if k != "number":
            setattr(item, k, v)
    return item, created


def apply_sync(db: Session, repo: Repo, data: SyncData) -> SyncResult:
    """Write what fetch_repo got into the cache tables and the repo row (no commit).
    Then auto-import issues with the repo's label. No event: the cache is not project content."""
    result = SyncResult(error=data.error_text)
    repo.etag = dict(data.etag)
    repo.last_error = result.error
    if data.fatal is not None:
        return result
    cache = dict(repo.cache or {})
    if data.meta is not None:
        cache.update({k: v for k, v in data.meta.items() if k not in ("owner", "name")})
    if data.readme_changed:
        cache["readme"] = data.readme
    if data.releases is not None:
        cache["releases"] = data.releases
    repo.cache = cache
    repo.last_synced_at = utcnow()

    if data.items is not None:
        for values in data.items:
            if not values["number"]:
                continue
            _item, created = upsert_item(db, repo, values)
            if created:
                result.new_items += 1
            else:
                result.updated_items += 1
    if data.commits is not None:
        keep = {c["sha"] for c in data.commits if c["sha"]}
        existing = {
            c.sha: c for c in db.scalars(select(GhCommit).where(GhCommit.repo_id == repo.id))
        }
        for sha, row in existing.items():
            if sha not in keep:
                db.delete(row)
        for c in data.commits:
            if not c["sha"]:
                continue
            row = existing.get(c["sha"])
            if row is None:
                row = GhCommit(project_id=repo.project_id, repo_id=repo.id, sha=c["sha"])
                db.add(row)
            row.message, row.author, row.date, row.url = (
                c["message"],
                c["author"],
                c["date"],
                c["url"],
            )
        result.commits = len(keep)
    db.flush()
    result.imported = auto_import(db, repo)
    return result


def sync_repo_in_request(db: Session, repo: Repo) -> SyncResult:
    """Sync one repo inside a write request or tool call: the network part runs with the
    database lock released. `repo` is reloaded afterwards; raises LookupError if it was removed."""
    snap = snapshot(db, repo)
    with released_write_lock(db):
        data = fetch_repo(snap)
    fresh = db.get(Repo, snap.id)
    if fresh is None:
        raise LookupError("This repo was disconnected while it was syncing.")
    return apply_sync(db, fresh, data)


def sync_repo_by_id(repo_id: str) -> SyncResult | None:
    """Sync one repo with its own sessions (background jobs, CLI). None if it is gone."""
    with session_scope() as db:
        repo = db.get(Repo, repo_id)
        if repo is None:
            return None
        snap = snapshot(db, repo)
    data = fetch_repo(snap)
    with session_scope(write=True) as db:
        repo = db.get(Repo, repo_id)
        if repo is None:
            return None
        return apply_sync(db, repo, data)


# --------------------------------------------------------------------------- links and import


def tracking_links(db: Session, project_id: str, keys: Iterable[str]) -> list[Link]:
    """`tracks` links in a project whose target is one of `keys` (GitHub issue keys or ids)."""
    keys = [k for k in keys if k]
    if not keys:
        return []
    return list(
        db.scalars(
            select(Link)
            .where(
                Link.project_id == project_id,
                Link.rel == "tracks",
                Link.dst_type == "github_issue",
                Link.dst_id.in_(keys),
            )
            .order_by(Link.created_at)
        )
    )


def item_keys(item: GhItem) -> list[str]:
    """All dst_ids a link to this item may use."""
    return [item.ref_key, item.id]


def find_item(db: Session, project_id: str, key: str) -> GhItem | None:
    """A cached item by "owner/name#12" (case-insensitive owner/name) or by id."""
    from cairn.entities import get_entity

    return get_entity(db, project_id, "github_issue", key)


def _issue_kind(labels: list[str]) -> str:
    low = {lab.lower() for lab in labels}
    if low & {"bug", "type: bug", "kind/bug"}:
        return "code_bug"
    if low & {"question", "type: question"}:
        return "question"
    if low & {"data", "data bug", "data-bug"}:
        return "data_bug"
    return "other"


def import_body(item: GhItem) -> str:
    body = (item.body or "").strip()
    head = f"Imported from GitHub: [{item.ref_key}]({item.url or ''})"
    return f"{body}\n\n---\n{head}" if body else head


def import_item(
    db: Session, project: Project, actor: Actor, item: GhItem, as_: str = "issue"
) -> tuple[str, Any, bool]:
    """Make a Cairn issue or task from a cached GitHub issue, linked with `tracks`.

    Idempotent: when a Cairn issue or task already tracks this GitHub issue, that one is
    returned and nothing is created. Returns (entity_type, row, created). No permission check,
    no commit.
    """
    from cairn.api.data import report_issue
    from cairn.api.tasks import create_task
    from cairn.events import record_event
    from cairn.links import add_link
    from cairn.models import Issue, Task
    from cairn.schemas.data import IssueIn
    from cairn.schemas.tasks import TaskIn

    if as_ not in ("issue", "task"):
        raise ValueError('Import as "issue" or "task".')
    for link in tracking_links(db, project.id, item_keys(item)):
        if link.src_type in ("issue", "task"):
            model = Issue if link.src_type == "issue" else Task
            row = db.get(model, link.src_id)
            if row is not None and row.project_id == project.id:
                return link.src_type, row, False
    title = (item.title or item.ref_key).strip()[:500] or item.ref_key
    closed = item.state != "open"
    if as_ == "issue":
        row = report_issue(
            db,
            project,
            actor,
            IssueIn(
                title=title,
                body=import_body(item),
                kind=_issue_kind(item.labels or []),  # type: ignore[arg-type]
                status="closed" if closed else "open",
                stage="code",
            ),
        )
    else:
        row = create_task(
            db,
            project,
            actor,
            TaskIn(
                title=title,
                body=import_body(item),
                status="done" if closed else "todo",
                stage="code",
                labels=[lab[:50] for lab in (item.labels or [])][:10],
            ),
        )
    add_link(
        db,
        project.id,
        actor,
        (as_, row.id),
        "tracks",
        ("github_issue", link_id_for(item.repo, item.number, item)),
        record=False,
    )
    label = f"#{row.number}"
    record_event(
        db,
        project.id,
        actor,
        "github_issue.imported",
        "github_issue",
        item.id,
        f"Imported GitHub issue {item.ref_key} as {as_} {label}",
        {"key": item.ref_key, "url": item.url, "as": as_, "target": f"{as_}:{row.id}"},
    )
    return as_, row, True


def auto_import(db: Session, repo: Repo) -> list[dict[str, Any]]:
    """Import open GitHub issues (not PRs) that have the repo's auto-import label as Cairn
    issues. Runs after each sync. The actor is the system (no user)."""
    label = str((repo.settings or {}).get("auto_import_label") or "").strip().lower()
    if not label:
        return []
    project = db.get(Project, repo.project_id)
    if project is None or project.archived_at is not None:
        return []
    out: list[dict[str, Any]] = []
    items = db.scalars(
        select(GhItem).where(
            GhItem.repo_id == repo.id, GhItem.kind == "issue", GhItem.state == "open"
        )
    )
    system = Actor(user=None)
    for item in items:
        if label not in {lab.lower() for lab in item.labels or []}:
            continue
        if tracking_links(db, project.id, item_keys(item)):
            continue
        etype, row, created = import_item(db, project, system, item, "issue")
        if created:
            out.append({"key": item.ref_key, "type": etype, "id": row.id, "number": row.number})
    return out


# --------------------------------------------------------------------------- commits <-> steps


def short_sha(sha: str) -> str:
    return (sha or "")[:7]


def commit_matches(sha: str, git_commit: str) -> bool:
    """A step's git_commit (full or at least 7 characters) names this commit."""
    a, b = (sha or "").lower(), (git_commit or "").strip().lower()
    if len(b) < 7 or len(a) < 7:
        return False
    return a.startswith(b) or b.startswith(a)


def steps_for_commits(db: Session, project_id: str, shas: list[str]) -> dict[str, list[Step]]:
    """{sha: [steps whose git_commit matches]} for a list of commit SHAs."""
    if not shas:
        return {}
    prefixes = {s[:7].lower() for s in shas if s}
    rows = db.scalars(
        select(Step).where(
            Step.project_id == project_id,
            Step.git_commit != "",
            or_(*[Step.git_commit.ilike(f"{p}%") for p in prefixes]),
        )
    )
    out: dict[str, list[Step]] = {}
    steps = list(rows)
    for sha in shas:
        hits = [s for s in steps if commit_matches(sha, s.git_commit)]
        if hits:
            out[sha] = hits
    return out


def commits_for_step(db: Session, step: Step) -> list[GhCommit]:
    gc = (step.git_commit or "").strip().lower()
    if len(gc) < 7:
        return []
    rows = db.scalars(
        select(GhCommit).where(
            GhCommit.project_id == step.project_id, GhCommit.sha.like(f"{gc[:7]}%")
        )
    )
    return [c for c in rows if commit_matches(c.sha, gc)]


# --------------------------------------------------------------------------- scheduler


def sync_enabled(settings: Settings) -> bool:
    return bool(settings.background_jobs) and float(settings.github_sync_minutes or 0) > 0


def _repo_ids() -> list[str]:
    with session_scope() as db:
        return list(db.scalars(select(Repo.id).order_by(Repo.created_at)))


async def sync_all_once() -> int:
    """Sync every connected repo once (network outside the write gate). Returns how many."""
    ids = await asyncio.to_thread(_repo_ids)
    done = 0
    for repo_id in ids:
        try:
            snap = await asyncio.to_thread(_snapshot_by_id, repo_id)
            if snap is None:
                continue
            data = await asyncio.to_thread(fetch_repo, snap)
            async with write_gate():
                await asyncio.to_thread(_apply_by_id, repo_id, data)
            done += 1
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001  one bad repo must not stop the others
            log.exception("github: sync of repo %s failed", repo_id)
    return done


def _snapshot_by_id(repo_id: str) -> RepoSnapshot | None:
    with session_scope() as db:
        repo = db.get(Repo, repo_id)
        return snapshot(db, repo) if repo is not None else None


def _apply_by_id(repo_id: str, data: SyncData) -> None:
    with session_scope(write=True) as db:
        repo = db.get(Repo, repo_id)
        if repo is not None:
            apply_sync(db, repo, data)


async def _loop(interval: float, first_delay: float) -> None:
    await asyncio.sleep(first_delay)
    while True:
        try:
            n = await sync_all_once()
            if n:
                log.info("github: synced %d repos", n)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("github: scheduled sync failed")
        await asyncio.sleep(interval)


@contextlib.asynccontextmanager
async def scheduler(settings: Settings) -> AsyncIterator[asyncio.Task[None] | None]:
    """Background GitHub sync for the app lifespan. Runs every CAIRN_GITHUB_SYNC_MINUTES when
    CAIRN_BACKGROUND_JOBS is true; does nothing otherwise (tests)."""
    task: asyncio.Task[None] | None = None
    if sync_enabled(settings):
        interval = max(60.0, float(settings.github_sync_minutes) * 60.0)
        log.info("github: sync scheduler started (every %.0f s)", interval)
        task = asyncio.get_running_loop().create_task(_loop(interval, 45.0), name="cairn-github")
    try:
        yield task
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
