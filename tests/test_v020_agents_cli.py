"""0.2.0 lane A: `cairn use` and `cairn whoami` warn when a CAIRN_* env var wins over the
config file. HOME and the config are temp folders (nothing touches a real config)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from cairn import cli

URL = "http://testserver"


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("XDG_CACHE_HOME", str(h / ".cache"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(h / ".config"))
    monkeypatch.setenv("CAIRN_CONFIG", str(h / ".config" / "cairn" / "config.toml"))
    monkeypatch.setenv("CAIRN_NO_KEYRING", "1")
    for var in ("CAIRN_URL", "CAIRN_TOKEN", "CAIRN_PROJECT", "CAIRN_SESSION", "CAIRN_AGENT"):
        monkeypatch.delenv(var, raising=False)
    return h


@pytest.fixture
def runner(app, home, monkeypatch):
    clients: list[TestClient] = []

    def factory(base_url: str, headers: dict[str, str]) -> TestClient:
        c = TestClient(app, base_url=base_url, headers=headers)
        clients.append(c)
        return c

    monkeypatch.setattr(cli, "CLIENT_FACTORY", factory)
    yield CliRunner()
    for c in clients:
        c.close()


@pytest.fixture
def lab(runner, make_user, make_project, make_user_token):
    ann = make_user("ann@example.org", "Ann")
    make_project(ann, slug="lab", name="Lab")
    make_project(ann, slug="other", name="Other")
    tok = make_user_token(ann)
    res = runner.invoke(cli.app, ["login", "--url", URL, "--token", tok.token, "--project", "lab"])
    assert res.exit_code == 0, res.output
    return tok


def test_use_without_env_has_no_warning(runner, lab) -> None:
    res = runner.invoke(cli.app, ["use", "other"])
    assert res.exit_code == 0, res.output
    assert "Using project Other (other)." in res.output
    assert "Warning" not in res.output


def test_use_warns_when_cairn_project_differs(runner, lab, monkeypatch) -> None:
    monkeypatch.setenv("CAIRN_PROJECT", "lab")
    res = runner.invoke(cli.app, ["use", "other"])
    assert res.exit_code == 0, res.output
    assert "$CAIRN_PROJECT is set to 'lab' (config: other)" in res.output
    assert "unset CAIRN_PROJECT" in res.output
    # the same value: no warning
    res = runner.invoke(cli.app, ["use", "lab"])
    assert "Warning" not in res.output


def test_whoami_shows_env_source_and_token_warning(runner, lab, monkeypatch, make_user) -> None:
    monkeypatch.setenv("CAIRN_PROJECT", "other")
    res = runner.invoke(cli.app, ["whoami"])
    assert res.exit_code == 0, res.output
    assert "project: other (from $CAIRN_PROJECT)" in res.output
    assert "$CAIRN_PROJECT is set to 'other' (config: lab)" in res.output
    monkeypatch.delenv("CAIRN_PROJECT")
    monkeypatch.setenv("CAIRN_TOKEN", lab.token + "x")
    warnings = cli.env_override_warnings()
    assert len(warnings) == 1 and "$CAIRN_TOKEN is set to (a different token)" in warnings[0]
    assert lab.token not in warnings[0]  # never print a token


def test_help_texts_name_the_place_and_the_env_rule(runner, home) -> None:
    login = runner.invoke(cli.app, ["login", "--help"])
    assert "Agents & tokens" in login.output and "New personal token" in login.output
    use = runner.invoke(cli.app, ["use", "--help"])
    assert "CAIRN_PROJECT" in use.output
