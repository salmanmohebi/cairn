"""Release 0.2.0, lane B: export with history (cairn/export_bundle.py, GET export.zip?history=1,
`cairn export`). The main test restores the git bundle into an empty folder and compares the
history and the files with the project folder."""

from __future__ import annotations

import csv
import io
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from cairn.vault import engine

P = "/api/projects/lab"


def _git(*args: str, cwd: Path | None = None) -> str:
    out = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "HOME": str(cwd or ".")},
    )
    return out.stdout


@pytest.fixture
def lab(client, db, make_user, make_project, add_member, make_user_token):
    ann = make_user("ann@example.org", "Ann")
    bob = make_user("bob@example.org", "Bob")
    gus = make_user("gus@example.org", "Gus")
    vic = make_user("vic@example.org", "Vic")
    project = make_project(ann, slug="lab", name="Lab")
    add_member(project, bob, "editor")
    add_member(project, vic, "viewer")
    m = add_member(project, gus, "guest")
    m.scopes = ["results", "files"]
    db.commit()
    h = {k: make_user_token(u) for k, u in (("ann", ann), ("bob", bob), ("gus", gus), ("vic", vic))}

    def post(path: str, body: dict, who: str = "ann") -> dict:
        r = client.post(f"{P}{path}", json=body, headers=h[who])
        assert r.status_code == 201, r.text
        return r.json()

    post("/issues", {"title": "Bad masks"})
    post("/docs", {"title": "Plan", "body": "See [[issue:1]]."})
    r1 = post(
        "/runs",
        {
            "name": "unet-s1",
            "group": "unet",
            "config": {"lr": 0.001, "model": {"depth": 4}},
            "metrics": {"val_rmse": 0.17},
            "status": "done",
        },
    )
    post("/runs", {"name": "=cmd()", "group": "unet", "config": {"lr": 0.01}, "status": "done"})
    f = post("/findings", {"title": "U-Net beats the baseline"}, who="bob")
    client.post(
        f"{P}/findings/{f['id']}/evidence",
        json={"type": "run", "id": r1["id"]},
        headers=h["bob"],
    )
    post("/papers", {"title": "Deep snow", "authors": ["Ada Lovelace"], "year": 2024})
    return {"client": client, "h": h, "run": r1, "finding": f}


def _zip(r) -> zipfile.ZipFile:
    assert r.status_code == 200, r.text
    return zipfile.ZipFile(io.BytesIO(r.content))


def test_plain_export_is_unchanged(lab) -> None:
    z = _zip(lab["client"].get(f"{P}/export.zip", headers=lab["h"]["vic"]))
    names = z.namelist()
    assert "lab/project.md" in names
    assert not any(n.endswith(".bundle") or n.startswith("tables/") for n in names)
    assert "README.md" not in names and "papers.bib" not in names
    plan = z.read(next(n for n in names if n.endswith("docs/plan.md"))).decode()
    assert "|issue:1]]" in plan  # Obsidian links, as before
    assert z.testzip() is None


def test_guests_and_strangers_get_nothing(lab, anon_client) -> None:
    c, h = lab["client"], lab["h"]
    assert c.get(f"{P}/export.zip", params={"history": 1}, headers=h["gus"]).status_code == 403
    assert anon_client.get(f"{P}/export.zip", params={"history": 1}).status_code == 404


def test_history_export_has_tables_bib_readme(lab) -> None:
    r = lab["client"].get(f"{P}/export.zip", params={"history": 1}, headers=lab["h"]["vic"])
    assert r.headers["content-disposition"].endswith('lab-with-history.zip"')
    z = _zip(r)
    names = z.namelist()
    for n in ("README.md", "tables/runs.csv", "tables/results.csv", "papers.bib", "lab/project.md"):
        assert n in names, names
    # git is off in this test: no bundle, and the README says why
    assert "lab.bundle" not in names
    readme = z.read("README.md").decode()
    assert "No git history" in readme and "cairn vault import" in readme
    runs = list(csv.DictReader(io.StringIO(z.read("tables/runs.csv").decode())))
    assert [r["name"] for r in runs] == ["unet-s1", "'=cmd()"]  # formula-safe cells
    assert runs[0]["config.model.depth"] == "4" and runs[0]["metric.val_rmse"] == "0.17"
    assert runs[0]["url"].startswith("http://testserver/p/lab/")
    res = list(csv.DictReader(io.StringIO(z.read("tables/results.csv").decode())))
    assert len(res) == 1 and res[0]["title"] == "U-Net beats the baseline"
    assert res[0]["by"] == "Bob" and res[0]["trust"] == "Not checked"
    assert res[0]["evidence"] == f"run:{lab['run']['id']}"
    bib = z.read("papers.bib").decode()
    assert "@misc{" in bib and "Deep snow" in bib and "Lovelace" in bib


def test_history_export_restores_with_git(lab, vault_git, db) -> None:
    c, h = lab["client"], lab["h"]
    # a few more versions so the history has more than one commit
    c.post(f"{P}/ideas", json={"title": "Try a bigger model"}, headers=h["bob"])
    c.patch(f"{P}/docs/plan", json={"body": "See [[issue:1]] and more."}, headers=h["ann"])
    engine.flush_commits()
    pdir = engine.project_dir("lab")
    if not (pdir / ".git").is_dir():  # the folder was made before git was on: start it now
        from cairn.vault import gitops

        gitops.init(pdir)
        gitops.commit(pdir, "Start")
    c.post(f"{P}/ideas", json={"title": "One more idea"}, headers=h["bob"])
    engine.flush_commits()
    z = _zip(c.get(f"{P}/export.zip", params={"history": 1}, headers=h["ann"]))
    assert "lab.bundle" in z.namelist()
    assert z.getinfo("lab.bundle").compress_type == zipfile.ZIP_STORED
    tmp = Path(pytest.importorskip("tempfile").mkdtemp())
    try:
        (tmp / "lab.bundle").write_bytes(z.read("lab.bundle"))
        restored = tmp / "restored"
        _git("clone", "-q", str(tmp / "lab.bundle"), str(restored), cwd=tmp)
        # the same history
        theirs = _git("log", "--format=%H %an %s", "HEAD", cwd=restored)
        ours = _git("-C", str(pdir), "log", "--format=%H %an %s", "HEAD", cwd=tmp)
        assert theirs == ours and len(theirs.splitlines()) >= 2
        # the same files, byte for byte, as the folder's last commit
        tracked = _git("-C", str(pdir), "ls-files", cwd=tmp).splitlines()
        assert tracked
        restored_files = _git("ls-files", cwd=restored).splitlines()
        assert restored_files == tracked
        for rel in tracked:
            assert (restored / rel).read_bytes() == (pdir / rel).read_bytes(), rel
        assert "One more idea" in "".join(
            (restored / p).read_text() for p in tracked if p.startswith("ideas/")
        )
        readme = z.read("README.md").decode()
        assert "git clone lab.bundle lab" in readme
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_export_streams_in_chunks(lab, monkeypatch) -> None:
    """The .zip is sent while it is made: many chunks, none of them the whole file."""
    from cairn import export_bundle

    pdir = engine.project_dir("lab")
    big = pdir / "files" / "big.bin"
    big.parent.mkdir(parents=True, exist_ok=True)
    big.write_bytes(b"\0" * (3 * export_bundle.CHUNK + 17))
    sizes: list[int] = []
    with lab["client"].stream(
        "GET", f"{P}/export.zip", params={"history": 1}, headers=lab["h"]["ann"]
    ) as r:
        assert r.status_code == 200
        data = b""
        for chunk in r.iter_raw():
            sizes.append(len(chunk))
            data += chunk
    assert len(sizes) > 3 and max(sizes) < len(data)
    z = zipfile.ZipFile(io.BytesIO(data))
    assert z.read("lab/files/big.bin") == b"\0" * (3 * export_bundle.CHUNK + 17)
    assert z.testzip() is None


def test_project_called_tables_keeps_its_folder(client, make_user, make_project) -> None:
    ann = make_user("ann@example.org", "Ann")
    make_project(ann, slug="tables", name="Tables")
    client.post("/api/auth/login", json={"email": ann.email, "password": "password123"})
    client.post("/api/projects/tables/ideas", json={"title": "x"})
    z = _zip(client.get("/api/projects/tables/export.zip", params={"history": 1}))
    assert "tables-export/runs.csv" in z.namelist() and "tables/project.md" in z.namelist()


# --------------------------------------------------------------------------- CLI


@pytest.fixture
def cli_env(app, tmp_path: Path, monkeypatch):
    from cairn import cli

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("CAIRN_CONFIG", str(tmp_path / "cfg" / "config.toml"))
    monkeypatch.setenv("CAIRN_OUTBOX", str(tmp_path / "outbox"))
    for var in ("CAIRN_AGENT", "CAIRN_OFFLINE", "CAIRN_RUN_ID", "CAIRN_STEP", "CAIRN_SESSION"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CAIRN_URL", "http://testserver")
    monkeypatch.setenv("CAIRN_PROJECT", "lab")
    clients: list[TestClient] = []

    def factory(base_url: str, headers: dict[str, str]):
        c = TestClient(app, base_url=base_url, headers=headers)
        clients.append(c)
        return c

    monkeypatch.setattr(cli, "CLIENT_FACTORY", factory)
    yield monkeypatch
    for c in clients:
        c.close()


def _cli_app():
    import typer

    from cairn import cli_export

    app = typer.Typer()
    cli_export.register(app)

    @app.callback()
    def _root() -> None:
        pass

    return app


def test_cli_export(lab, cli_env, tmp_path: Path) -> None:
    cli_env.setenv("CAIRN_TOKEN", lab["h"]["vic"].token)
    out = tmp_path / "out" / "lab.zip"
    res = CliRunner().invoke(_cli_app(), ["export", "--history", "-o", str(out)])
    assert res.exit_code == 0, res.output
    assert "Saved" in res.output and "README.md" in res.output
    z = zipfile.ZipFile(out)
    assert "tables/runs.csv" in z.namelist()
    assert not list(out.parent.glob(".cairn-export-*"))  # no temp file left
    # without --history, into a folder: the default name
    res = CliRunner().invoke(_cli_app(), ["export", "-o", str(tmp_path / "out")])
    assert res.exit_code == 0, res.output
    assert "README.md" not in zipfile.ZipFile(tmp_path / "out" / "lab.zip").namelist()


def test_cli_export_guest_gets_a_clear_error(lab, cli_env, tmp_path: Path) -> None:
    cli_env.setenv("CAIRN_TOKEN", lab["h"]["gus"].token)
    out = tmp_path / "g.zip"
    res = CliRunner().invoke(_cli_app(), ["export", "--history", "-o", str(out)])
    assert res.exit_code == 1
    assert "403" in res.output and "Only project members" in res.output
    assert not out.exists() and not list(tmp_path.glob(".cairn-export-*"))
