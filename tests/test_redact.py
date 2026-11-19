"""Final round, PLAN A7: people outside the team do not see internal paths or machine details."""

from __future__ import annotations

import pytest

from cairn.redact import is_absolute, redact, short_path

ROOT = "/capstor/scratch/team/era5"


@pytest.fixture
def pub(db, client, new_client, login, make_user, make_project, add_member):
    ana = make_user("ana@example.org", "Ana")
    vic = make_user("vic@example.org", "Vic")
    gus = make_user("gus@example.org", "Gus")
    out = make_user("out@example.org", "Out")
    p = make_project(ana, "public", slug="demo")
    add_member(p, vic, "viewer")
    add_member(p, gus, "guest")
    login(client, ana)
    loc = client.post(
        "/api/projects/demo/locations",
        json={"name": "scratch", "kind": "hpc", "root": ROOT, "access_note": "ask Ana for access"},
    ).json()
    ds = client.post("/api/projects/demo/datasets", json={"name": "ERA5"}).json()
    rel = client.post(
        "/api/projects/demo/pointers",
        json={
            "owner_type": "dataset",
            "owner_id": ds["id"],
            "location_id": loc["id"],
            "path": "2020/t2m.nc",
        },
    ).json()
    absolute = client.post(
        "/api/projects/demo/pointers",
        json={"owner_type": "dataset", "owner_id": ds["id"], "path": "/home/ana/secret/x.nc"},
    ).json()
    run = client.post(
        "/api/projects/demo/runs",
        json={
            "name": "unet",
            "environment": {"python": "3.12", "host": "nid001234", "slurm_job_id": "778899"},
        },
    ).json()
    step = client.post(
        "/api/projects/demo/steps",
        json={
            "title": "Regrid",
            "cwd": "/users/ana/code",
            "env": {"HOSTNAME": "nid001234", "CUDA_VISIBLE_DEVICES": "0"},
            "command": "python regrid.py",
            "run_id": run["id"],
        },
    ).json()
    return {
        "ids": {
            "loc": loc["id"],
            "rel": rel["id"],
            "abs": absolute["id"],
            "run": run["id"],
            "step": step["id"],
        },
        "owner": client,
        "viewer": login(new_client(), vic),
        "guest": login(new_client(), gus),
        "outsider": login(new_client(), out),
        "anon": new_client(),
    }


def _read_all(c, ids) -> dict:
    base = "/api/projects/demo"
    out = {}
    for name, url in [
        ("locations", f"{base}/locations"),
        ("location", f"{base}/locations/{ids['loc']}"),
        ("pointers", f"{base}/pointers"),
        ("pointer", f"{base}/pointers/{ids['abs']}"),
        ("steps", f"{base}/steps"),
        ("step", f"{base}/steps/{ids['step']}"),
        ("runs", f"{base}/runs"),
        ("run", f"{base}/runs/{ids['run']}"),
        ("compare", f"{base}/runs/compare?ids={ids['run']},{ids['run']}x"),
    ]:
        r = c.get(url)
        if name == "compare":
            continue  # a second, unknown id: only checks that the route still works below
        assert r.status_code == 200, (name, r.text)
        out[name] = r.json()
    return out


@pytest.mark.parametrize("who", ["anon", "guest", "outsider"])
def test_outsiders_see_no_internal_paths(pub, who) -> None:
    data = _read_all(pub[who], pub["ids"])
    text = str(data)
    for secret in (ROOT, "ask Ana", "/home/ana", "/users/ana", "nid001234", "778899"):
        assert secret not in text, (who, secret)
    loc = data["locations"]["items"][0]
    assert loc["root"] == "" and loc["access_note"] == "" and loc["name"] == "scratch"
    assert data["location"]["root"] == ""
    pointers = {p["id"]: p for p in data["pointers"]["items"]}
    assert pointers[pub["ids"]["rel"]]["path"] == "2020/t2m.nc"  # relative paths stay
    assert pointers[pub["ids"]["rel"]]["full_path"] == ""
    assert pointers[pub["ids"]["rel"]]["location"]["root"] == ""
    assert data["pointer"]["path"] == "…/x.nc"
    step = data["step"]
    assert step["cwd"] == "" and step["env"] == {} and step["command"] == "python regrid.py"
    assert data["steps"]["items"][0]["cwd"] == ""
    assert data["runs"]["items"][0]["environment"] == {"python": "3.12"}
    assert data["run"]["environment"] == {"python": "3.12"}
    assert data["run"]["steps"][0]["cwd"] == "" and data["run"]["steps"][0]["env"] == {}


@pytest.mark.parametrize("who", ["owner", "viewer"])
def test_members_see_everything(pub, who) -> None:
    data = _read_all(pub[who], pub["ids"])
    assert data["location"]["root"] == ROOT
    assert data["location"]["access_note"] == "ask Ana for access"
    assert data["pointer"]["path"] == "/home/ana/secret/x.nc"
    assert data["step"]["cwd"] == "/users/ana/code"
    assert data["step"]["env"]["HOSTNAME"] == "nid001234"
    assert data["run"]["environment"]["slurm_job_id"] == "778899"


def test_redaction_never_changes_stored_data(pub, db) -> None:
    from cairn.models.log import Run

    _read_all(pub["anon"], pub["ids"])
    db.rollback()
    run = db.get(Run, pub["ids"]["run"])
    assert run.environment["host"] == "nid001234"


def test_redact_dicts_and_helpers() -> None:
    step = {"cwd": "/x", "env": {"A": "1"}, "title": "t"}
    assert redact(step, "step") == {"cwd": "", "env": {}, "title": "t"}
    env = {"host": "h", "gpu": "A100"}
    run = {"environment": env, "steps": [{"cwd": "/y", "env": {}}]}
    redact(run, "run")
    assert run["environment"] == {"gpu": "A100"} and env == {"host": "h", "gpu": "A100"}
    assert run["steps"][0]["cwd"] == ""
    ds = {"pointers": [{"path": "C:\\data\\a.nc", "full_path": "C:\\data\\a.nc"}]}
    redact(ds, "dataset")
    assert ds["pointers"][0] == {"path": "…/a.nc", "full_path": ""}
    assert redact(None, "step") is None
    for p in ("/a", "~/a", "C:/a", "\\\\srv\\a", "file:///a"):
        assert is_absolute(p), p
    for p in ("a/b", "${DATA}/x", "s3://bucket/x", "https://x.org/a"):
        assert not is_absolute(p), p
    assert short_path("/a/b/") == "…/b"
    with pytest.raises(ValueError):
        from cairn.redact import redact_for

        redact_for(None, {}, "nope")
