"""Final round, lane L0: the new settings, schema fields and columns other lanes build on."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from cairn.config import Settings
from cairn.schemas.agents import TokenIn
from cairn.schemas.log import RunIn, RunPatch, StepPatch


def _settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


def test_signup_mode_defaults_and_old_alias(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("CAIRN_ENV", "CAIRN_SIGNUP_MODE", "CAIRN_ALLOW_SIGNUP"):
        monkeypatch.delenv(key, raising=False)
    dev = _settings()
    assert dev.env == "dev" and dev.signup_mode == "open" and dev.signup_open
    assert dev.allow_signup is True  # old code that reads allow_signup still works
    prod = _settings(env="production")
    assert prod.is_production and prod.signup_mode == "closed" and not prod.signup_open
    # the old CAIRN_ALLOW_SIGNUP is read when CAIRN_SIGNUP_MODE is not set
    assert _settings(allow_signup=False).signup_mode == "closed"
    assert _settings(env="production", allow_signup=True).signup_mode == "open"
    monkeypatch.setenv("CAIRN_ALLOW_SIGNUP", "false")
    assert _settings().signup_mode == "closed"
    # signup_mode wins over the old name
    both = _settings(signup_mode="closed", allow_signup=True)
    assert both.allow_signup is False and not both.signup_open
    # tests and code that close sign-up through either field close it
    s = _settings()
    s.allow_signup = False
    assert not s.signup_open


def test_new_settings_have_safe_defaults() -> None:
    s = _settings()
    assert s.admin_email == "" and s.secret_key_previous == ""
    assert s.max_project_storage_mb == 500 and s.max_user_storage_mb == 2000
    assert s.privacy_md == "" and s.terms_md == ""


def test_schemas_accept_the_new_fields() -> None:
    assert TokenIn(name="t", scopes=["read", "log"]).scopes == ["read", "log"]
    with pytest.raises(ValidationError):
        TokenIn(name="t", scopes=["admin"])
    run = RunIn(
        name="r",
        code={"commit": "a" * 40, "dirty": False},
        environment={"lockfile": {"name": "uv.lock", "sha256": "b" * 64}, "gpu": "GH200"},
        seed=[1, 2, 3],
        compute={"gpu_hours": 1.5},
        client_key="  ",
    )
    dumped = run.model_dump()
    assert dumped["code"] == {"commit": "a" * 40, "dirty": False}  # no empty keys
    assert dumped["environment"]["lockfile"] == {"name": "uv.lock", "sha256": "b" * 64}
    assert dumped["client_key"] is None  # blank = none
    assert RunPatch(code=None).model_dump(exclude_unset=True) == {"code": None}
    assert StepPatch(outcome=None).model_dump(exclude_unset=True) == {"outcome": ""}


def test_steps_and_runs_store_the_trail_fields(client, login, make_user, make_project) -> None:
    ana = make_user("ana@example.org", "Ana")
    make_project(ana, "private", slug="trail")
    login(client, ana)
    r = client.post(
        "/api/projects/trail/steps",
        json={"title": "Regrid", "outcome": "Grid is 0.25 deg now", "done_on": "2026-11-17"},
    )
    assert r.status_code == 201, r.text
    step = r.json()
    assert step["outcome"] == "Grid is 0.25 deg now" and step["done_on"] == "2026-11-17"
    r = client.patch(f"/api/projects/trail/steps/{step['id']}", json={"outcome": "Changed"})
    assert r.status_code == 200 and r.json()["outcome"] == "Changed"

    r = client.post(
        "/api/projects/trail/runs",
        json={"name": "baseline", "code": {"commit": "abc123", "dirty": True}, "seed": 42},
    )
    assert r.status_code == 201, r.text
    run = r.json()
    assert run["code"] == {"commit": "abc123", "dirty": True} and run["seed"] == 42
    assert run["environment"] is None and run["compute"] is None
    r = client.patch(f"/api/projects/trail/runs/{run['id']}", json={"compute": {"nodes": 4}})
    assert r.status_code == 200 and r.json()["compute"] == {"nodes": 4}

    r = client.post("/api/projects/trail/findings", json={"title": "It works"})
    assert r.status_code == 201, r.text
    found = r.json()
    assert found["checked_by"] is None and found["check_note"] == ""
    assert found["needs_recheck"] is False

    project = client.get("/api/projects/trail").json()
    assert project["agent_rules"] == "" and project["checklist_dismissed_at"] is None
