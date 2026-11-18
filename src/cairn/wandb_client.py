"""Module O4: the one Weights & Biases client (GraphQL at CAIRN_WANDB_API_URL).

All W&B calls go through this module; tests mock it (httpx.MockTransport via `set_transport`),
no network in tests. Per-user API keys are stored encrypted (cairn.secrets, models.UserSecret
kind "wandb"). Cairn only reads from W&B; it never writes there.

    client = WandbClient(api_key)
    client.viewer()                                  # {"username", "entity"}; checks the key
    client.get_run("team", "project", "abc123")      # one run (WandbRun)
    client.list_runs("team", "project", group="g")   # all runs of a project (pages of 50)

Helpers: `parse_run_url(url)` -> (entity, project, run_id) | None, `run_url(...)`,
`clean_config(config)` and `clean_summary(summary)` (drop W&B internals, unwrap {"value": x}).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx

from cairn.config import get_settings

TIMEOUT = 20.0
PAGE_SIZE = 50
MAX_RUNS = 2000
# W&B run state -> Cairn run status
STATE_TO_STATUS = {
    "running": "running",
    "pending": "planned",
    "finished": "done",
    "failed": "failed",
    "crashed": "failed",
    "killed": "discarded",
    "preempted": "failed",
}

_transport: httpx.BaseTransport | None = None


def set_transport(transport: httpx.BaseTransport | None) -> None:
    """Use this transport for every W&B request (tests: httpx.MockTransport). None = network."""
    global _transport
    _transport = transport


class WandbError(Exception):
    """A clear, simple message for the user. `status` is the HTTP status (0 = no answer)."""

    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass
class WandbRun:
    id: str  # the run id in the URL (W&B "name")
    entity: str
    project: str
    display_name: str = ""
    state: str = ""
    group: str = ""
    job_type: str = ""
    notes: str = ""
    tags: list[str] = field(default_factory=list)
    config: dict[str, Any] = field(default_factory=dict)
    summary: dict[str, Any] = field(default_factory=dict)
    created_at: datetime | None = None
    heartbeat_at: datetime | None = None

    @property
    def url(self) -> str:
        return run_url(self.entity, self.project, self.id)

    @property
    def status(self) -> str:
        return STATE_TO_STATUS.get(self.state, "done" if self.state else "running")


# --------------------------------------------------------------------------- URLs


_RUN_PATH = re.compile(r"^/([^/]+)/([^/]+)/runs/([^/?#]+)")


def parse_run_url(url: str | None) -> tuple[str, str, str] | None:
    """'https://wandb.ai/<entity>/<project>/runs/<id>[/...]' -> (entity, project, id).

    Any host that contains "wandb" works (wandb.ai, a self-hosted W&B server). None otherwise.
    """
    if not url:
        return None
    try:
        u = urlparse(url.strip())
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or "wandb" not in (u.hostname or ""):
        return None
    m = _RUN_PATH.match(u.path or "")
    if not m:
        return None
    return m.group(1), m.group(2), m.group(3)


def run_url(entity: str, project: str, run_id: str) -> str:
    return f"https://wandb.ai/{entity}/{project}/runs/{run_id}"


def parse_target(target: str) -> tuple[str, str]:
    """'<entity>/<project>' (or a W&B project URL) -> (entity, project)."""
    t = (target or "").strip()
    if t.startswith(("http://", "https://")):
        parts = [p for p in urlparse(t).path.split("/") if p]
    else:
        parts = [p for p in t.split("/") if p]
    if len(parts) < 2:
        raise WandbError("Give the W&B project as <entity>/<project>, for example my-team/snow")
    return parts[0], parts[1]


# --------------------------------------------------------------------------- cleaning


def _scalar(value: Any) -> bool:
    return isinstance(value, (int, float, str, bool)) or value is None


def clean_config(config: Any) -> dict[str, Any]:
    """W&B config -> plain dict: unwrap {"value": x, "desc": ...}, drop keys starting with "_"."""
    if isinstance(config, str):
        try:
            config = json.loads(config)
        except ValueError:
            return {}
    if not isinstance(config, dict):
        return {}
    out: dict[str, Any] = {}
    for key, value in config.items():
        if str(key).startswith("_"):
            continue
        if isinstance(value, dict) and "value" in value and set(value) <= {"value", "desc"}:
            value = value["value"]
        out[str(key)] = value
    return dict(sorted(out.items()))


def clean_summary(summary: Any) -> dict[str, Any]:
    """W&B summary -> metrics: keep numbers, strings and booleans; drop "_" keys and media."""
    if isinstance(summary, str):
        try:
            summary = json.loads(summary)
        except ValueError:
            return {}
    if not isinstance(summary, dict):
        return {}
    out: dict[str, Any] = {}
    for key, value in summary.items():
        if str(key).startswith("_") or not _scalar(value) or value is None:
            continue
        if isinstance(value, float) and value != value:  # NaN
            continue
        out[str(key)] = value
    return dict(sorted(out.items()))


def _dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


# --------------------------------------------------------------------------- client

RUN_FIELDS = """
  name
  displayName
  state
  group
  jobType
  notes
  tags
  config
  summaryMetrics
  createdAt
  heartbeatAt
"""

VIEWER_QUERY = "query Viewer { viewer { username entity } }"
RUN_QUERY = (
    "query Run($entity: String!, $project: String!, $name: String!) {"
    " project(name: $project, entityName: $entity) { run(name: $name) {" + RUN_FIELDS + "} } }"
)
RUNS_QUERY = (
    "query Runs($entity: String!, $project: String!, $first: Int!, $cursor: String,"
    " $filters: JSONString) {"
    " project(name: $project, entityName: $entity) {"
    ' runs(first: $first, after: $cursor, filters: $filters, order: "+created_at") {'
    " pageInfo { hasNextPage endCursor } edges { node {" + RUN_FIELDS + "} } } } }"
)


class WandbClient:
    """Read-only W&B GraphQL client. One instance per API key."""

    def __init__(self, api_key: str, base_url: str | None = None):
        if not api_key or not api_key.strip():
            raise WandbError("A W&B API key is needed. Add it in Account settings.")
        self.base_url = (base_url or get_settings().wandb_api_url).rstrip("/")
        self._client = httpx.Client(
            base_url=self.base_url,
            auth=("api", api_key.strip()),
            timeout=TIMEOUT,
            transport=_transport,
            headers={"User-Agent": "cairn", "Accept": "application/json"},
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> WandbClient:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def query(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            r = self._client.post("/graphql", json={"query": query, "variables": variables or {}})
        except httpx.TimeoutException:
            raise WandbError("W&B did not answer in time. Try again later.") from None
        except httpx.HTTPError:
            raise WandbError("Cannot reach W&B. Check the connection.") from None
        if r.status_code in (401, 403):
            raise WandbError("W&B did not accept the API key.", r.status_code)
        if r.status_code == 429:
            raise WandbError("W&B is rate limiting us. Try again in a few minutes.", 429)
        if r.status_code >= 400:
            raise WandbError(f"W&B answered with error {r.status_code}.", r.status_code)
        try:
            data = r.json()
        except ValueError:
            raise WandbError("W&B sent an answer Cairn cannot read.", r.status_code) from None
        if data.get("errors"):
            msg = str((data["errors"][0] or {}).get("message") or "unknown error")
            if "permission" in msg.lower() or "not found" in msg.lower():
                raise WandbError("W&B says this project or run does not exist or is private.", 404)
            raise WandbError(f"W&B error: {msg[:200]}", r.status_code)
        return data.get("data") or {}

    def viewer(self) -> dict[str, str]:
        """Check the key. Returns {"username", "entity"}."""
        v = (self.query(VIEWER_QUERY).get("viewer")) or None
        if not v:
            raise WandbError("W&B did not accept the API key.", 401)
        return {"username": str(v.get("username") or ""), "entity": str(v.get("entity") or "")}

    def _run(self, entity: str, project: str, node: dict[str, Any]) -> WandbRun:
        return WandbRun(
            id=str(node.get("name") or ""),
            entity=entity,
            project=project,
            display_name=str(node.get("displayName") or ""),
            state=str(node.get("state") or ""),
            group=str(node.get("group") or ""),
            job_type=str(node.get("jobType") or ""),
            notes=str(node.get("notes") or ""),
            tags=[str(t) for t in node.get("tags") or []],
            config=clean_config(node.get("config")),
            summary=clean_summary(node.get("summaryMetrics")),
            created_at=_dt(node.get("createdAt")),
            heartbeat_at=_dt(node.get("heartbeatAt")),
        )

    def get_run(self, entity: str, project: str, run_id: str) -> WandbRun:
        data = self.query(RUN_QUERY, {"entity": entity, "project": project, "name": run_id})
        node = ((data.get("project") or {}).get("run")) or None
        if not node:
            raise WandbError("This W&B run was not found (or your key cannot see it).", 404)
        return self._run(entity, project, node)

    def list_runs(
        self, entity: str, project: str, *, group: str | None = None, limit: int = MAX_RUNS
    ) -> Iterator[WandbRun]:
        """All runs of a W&B project, oldest first (optionally of one group)."""
        if not self.query(
            "query P($entity: String!, $project: String!) {"
            " project(name: $project, entityName: $entity) { name } }",
            {"entity": entity, "project": project},
        ).get("project"):
            raise WandbError("This W&B project was not found (or your key cannot see it).", 404)
        filters = json.dumps({"group": group}) if group else None
        cursor: str | None = None
        n = 0
        while True:
            data = self.query(
                RUNS_QUERY,
                {
                    "entity": entity,
                    "project": project,
                    "first": PAGE_SIZE,
                    "cursor": cursor,
                    "filters": filters,
                },
            )
            runs = ((data.get("project") or {}).get("runs")) or {}
            for edge in runs.get("edges") or []:
                node = (edge or {}).get("node")
                if node:
                    yield self._run(entity, project, node)
                    n += 1
                    if n >= limit:
                        return
            info = runs.get("pageInfo") or {}
            if not info.get("hasNextPage") or not info.get("endCursor"):
                return
            cursor = str(info["endCursor"])
