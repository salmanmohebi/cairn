"""Final round, PLAN A8: the impact walk only looks at the requested items, and the list pages
stay inside a fixed SQL query budget on a big project."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta

import pytest

from cairn.db import utcnow
from cairn.models.core import Link
from cairn.models.data import Dataset, Issue
from cairn.models.log import Finding, Run, Step
from query_counter import count_queries

STEPS = 500
ISSUES = 5


@pytest.fixture
def big(db, make_user, make_project, client, login):
    """500 steps (chains of derived data), 50 runs, 20 results and 5 open issues."""
    ana = make_user("ana@example.org", "Ana")
    project = make_project(ana, "private", slug="big")
    login(client, ana)
    now = utcnow()
    datasets = [
        Dataset(
            project_id=project.id, name=f"Data {i}", slug=f"data-{i}", created_by_user_id=ana.id
        )
        for i in range(10)
    ]
    db.add_all(datasets)
    db.flush()
    runs = [
        Run(project_id=project.id, name=f"run-{i}", status="done", created_by_user_id=ana.id)
        for i in range(50)
    ]
    db.add_all(runs)
    db.flush()
    steps = []
    for i in range(STEPS):
        steps.append(
            Step(
                project_id=project.id,
                title=f"Step {i}",
                stage="data" if i % 2 else "train",
                status="done",
                started_at=now - timedelta(minutes=STEPS - i),
                run_id=runs[i % 50].id if i % 3 == 0 else None,
                created_by_user_id=ana.id,
            )
        )
    db.add_all(steps)
    db.flush()
    links = []
    for i, s in enumerate(steps):
        # every step reads a dataset; every 10th step produces a run
        ds = datasets[i % 10]
        links.append(
            Link(
                project_id=project.id,
                src_type="step",
                src_id=s.id,
                rel="derived_from",
                dst_type="dataset",
                dst_id=ds.id,
            )
        )
        if i % 10 == 0:
            links.append(
                Link(
                    project_id=project.id,
                    src_type="run",
                    src_id=runs[i // 10].id,
                    rel="produced_by",
                    dst_type="step",
                    dst_id=s.id,
                )
            )
    findings = []
    for i in range(20):
        f = Finding(project_id=project.id, title=f"Result {i}", created_by_user_id=ana.id)
        db.add(f)
        db.flush()
        findings.append(f)
        links.append(
            Link(
                project_id=project.id,
                src_type="finding",
                src_id=f.id,
                rel="evidence",
                dst_type="run",
                dst_id=runs[i].id,
            )
        )
    for n in range(ISSUES):
        issue = Issue(
            project_id=project.id,
            number=n + 1,
            title=f"Bug {n}",
            status="open",
            created_by_user_id=ana.id,
        )
        db.add(issue)
        db.flush()
        links.append(
            Link(
                project_id=project.id,
                src_type="issue",
                src_id=issue.id,
                rel="affects",
                dst_type="dataset",
                dst_id=datasets[n].id,
            )
        )
    db.add_all(links)
    db.commit()
    return {"project": project, "datasets": datasets, "runs": runs, "steps": steps}


def _get(client, url):
    with count_queries() as q:
        r = client.get(url)
    assert r.status_code == 200, r.text
    return r, q


def test_steps_list_budget(client, big) -> None:
    r, q = _get(client, "/api/projects/big/steps")
    assert q.count < 40, q.report()
    items = r.json()["items"]
    assert r.json()["total"] == STEPS and len(items) == 50
    # half of the datasets have an open issue: their steps show it
    flagged = [s for s in items if s["open_issues"]]
    assert flagged and len(flagged) < len(items)
    for s in flagged:
        assert s["open_issues"][0]["depth"] == 1
        assert s["open_issues"][0]["via"]["type"] == "dataset"


def test_runs_and_feed_budget(client, big) -> None:
    r, q = _get(client, "/api/projects/big/runs")
    assert q.count < 40, q.report()
    runs = r.json()["items"]
    assert any(run["open_issues"] for run in runs)  # run <- step <- dataset with a bug
    r, q = _get(client, "/api/projects/big/feed?group_steps=false&limit=50")
    assert q.count < 40, q.report()
    r, q = _get(client, "/api/projects/big/findings")
    assert q.count < 40, q.report()
    assert any(f["open_issues"] for f in r.json()["items"])  # result -> run -> step -> data


@contextmanager
def vault_writes_off() -> Iterator[None]:
    """Remove the project-folder write hooks for a moment, to count only the step code."""
    from sqlalchemy import event

    from cairn.db import SessionLocal
    from cairn.vault import engine

    hooks = [
        ("after_flush", engine._after_flush),
        ("before_commit", engine._before_commit),
        ("after_commit", engine._after_commit),
        ("after_rollback", engine._after_rollback),
        ("do_orm_execute", engine._on_orm_execute),
    ]
    for name, fn in hooks:
        event.remove(SessionLocal, name, fn)
    try:
        yield
    finally:
        for name, fn in hooks:
            event.listen(SessionLocal, name, fn)


def test_step_response_budget(db, big) -> None:
    """The step a POST/PATCH returns computes its issues for that step only (PLAN A8)."""
    from cairn.api.steps import steps_out

    project, step = big["project"], big["steps"][0]
    with count_queries() as q:
        [out] = steps_out(db, project, [step])
    assert out.open_issues and out.open_issues[0].issue.title == "#1 Bug 0"
    assert q.count < 12, q.report()


def test_write_step_budget(client, big) -> None:
    ds = big["datasets"][0]
    # The whole request, project-folder write included. Most queries here are login, event
    # chain, notifications, search and the Markdown file; the issue walk is one query.
    with count_queries() as q:
        r = client.post(
            "/api/projects/big/steps",
            json={"title": "New step", "inputs": [f"dataset:{ds.slug}"]},
        )
    assert r.status_code == 201, r.text
    assert q.count < 55, q.report()
    assert r.json()["open_issues"][0]["issue"]["title"] == "#1 Bug 0"
    step_id = r.json()["id"]
    with vault_writes_off(), count_queries() as q:
        r = client.post(
            "/api/projects/big/steps",
            json={"title": "Second step", "inputs": [f"dataset:{ds.slug}"]},
        )
    assert r.status_code == 201, r.text
    assert q.count < 40, q.report()
    with vault_writes_off(), count_queries() as q:
        r = client.patch(f"/api/projects/big/steps/{step_id}", json={"why": "Because"})
    assert r.status_code == 200, r.text
    assert q.count < 40, q.report()


def test_steps_list_is_fast(client, big) -> None:
    client.get("/api/projects/big/steps")  # warm up
    t0 = time.perf_counter()
    r = client.get("/api/projects/big/steps")
    elapsed = time.perf_counter() - t0
    assert r.status_code == 200
    # PLAN A8 asks < 100 ms locally; leave room for slow CI machines
    assert elapsed < 1.0, f"GET /steps took {elapsed * 1000:.0f} ms"
