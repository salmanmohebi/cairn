"""Checks of the deploy files (PLAN A1/A2): the image is pinned, runs as uid 10001 in production
mode with one worker and a health check; compose publishes on 127.0.0.1 only, forces migrations,
caps logs and has a backup service without network or secrets; Caddy hides tokens in logs;
.env.example holds only real deploy values; make check runs the dependency audits.

The real run (build, uid, healthy, backup + restore into a fresh volume) is deploy/smoke-test.sh
(`make docker-smoke`); it needs Docker, so it is not part of pytest."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
import yaml

from cairn.config import Settings

ROOT = Path(__file__).resolve().parents[1]


def _read(name: str) -> str:
    return (ROOT / name).read_text("utf-8")


def _compose(name: str) -> dict:
    # compose's "!reset"/"!override" tags are not used in these files; plain YAML is enough
    return yaml.safe_load(_read(name))


# --------------------------------------------------------------------------- Dockerfile


def test_dockerfile_pins_base_images_by_version_and_digest() -> None:
    froms = re.findall(r"^FROM\s+(\S+)", _read("Dockerfile"), flags=re.M)
    assert len(froms) >= 3
    for ref in froms:
        image, _, digest = ref.partition("@")
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", digest), ref
        tag = image.rsplit(":", 1)[1]
        assert re.match(r"\d+\.\d+\.\d+", tag), f"{ref}: use an exact version tag"
    pythons = {f for f in froms if f.startswith("python:")}
    assert len(pythons) == 1, "the build and runtime stages must use the same python image"


def test_dockerfile_runtime_is_safe() -> None:
    text = _read("Dockerfile")
    runtime = text[text.index("AS runtime") :]
    assert "--uid 10001" in runtime and "\nUSER cairn" in runtime
    assert "chown cairn:cairn /data" in runtime
    assert "apt-get install -y --no-install-recommends git" in runtime
    assert "safe.directory '/data/vault/*'" in runtime
    # uv is mounted in the build stage only, never copied into the image
    assert "COPY --from=uv" not in text and "UV_NO_CACHE=1" in text
    for env in (
        "CAIRN_ENV=production",
        "CAIRN_DB_INIT=migrate",
        "CAIRN_VAULT_DIR=/data/vault",
        "FORWARDED_ALLOW_IPS=172.30.0.0/24",
    ):
        assert env in runtime, env
    assert "HEALTHCHECK" in runtime and "/api/health" in runtime
    cmd = runtime[runtime.index("\nCMD") :]
    for flag in (
        '"--workers", "1"',
        '"--no-server-header"',
        '"--limit-concurrency", "200"',
        '"--timeout-graceful-shutdown", "10"',
        '"--proxy-headers"',
    ):
        assert flag in cmd, flag
    assert "*" not in cmd


def test_dockerignore_keeps_secrets_and_backups_out_of_the_build() -> None:
    lines = set(_read(".dockerignore").split())
    assert {".env", "/data", "/backups", "*.db"} <= lines


# --------------------------------------------------------------------------- compose


def test_compose_app_is_local_only_migrates_and_caps_logs() -> None:
    c = _compose("docker-compose.yml")
    app = c["services"]["cairn"]
    assert app["ports"] and all(p.startswith("127.0.0.1:") for p in app["ports"])
    assert app["environment"]["CAIRN_DB_INIT"] == "migrate"
    assert app["environment"]["CAIRN_VAULT_DIR"] == "/data/vault"
    assert app["init"] is True
    assert app["logging"] == {"driver": "local", "options": {"max-size": "10m", "max-file": "5"}}
    assert "cairn_net" in app["networks"]
    subnet = c["networks"]["cairn_net"]["ipam"]["config"][0]["subnet"]
    assert subnet == "172.30.0.0/24"
    assert f"FORWARDED_ALLOW_IPS={subnet}" in _read("Dockerfile")


def test_compose_backup_service_has_no_network_and_no_secrets() -> None:
    svc = _compose("docker-compose.yml")["services"]["backup"]
    assert svc["command"][:5] == ["python", "-m", "cairn.backup", "loop", "/backups"]
    assert svc["network_mode"] == "none"
    assert "env_file" not in svc
    assert "cairn-data:/data" in svc["volumes"] and "./backups:/backups" in svc["volumes"]
    assert svc["depends_on"]["cairn"]["condition"] == "service_healthy"
    assert svc["healthcheck"] == {"disable": True}
    assert svc["environment"]["CAIRN_DATABASE_URL"] == "sqlite:////data/cairn.db"


def test_caddy_overlay_and_caddyfile() -> None:
    c = _compose("deploy/docker-compose.caddy.yml")
    caddy = c["services"]["caddy"]
    assert re.fullmatch(r"caddy:\d+\.\d+\.\d+-alpine@sha256:[0-9a-f]{64}", caddy["image"])
    assert "./deploy/Caddyfile:/etc/caddy/Caddyfile:ro" in caddy["volumes"]
    assert caddy["networks"] == ["cairn_net"]
    text = _read("deploy/Caddyfile")
    assert "encode zstd gzip" in text
    assert 'header /assets/* Cache-Control "public, max-age=31536000, immutable"' in text
    assert "reverse_proxy cairn:8000" in text and "flush_interval -1" in text
    assert "trusted_proxies" not in text.replace("No trusted_proxies", "")


def _caddy_masks() -> list[tuple[re.Pattern[str], str]]:
    text = _read("deploy/Caddyfile")
    out = []
    for pattern, repl in re.findall(r'^\s*regexp "([^"]+)" "([^"]+)"', text, flags=re.M):
        out.append((re.compile(pattern), re.sub(r"\$\{(\d+)\}", r"\\\1", repl)))
    return out


@pytest.mark.parametrize(
    ("uri", "masked"),
    [
        ("/s/AbC123secret", "/s/REDACTED"),
        ("/s/AbC123secret/results/4?x=1", "/s/REDACTED/results/4?x=1"),
        ("/invite/tok_987", "/invite/REDACTED"),
        ("/api/share/tok_987/story", "/api/share/REDACTED/story"),
        ("/api/invites/tok_987/accept", "/api/invites/REDACTED/accept"),
        ("/register?invite=tok_987&next=/", "/register?invite=REDACTED&next=/"),
        ("/api/x?a=1&token=abc", "/api/x?a=1&token=REDACTED"),
        ("/api/projects/demo/steps", "/api/projects/demo/steps"),
        ("/settings/sharing", "/settings/sharing"),
    ],
)
def test_caddy_log_filter_hides_tokens(uri: str, masked: str) -> None:
    # Go RE2 and Python re agree on these patterns
    for pattern, repl in _caddy_masks():
        uri = pattern.sub(repl, uri)
    assert uri == masked


# --------------------------------------------------------------------------- .env.example

DEPLOY_KEYS = {"CAIRN_SECRET_KEY", "CAIRN_BASE_URL", "CAIRN_ADMIN_EMAIL", "CAIRN_DOMAIN"}
COMPOSE_ONLY = {"CAIRN_DOMAIN", "CAIRN_PORT", "CAIRN_BACKUP_KEEP", "CAIRN_BACKUP_EVERY_HOURS"}


def _env_lines() -> list[str]:
    return _read(".env.example").splitlines()


def test_env_example_sets_only_real_deploy_values() -> None:
    active = {}
    for line in _env_lines():
        if not line.strip() or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        assert sep and key == key.strip(), line
        # docker --env-file: no quotes, no inline comments
        assert not value.startswith(("'", '"')) and " #" not in value, line
        active[key] = value
    assert set(active) - DEPLOY_KEYS <= {k for k in active if k.startswith("CAIRN_SMTP_")}
    assert active["CAIRN_SECRET_KEY"] == ""  # never ship a usable key
    assert active["CAIRN_BASE_URL"].startswith("https://")
    for line in _env_lines():
        if "dev only" in line:
            assert line.startswith("#"), line


def test_env_example_names_only_real_settings() -> None:
    fields = {f"CAIRN_{name.upper()}" for name in Settings.model_fields}
    named = set(re.findall(r"\b(CAIRN_[A-Z0-9_]+)=", _read(".env.example")))
    assert named, "no settings found"
    assert named - fields - COMPOSE_ONLY == set()


def test_env_example_passes_the_production_check_once_a_key_is_set(monkeypatch) -> None:  # noqa: ANN001
    import cairn.app

    problems_of = getattr(cairn.app, "config_problems", None)
    if problems_of is None:
        pytest.skip("app.config_problems is not there yet")
    values = {}
    for line in _env_lines():
        if line and not line.startswith("#"):
            k, _, v = line.partition("=")
            values[k] = v
    for k in list(values):
        monkeypatch.setenv(k, values[k])
    # the image's own values
    monkeypatch.setenv("CAIRN_ENV", "production")
    monkeypatch.setenv("CAIRN_DB_INIT", "migrate")
    unset = Settings(_env_file=None)
    assert any("SECRET_KEY" in p for p in problems_of(unset))
    monkeypatch.setenv("CAIRN_SECRET_KEY", "k" * 20 + "Q9x2LmP4vR7tY1wZ0aB3cD6eF8gH")
    ready = Settings(_env_file=None)
    assert problems_of(ready) == []
    assert ready.signup_open is False  # invite only by default in production


# --------------------------------------------------------------------------- Makefile, CI


def test_make_check_runs_dependency_audits() -> None:
    text = _read("Makefile")
    assert re.search(r"^check: .*\baudit\b", text, flags=re.M)
    audit = text[text.index("\naudit:") :]
    assert "uv export --no-dev" in audit and "pip-audit" in audit
    assert "npm audit --prefix web --omit=dev" in audit


def test_dependabot_covers_uv_npm_and_docker() -> None:
    cfg = yaml.safe_load(_read(".github/dependabot.yml"))
    ecosystems = {u["package-ecosystem"] for u in cfg["updates"]}
    assert {"uv", "npm", "docker"} <= ecosystems


def test_smoke_script_is_valid_bash_and_only_removes_its_own_things() -> None:
    script = ROOT / "deploy" / "smoke-test.sh"
    assert script.stat().st_mode & 0o111
    subprocess.run(["bash", "-n", str(script)], check=True)
    text = script.read_text()
    assert "prune" not in text.replace("never prunes", "")
    assert 'docker volume rm "$v"' in text and 'docker rm -f "$c"' in text


def test_deploy_doc_covers_the_operator_rules() -> None:
    text = _read("docs/DEPLOY.md")
    for needle in (
        "manage add-user",
        "before Caddy",
        "one uvicorn worker",
        "password manager",
        "not next to the backups",
        "restic",
        "rsync",
        "Test one restore",
        "chown -R 10001:10001 /data",
        "iCloud Drive",
        "cairn.backup restore",
    ):
        assert needle in text, needle
