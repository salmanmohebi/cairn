"""Module A (data): locations, datasets, pointers and annotations."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from cairn.events import verify_chain
from cairn.models import Event, Run
from cairn.models.core import Link


@pytest.fixture
def setup(db, make_user, make_project, add_member):
    ana = make_user("ana@example.org", "Ana")
    ed = make_user("ed@example.org", "Ed")
    vic = make_user("vic@example.org", "Vic")
    sam = make_user("sam@example.org", "Sam")
    priv = make_project(ana, "private", slug="priv")
    pub = make_project(ana, "public", slug="pub")
    for p in (priv, pub):
        add_member(p, ed, "editor")
        add_member(p, vic, "viewer")
    return {"ana": ana, "ed": ed, "vic": vic, "sam": sam, "priv": priv, "pub": pub}


def _events(db, project, kind):
    db.rollback()  # end the read snapshot so we see the API writes
    return list(db.scalars(select(Event).where(Event.project_id == project.id, Event.kind == kind)))


# --------------------------------------------------------------------------- locations


def test_locations_crud(client, login, setup, db):
    login(client, setup["ana"])
    base = "/api/projects/priv/locations"
    r = client.post(
        base,
        json={
            "name": "cluster-store",
            "kind": "hpc",
            "root": "/store/demo",
            "env_var": "DEMO_DATA_ROOT",
            "access_note": "needs the demo group",
        },
    )
    assert r.status_code == 201, r.text
    loc = r.json()
    assert loc["pointer_count"] == 0
    assert loc["created_by"]["user"]["name"] == "Ana"
    # duplicate name
    assert client.post(base, json={"name": "cluster-store"}).status_code == 409
    # get by name or id
    assert client.get(f"{base}/cluster-store").json()["id"] == loc["id"]
    assert client.get(f"{base}/{loc['id']}").json()["root"] == "/store/demo"
    r = client.patch(f"{base}/{loc['id']}", json={"access_note": "ask Ana for access"})
    assert r.status_code == 200 and r.json()["access_note"] == "ask Ana for access"
    items = client.get(base, params={"q": "cluster"}).json()
    assert items["total"] == 1
    assert client.get(base, params={"kind": "s3"}).json()["total"] == 0
    # search index
    hits = client.get("/api/projects/priv/search", params={"q": "cluster"}).json()["items"]
    assert any(h["type"] == "location" for h in hits)
    assert _events(db, setup["priv"], "location.created")
    assert _events(db, setup["priv"], "location.updated")
    # delete keeps pointers, clears their location
    ds = client.post("/api/projects/priv/datasets", json={"name": "Snow maps"}).json()
    p = client.post(
        "/api/projects/priv/pointers",
        json={
            "owner_type": "dataset",
            "owner_id": ds["id"],
            "location_id": "cluster-store",
            "path": "snow/v1.zarr",
            "kind": "zarr",
        },
    ).json()
    assert p["full_path"] == "/store/demo/snow/v1.zarr"
    assert client.get(base).json()["items"][0]["pointer_count"] == 1
    assert client.delete(f"{base}/{loc['id']}").status_code == 204
    p2 = client.get(f"/api/projects/priv/pointers/{p['id']}").json()
    assert p2["location_id"] is None and p2["full_path"] == "snow/v1.zarr"
    assert client.get(f"{base}/{loc['id']}").status_code == 404
    assert _events(db, setup["priv"], "location.deleted")


# --------------------------------------------------------------------------- datasets


def test_dataset_crud_card_and_counts(client, login, setup, db):
    login(client, setup["ed"])
    base = "/api/projects/priv/datasets"
    card = {
        "summary": "Daily snow cover maps.",
        "variables": [{"name": "snow_frac", "units": "1", "description": "snow fraction"}],
        "temporal_coverage": {"start": "2001-01-01", "end": "2020-12-31"},
        "spatial_coverage": {"bbox": [5.9, 45.8, 10.5, 47.8], "crs": "EPSG:4326"},
        "resolution": {"spatial": "1 km", "temporal": "daily"},
        "known_limitations": "Cloud gaps in winter.",
        "custom_field": "kept",
    }
    r = client.post(
        base,
        json={
            "name": "Alpine Snow Maps",
            "description": "Fictional demo data",
            "role": "target",
            "license": "CC-BY-4.0",
            "card": card,
        },
    )
    assert r.status_code == 201, r.text
    ds = r.json()
    assert ds["slug"] == "alpine-snow-maps"
    assert ds["card"]["variables"][0]["name"] == "snow_frac"
    assert ds["card"]["custom_field"] == "kept"
    assert ds["created_by"]["user"]["name"] == "Ed"
    # second dataset with same name gets a new slug; explicit duplicate slug is a 409
    assert client.post(base, json={"name": "Alpine Snow Maps"}).json()["slug"] == (
        "alpine-snow-maps-2"
    )
    assert client.post(base, json={"name": "X", "slug": "alpine-snow-maps"}).status_code == 409
    # get by slug and id
    assert client.get(f"{base}/alpine-snow-maps").json()["id"] == ds["id"]
    # card edit
    r = client.patch(
        f"{base}/{ds['id']}", json={"card": {**card, "resolution": {"spatial": "500 m"}}}
    )
    assert r.status_code == 200 and r.json()["card"]["resolution"] == {"spatial": "500 m"}
    assert _events(db, setup["priv"], "dataset.card_edited")
    # deprecate
    r = client.patch(f"{base}/alpine-snow-maps", json={"status": "deprecated"})
    assert r.json()["status"] == "deprecated"
    ev = _events(db, setup["priv"], "dataset.deprecated")
    assert ev and ev[0].stage == "data"
    # no-op patch records nothing
    n = len(_events(db, setup["priv"], "dataset.updated"))
    client.patch(f"{base}/{ds['id']}", json={"status": "deprecated"})
    assert len(_events(db, setup["priv"], "dataset.updated")) == n
    # filters
    assert client.get(base, params={"role": "target"}).json()["total"] == 1
    assert client.get(base, params={"status": "active"}).json()["total"] == 1
    assert client.get(base, params={"q": "fictional"}).json()["total"] == 1
    # search index uses card text
    hits = client.get("/api/projects/priv/search", params={"q": "cloud gaps"}).json()["items"]
    assert [h["id"] for h in hits if h["type"] == "dataset"] == [ds["id"]]
    # counts
    client.post(
        "/api/projects/priv/pointers/bulk",
        json={"owner_type": "dataset", "owner_id": ds["id"], "lines": "a.nc netcdf\nb.nc netcdf"},
    )
    client.post(
        "/api/projects/priv/issues",
        json={"title": "Wrong units", "affects": [{"type": "dataset", "id": ds["slug"]}]},
    )
    got = client.get(f"{base}/{ds['id']}").json()
    assert got["pointer_count"] == 2
    assert got["pointer_status"] == {"unknown": 2}
    assert got["open_issue_count"] == 1
    # entity resolver gives the right URL
    info = client.get(f"/api/projects/priv/entities/dataset/{ds['slug']}").json()
    assert info["url"] == f"/p/priv/datasets/{ds['id']}"


def test_dataset_delete_removes_pointers_and_annotations(client, login, setup, db):
    login(client, setup["ana"])
    ds = client.post("/api/projects/priv/datasets", json={"name": "Temp"}).json()
    p = client.post(
        "/api/projects/priv/pointers",
        json={
            "owner_type": "dataset",
            "owner_id": ds["id"],
            "path": "x.parquet",
            "kind": "parquet",
        },
    ).json()
    client.post(
        "/api/projects/priv/annotations",
        json={"target_type": "pointer", "target_id": p["id"], "selector": {"column": "pp"}},
    )
    assert client.delete(f"/api/projects/priv/datasets/{ds['id']}").status_code == 204
    assert client.get(f"/api/projects/priv/datasets/{ds['id']}").status_code == 404
    assert client.get(f"/api/projects/priv/pointers/{p['id']}").status_code == 404
    assert client.get("/api/projects/priv/annotations").json()["total"] == 0
    hits = client.get("/api/projects/priv/search", params={"q": "temp"}).json()["items"]
    assert not [h for h in hits if h["type"] == "dataset"]
    assert _events(db, setup["priv"], "dataset.deleted")
    assert verify_chain(db, setup["priv"].id)["ok"]


# --------------------------------------------------------------------------- pointers


def test_pointers_crud_and_filters(client, login, setup, db):
    login(client, setup["ana"])
    base = "/api/projects/priv/pointers"
    loc = client.post(
        "/api/projects/priv/locations", json={"name": "bucket", "kind": "s3", "root": "s3://demo/"}
    ).json()
    ds = client.post("/api/projects/priv/datasets", json={"name": "Inputs"}).json()
    r = client.post(
        base,
        json={
            "owner_type": "dataset",
            "owner_id": ds["slug"],
            "location_id": loc["id"],
            "path": "./raw/2020.parquet",
            "kind": "parquet",
            "size_bytes": 1234,
            "meta": {"columns": ["a", "b"]},
        },
    )
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["owner_id"] == ds["id"]
    assert p["full_path"] == "s3://demo/raw/2020.parquet"
    assert p["location"]["name"] == "bucket"
    assert p["status"] == "unknown" and p["last_checked_at"] is None
    # bad owner, bad location, bad owner type
    assert (
        client.post(
            base, json={"owner_type": "dataset", "owner_id": "nope", "path": "x"}
        ).status_code
        == 404
    )
    assert (
        client.post(
            base,
            json={"owner_type": "dataset", "owner_id": ds["id"], "path": "x", "location_id": "zz"},
        ).status_code
        == 404
    )
    assert (
        client.post(base, json={"owner_type": "issue", "owner_id": "1", "path": "x"}).status_code
        == 422
    )
    # status change sets last_checked_at and records a status event
    r = client.patch(f"{base}/{p['id']}", json={"status": "missing"})
    assert r.json()["status"] == "missing" and r.json()["last_checked_at"]
    assert _events(db, setup["priv"], "pointer.status_changed")
    # filters
    assert (
        client.get(base, params={"owner_type": "dataset", "owner_id": ds["slug"]}).json()["total"]
        == 1
    )
    assert client.get(base, params={"status": "ok"}).json()["total"] == 0
    assert client.get(base, params={"location_id": "bucket"}).json()["total"] == 1
    assert client.get(base, params={"q": "2020"}).json()["total"] == 1
    # pointers on a run
    run = Run(project_id=setup["priv"].id, name="baseline", created_by_user_id=setup["ana"].id)
    db.add(run)
    db.commit()
    r = client.post(base, json={"owner_type": "run", "owner_id": run.id, "path": "/out/ckpt.pt"})
    assert r.status_code == 201 and r.json()["full_path"] == "/out/ckpt.pt"
    info = client.get(f"/api/projects/priv/entities/pointer/{r.json()['id']}").json()
    assert info["url"] == f"/p/priv/runs/{run.id}?tab=pointers"
    # delete
    assert client.delete(f"{base}/{p['id']}").status_code == 204
    assert client.get(f"{base}/{p['id']}").status_code == 404
    assert _events(db, setup["priv"], "pointer.removed")


def test_pointer_bulk_add(client, login, setup, db):
    login(client, setup["ed"])
    ds = client.post("/api/projects/priv/datasets", json={"name": "Bulk"}).json()
    client.post("/api/projects/priv/locations", json={"name": "share", "root": "/mnt/share"})
    lines = "\n".join(
        [
            "# a comment",
            "",
            "era/2001.nc netcdf",
            "era/2002.nc [netcdf]",
            "tiles/",
            "maps/dem.tif geotiff",
            "a file with spaces.txt",
            "bad/kind.x [weird]",
            "era/2001.nc netcdf",  # duplicate in the paste
        ]
    )
    r = client.post(
        "/api/projects/priv/pointers/bulk",
        json={
            "owner_type": "dataset",
            "owner_id": ds["id"],
            "location_id": "share",
            "lines": lines,
            "default_kind": "dir",
        },
    )
    assert r.status_code == 201, r.text
    out = r.json()
    got = {p["path"]: p["kind"] for p in out["created"]}
    assert got == {
        "era/2001.nc": "netcdf",
        "era/2002.nc": "netcdf",
        "tiles/": "dir",
        "maps/dem.tif": "geotiff",
        "a file with spaces.txt": "dir",
    }
    assert out["skipped"] == ["era/2001.nc"]
    assert len(out["errors"]) == 1 and out["errors"][0]["line"] == 8
    assert out["created"][0]["full_path"].startswith("/mnt/share/")
    # re-paste is idempotent
    out2 = client.post(
        "/api/projects/priv/pointers/bulk",
        json={
            "owner_type": "dataset",
            "owner_id": ds["id"],
            "location_id": "share",
            "lines": lines,
        },
    ).json()
    assert out2["created"] == [] and len(out2["skipped"]) == 6
    ev = _events(db, setup["priv"], "pointer.bulk_added")
    assert len(ev) == 1 and ev[0].payload["count"] == 5 and ev[0].entity_type == "dataset"
    # every pointer is searchable
    hits = client.get("/api/projects/priv/search", params={"q": "dem"}).json()["items"]
    assert any(h["type"] == "pointer" for h in hits)


def test_pointer_check_report(client, login, setup, db, make_agent_token, anon_client):
    login(client, setup["ana"])
    ds = client.post("/api/projects/priv/datasets", json={"name": "Checked"}).json()
    created = client.post(
        "/api/projects/priv/pointers/bulk",
        json={"owner_type": "dataset", "owner_id": ds["id"], "lines": "a\nb\nc"},
    ).json()["created"]
    ids = [p["id"] for p in created]
    h = make_agent_token(setup["ana"])
    r = anon_client.post(
        "/api/projects/priv/pointers/check",
        headers=h,
        json={
            "results": [
                {"id": ids[0], "status": "ok", "size_bytes": 10, "meta": {"shape": [2, 3]}},
                {"id": ids[1], "status": "missing"},
                {"id": "nope", "status": "ok"},
            ]
        },
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 2, "changed": 2, "unknown_ids": ["nope"], "stale_ids": []}
    p0 = client.get(f"/api/projects/priv/pointers/{ids[0]}").json()
    assert p0["status"] == "ok" and p0["size_bytes"] == 10 and p0["meta"] == {"shape": [2, 3]}
    assert p0["last_checked_at"]
    summary = _events(db, setup["priv"], "pointer.checked")
    assert summary and summary[0].actor_agent_id == h.agent_id
    assert len(_events(db, setup["priv"], "pointer.status_changed")) == 2
    ds2 = client.get(f"/api/projects/priv/datasets/{ds['id']}").json()
    assert ds2["pointer_status"] == {"ok": 1, "missing": 1, "unknown": 1}


def test_stale_check_report_does_not_overwrite_newer_check(client, login, setup, db):
    """Regression: an old offline report sent again after a newer check is skipped."""
    login(client, setup["ana"])
    ds = client.post("/api/projects/priv/datasets", json={"name": "Late"}).json()
    created = client.post(
        "/api/projects/priv/pointers/bulk",
        json={"owner_type": "dataset", "owner_id": ds["id"], "lines": "ckpt\nraw/*.nc"},
    ).json()["created"]
    ckpt, raw = (p["id"] for p in created)
    old_report = {
        "results": [
            {"id": ckpt, "status": "missing", "checked_at": "2026-11-18T11:45:07Z"},
            {"id": raw, "status": "ok", "size_bytes": 3000, "checked_at": "2026-11-18T11:45:07Z"},
        ]
    }
    r = client.post("/api/projects/priv/pointers/check", json=old_report)
    assert r.json()["updated"] == 2
    newer = {
        "results": [
            {"id": ckpt, "status": "ok", "checked_at": "2026-11-18T12:00:00Z"},
            {
                "id": raw,
                "status": "changed",
                "size_bytes": 3500,
                "checked_at": "2026-11-18T12:00:00Z",
            },
        ]
    }
    assert client.post("/api/projects/priv/pointers/check", json=newer).json()["changed"] == 2
    n_events = len(_events(db, setup["priv"], "pointer.status_changed"))

    r = client.post("/api/projects/priv/pointers/check", json=old_report)
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 0, "changed": 0, "unknown_ids": [], "stale_ids": [ckpt, raw]}
    p_ckpt = client.get(f"/api/projects/priv/pointers/{ckpt}").json()
    p_raw = client.get(f"/api/projects/priv/pointers/{raw}").json()
    assert p_ckpt["status"] == "ok"
    assert p_raw["status"] == "changed" and p_raw["size_bytes"] == 3500
    assert p_raw["last_checked_at"].startswith("2026-11-18T12:00:00")
    db.rollback()
    assert len(_events(db, setup["priv"], "pointer.status_changed")) == n_events
    assert len(_events(db, setup["priv"], "pointer.checked")) == 2  # no event for the stale one

    # a result without checked_at counts as "now" and is applied
    r = client.post(
        "/api/projects/priv/pointers/check", json={"results": [{"id": ckpt, "status": "missing"}]}
    )
    assert r.json()["updated"] == 1


# --------------------------------------------------------------------------- annotations


def test_annotations(client, login, setup, db):
    login(client, setup["ana"])
    base = "/api/projects/priv/annotations"
    ds = client.post("/api/projects/priv/datasets", json={"name": "Stations"}).json()
    p = client.post(
        "/api/projects/priv/pointers",
        json={"owner_type": "dataset", "owner_id": ds["id"], "path": "st.parquet"},
    ).json()
    r = client.post(
        base,
        json={
            "target_type": "dataset",
            "target_id": ds["slug"],
            "selector": {"samples": ["st-01", "st-07"]},
            "label": "Broken sensors",
            "body": "These stations report zeros after **2019**.",
        },
    )
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["target_id"] == ds["id"] and a["target"]["title"] == "Stations"
    r = client.post(
        base,
        json={
            "target_type": "pointer",
            "target_id": p["id"],
            "selector": {"region": {"bbox": [6, 46, 7, 47]}, "time": ["2019-01-01", "2019-03-01"]},
            "label": "Snow gap",
        },
    )
    assert r.status_code == 201, r.text
    client.post(
        base,
        json={"target_type": "pointer", "target_id": p["id"], "selector": {"column": "pp"}},
    )
    # validation
    bad = [
        {"region": {"bbox": [1, 2, 3]}},
        {"region": {"bbox": [7, 46, 6, 47]}},
        {"time": ["2020-01-01"]},
        {"time": ["2021-01-01", "2020-01-01"]},
        {"samples": "st-01"},
        {"column": 3},
    ]
    for sel in bad:
        r = client.post(
            base, json={"target_type": "dataset", "target_id": ds["id"], "selector": sel}
        )
        assert r.status_code == 422, sel
    assert (
        client.post(
            base, json={"target_type": "issue", "target_id": "1", "selector": {}}
        ).status_code
        == 422
    )
    assert (
        client.post(
            base, json={"target_type": "run", "target_id": "zzz", "selector": {}}
        ).status_code
        == 404
    )
    # list
    only_ds = client.get(base, params={"target_type": "dataset", "target_id": ds["id"]}).json()
    assert only_ds["total"] == 1
    with_ptrs = client.get(
        base, params={"target_type": "dataset", "target_id": ds["id"], "include_pointers": True}
    ).json()
    assert with_ptrs["total"] == 3
    assert client.get(f"/api/projects/priv/datasets/{ds['id']}").json()["annotation_count"] == 1
    # patch + delete
    r = client.patch(
        f"{base}/{a['id']}",
        json={"label": "Broken sensors (2)", "selector": {"samples": ["st-01"]}},
    )
    assert r.json()["selector"] == {"samples": ["st-01"]}
    assert client.patch(f"{base}/{a['id']}", json={"selector": {"samples": 5}}).status_code == 422
    info = client.get(f"/api/projects/priv/entities/annotation/{a['id']}").json()
    assert info["url"] == f"/p/priv/datasets/{ds['id']}?tab=annotations"
    assert client.delete(f"{base}/{a['id']}").status_code == 204
    assert client.get(f"{base}/{a['id']}").status_code == 404
    kinds = {e.kind for e in db.scalars(select(Event).where(Event.entity_type == "annotation"))}
    assert kinds == {"annotation.added", "annotation.updated", "annotation.removed"}


# --------------------------------------------------------------------------- permissions


def test_permissions_private_project(
    client, new_client, anon_client, login, setup, make_agent_token
):
    login(client, setup["ana"])
    ds = client.post("/api/projects/priv/datasets", json={"name": "Secret"}).json()
    loc = client.post("/api/projects/priv/locations", json={"name": "vault"}).json()
    paths = [
        "/api/projects/priv/datasets",
        f"/api/projects/priv/datasets/{ds['id']}",
        "/api/projects/priv/locations",
        f"/api/projects/priv/locations/{loc['id']}",
        "/api/projects/priv/pointers",
        "/api/projects/priv/issues",
        "/api/projects/priv/annotations",
    ]
    stranger = login(new_client(), setup["sam"])
    for path in paths:
        assert anon_client.get(path).status_code == 404, path
        assert stranger.get(path).status_code == 404, path
    assert anon_client.post("/api/projects/priv/datasets", json={"name": "x"}).status_code == 404
    assert stranger.post("/api/projects/priv/datasets", json={"name": "x"}).status_code == 404
    # viewer can read but not write
    viewer = login(new_client(), setup["vic"])
    assert viewer.get(paths[0]).json()["total"] == 1
    assert viewer.post("/api/projects/priv/datasets", json={"name": "x"}).status_code == 403
    assert (
        viewer.patch(f"/api/projects/priv/datasets/{ds['id']}", json={"name": "y"}).status_code
        == 403
    )
    assert viewer.delete(f"/api/projects/priv/locations/{loc['id']}").status_code == 403
    assert (
        viewer.post(
            "/api/projects/priv/pointers/bulk",
            json={"owner_type": "dataset", "owner_id": ds["id"], "lines": "a"},
        ).status_code
        == 403
    )
    # read-only token cannot write
    ro = make_agent_token(setup["ana"], scopes=("read",), agent_name="reader")
    assert anon_client.get(paths[0], headers=ro).status_code == 200
    assert anon_client.post(paths[0], headers=ro, json={"name": "x"}).status_code == 403


def test_public_project_readable_anonymously(client, anon_client, login, setup):
    login(client, setup["ana"])
    ds = client.post("/api/projects/pub/datasets", json={"name": "Open data"}).json()
    client.post(
        "/api/projects/pub/pointers",
        json={
            "owner_type": "dataset",
            "owner_id": ds["id"],
            "path": "https://example.org/x.csv",
            "kind": "url",
        },
    )
    client.post("/api/projects/pub/locations", json={"name": "web", "kind": "http"})
    assert anon_client.get("/api/projects/pub/datasets").json()["total"] == 1
    assert anon_client.get(f"/api/projects/pub/datasets/{ds['slug']}").status_code == 200
    assert anon_client.get("/api/projects/pub/pointers").json()["total"] == 1
    assert anon_client.get("/api/projects/pub/locations").json()["total"] == 1
    assert anon_client.post("/api/projects/pub/datasets", json={"name": "x"}).status_code == 401
    assert (
        anon_client.patch(f"/api/projects/pub/datasets/{ds['id']}", json={"name": "x"}).status_code
        == 401
    )


def test_agent_actor_recorded(anon_client, setup, make_agent_token, db):
    h = make_agent_token(setup["ed"])
    r = anon_client.post("/api/projects/priv/datasets", headers=h, json={"name": "From agent"})
    assert r.status_code == 201, r.text
    assert r.json()["created_by"]["agent"]["name"] == "claude-code"
    assert r.json()["created_by"]["user"]["name"] == "Ed"
    ev = _events(db, setup["priv"], "dataset.created")[0]
    assert ev.actor_agent_id == h.agent_id and ev.actor_user_id == setup["ed"].id
    r = anon_client.post(
        "/api/projects/priv/annotations",
        headers=h,
        json={"target_type": "dataset", "target_id": r.json()["id"], "selector": {"column": "t2m"}},
    )
    assert r.json()["created_by"]["agent"]["id"] == h.agent_id


def test_links_are_cleaned_on_delete(client, login, setup, db):
    login(client, setup["ana"])
    a = client.post("/api/projects/priv/datasets", json={"name": "A"}).json()
    b = client.post("/api/projects/priv/datasets", json={"name": "B"}).json()
    client.post(
        "/api/projects/priv/links",
        json={
            "src_type": "dataset",
            "src_id": b["id"],
            "rel": "derived_from",
            "dst_type": "dataset",
            "dst_id": a["id"],
        },
    )
    client.delete(f"/api/projects/priv/datasets/{a['id']}")
    db.rollback()  # end the read snapshot so we see the API writes
    assert db.scalar(select(Link).where(Link.dst_id == a["id"])) is None
