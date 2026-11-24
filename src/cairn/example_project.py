"""Day one (pro round P1): "Start from the example project" in the New project dialog.

It makes a NEW private project for the person who asks, named "Example project (fictional)",
and fills it with a small, clearly fictional river-flow study: data with and without a
location, a finished run with its step, a run and a step that are running now, results
(one without a linked run), decisions, a question, tasks, an open data issue and meeting notes
with action items. So every part of Cairn (Doing now, Waiting for you, "Missing: …", the
Inbox) has something to show. Delete it like any project (Project settings › Delete).

The content goes through the normal API, as the person who asked (their session cookie), by
calling the app in-process (ASGI). So it is exactly like hand-made content: permission checks,
events, search index, Markdown files and git commits. No extra accounts are made (a server must
never get people with known passwords).
"""

from __future__ import annotations

import secrets
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
from fastapi import HTTPException, Request

EXAMPLE_NAME = "Example project (fictional)"
EXAMPLE_DESCRIPTION = (
    "A fictional example to explore Cairn: forecasting river flow from weather data. "
    "Nothing here is real. Delete it when you are done (Project settings)."
)
START_HERE = """\
**This is a fictional example project.** Nothing here is real data. Look around, change things,
and delete the project when you are done (Project settings › Delete project).

**Goal:** forecast daily river flow one week ahead from weather station data.

**Where to start**
1. *Doing now* on Home shows what people and agents work on at this moment.
2. Open **Experiments**: one result has no linked run, so it says "Missing: run".
3. Open **Data**: one dataset has no license and no location yet.
4. The data issue on the weather stations shows what it may break.
"""


class _Api:
    """Calls this app's API in-process as the person (their cookie), and stops on errors."""

    def __init__(self, client: httpx.AsyncClient, headers: dict[str, str]):
        self.c = client
        self.headers = headers
        self.slug = ""

    def _url(self, path: str) -> str:
        return path if path.startswith("/api/") else f"/api/projects/{self.slug}{path}"

    async def call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        r = await self.c.request(method, self._url(path), json=body, headers=self.headers)
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail")
            except ValueError:
                detail = r.text[:200]
            raise HTTPException(
                r.status_code if r.status_code < 500 else 500,
                f"Could not make the example project ({method} {path}): {detail}",
            )
        return r.json() if r.content else None

    async def post(self, path: str, body: dict[str, Any] | None = None) -> Any:
        return await self.call("POST", path, body or {})


def _ref(t: str, i: str) -> dict[str, str]:
    return {"type": t, "id": i}


async def create_example(request: Request) -> dict[str, Any]:
    """Create and fill the example project. Returns {slug, name, url}."""
    headers = {}
    if request.headers.get("cookie"):
        headers["cookie"] = request.headers["cookie"]
    if request.headers.get("authorization"):
        headers["authorization"] = request.headers["authorization"]
    transport = httpx.ASGITransport(app=request.app)
    base = f"{request.url.scheme}://{request.headers.get('host', 'cairn.local')}"
    async with httpx.AsyncClient(transport=transport, base_url=base, timeout=60) as client:
        api = _Api(client, headers)
        me = await api.call("GET", "/api/me")
        user = (me or {}).get("user")
        if not user:
            raise HTTPException(401, "Log in first")
        if (me or {}).get("agent"):
            raise HTTPException(403, "Only a person can make the example project")
        slug = f"example-{secrets.token_hex(3)}"
        project = await api.post(
            "/api/projects",
            {
                "name": EXAMPLE_NAME,
                "slug": slug,
                "description": EXAMPLE_DESCRIPTION,
                "visibility": "private",
                "start_here": START_HERE,
            },
        )
        api.slug = project["slug"]
        await _fill(api, user)
    return {"slug": project["slug"], "name": project["name"], "url": f"/p/{project['slug']}"}


async def _fill(api: _Api, user: dict[str, Any]) -> None:
    now = datetime.now(UTC)
    me = user["id"]
    share = await api.post(
        "/locations",
        {
            "name": "lab-share",
            "kind": "share",
            "root": "/data/example-river",
            "access_note": "Fictional location: there are no real files here.",
        },
    )
    gauges = await api.post(
        "/datasets",
        {
            "name": "River gauges (fictional)",
            "slug": "river-gauges",
            "role": "target",
            "description": "Daily river flow at 12 (fictional) gauges, 2010-2024.",
            "license": "CC-BY-4.0 (fictional)",
            "version": "v2",
        },
    )
    await api.post(
        "/pointers/bulk",
        {
            "owner_type": "dataset",
            "owner_id": gauges["id"],
            "location_id": share["id"],
            "lines": "gauges/daily_flow.parquet parquet",
        },
    )
    stations = await api.post(
        "/datasets",
        {
            "name": "Weather stations (fictional)",
            "slug": "weather-stations",
            "role": "input",
            "description": "Hourly rain and temperature from 40 (fictional) stations.",
        },
    )
    baseline = await api.post(
        "/runs",
        {
            "name": "persistence-baseline",
            "group": "flow",
            "intent": "The simplest forecast: next week's flow = this week's flow.",
            "config": {"model": "persistence", "horizon_days": 7},
            "status": "done",
            "started_at": (now - timedelta(days=2, hours=1)).isoformat(),
            "ended_at": (now - timedelta(days=2)).isoformat(),
            "metrics": {"val_nse": 0.61, "test_nse": 0.58},
            "inputs": [_ref("dataset", gauges["id"])],
            "code": {"repo": "https://example.org/river-flow", "commit": "3a1f9c2", "dirty": False},
            "environment": {"python": "3.12.7", "lockfile": {"name": "uv.lock"}},
            "seed": 0,
        },
    )
    await api.post(
        "/steps",
        {
            "stage": "train",
            "title": "Score the persistence baseline",
            "why": "We need a number to beat before we train anything.",
            "how": "Nash-Sutcliffe efficiency (NSE) on 2023 (val) and 2024 (test).",
            "command": "python -m riverflow.score --model persistence",
            "git_commit": "3a1f9c2",
            "run_id": baseline["id"],
            "inputs": [_ref("dataset", gauges["id"])],
            "outputs": [_ref("run", baseline["id"])],
            "exit_code": 0,
            "outcome": "Test NSE 0.58. Every model must beat this.",
        },
    )
    running = await api.post(
        "/runs",
        {
            "name": "lstm-rain",
            "group": "flow",
            "intent": "An LSTM on rain and temperature: does weather data help?",
            "config": {"model": "lstm", "hidden": 64, "horizon_days": 7},
            "status": "running",
            "started_at": (now - timedelta(minutes=40)).isoformat(),
            "inputs": [_ref("dataset", gauges["id"]), _ref("dataset", stations["id"])],
        },
    )
    await api.post(
        "/steps",
        {
            "stage": "train",
            "status": "running",
            "title": "Train the LSTM with rain input",
            "why": "Rain should tell us about floods before the gauges see them.",
            "started_at": (now - timedelta(minutes=40)).isoformat(),
            "run_id": running["id"],
            "inputs": [_ref("dataset", stations["id"])],
        },
    )
    await api.post(
        "/findings",
        {
            "title": "Persistence reaches NSE 0.58 on the test year",
            "body": "The baseline is stronger than we thought in dry months.",
            "status": "published",
            "stage": "eval",
            "evidence": [_ref("run", baseline["id"])],
        },
    )
    await api.post(
        "/findings",
        {
            "title": "Floods are forecast too late by about two days",
            "body": "Seen by eye in the 2024 spring floods. No run is linked yet.",
            "status": "draft",
            "stage": "eval",
        },
    )
    await api.post(
        "/decisions",
        {
            "title": "Score models with NSE on 2024",
            "context": "We need one score and one test year before we compare models.",
            "decision": "The main score is NSE on 2024. 2023 is for validation.",
            "alternatives": "- RMSE: depends on river size.\n- A random split: leaks the season.",
            "status": "accepted",
        },
    )
    await api.post(
        "/decisions",
        {
            "title": "Drop stations with more than 20% missing hours",
            "context": "Some stations have long gaps.",
            "decision": "We drop them for now.",
            "status": "proposed",
        },
    )
    await api.post(
        "/issues",
        {
            "title": "Rain is in mm/h at some stations and mm/day at others",
            "body": "Station files from 2015 use mm/day. Fictional, but a classic.",
            "kind": "data_bug",
            "severity": "high",
            "stage": "data",
            "affects": [_ref("dataset", stations["id"])],
        },
    )
    await api.post(
        "/ideas",
        {
            "title": "Add snow melt as an input",
            "body": "Spring floods follow snow melt in the mountains.",
            "motivation": "The model misses spring floods.",
            "hypothesis": "With a melt index, spring NSE goes up by 0.05.",
            "status": "discussing",
        },
    )
    await api.post(
        "/threads",
        {
            "title": "Should we forecast 3 days or 7 days ahead?",
            "body": "Users asked for 7 days, but 3 days may be much better. What do you think?",
        },
    )
    await api.post(
        "/tasks",
        {
            "title": "Fix the rain units before training again",
            "body": "See the data issue on the weather stations.",
            "status": "doing",
            "priority": "high",
            "stage": "data",
            "assignee_user_id": me,
        },
    )
    await api.post(
        "/tasks",
        {"title": "Write the data section of the report", "status": "todo", "stage": "write"},
    )
    day = date.today() - timedelta(days=3)
    await api.post(
        "/meetings",
        {
            "title": "Weekly sync (example)",
            "date": day.isoformat(),
            "attendees": [user.get("name") or "Me"],
            "notes": (
                "## Notes\n- The LSTM is training; first numbers on Friday.\n\n"
                "## Action items\n- [ ] Ask the station provider about the rain units\n"
                "- [ ] Plot the 2024 spring floods\n"
            ),
        },
    )
