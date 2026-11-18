from cairn import search
from cairn.models import Dataset


def test_index_and_search(db, make_user, make_project, actor_for):
    ana = make_user("ana@example.org")
    p1 = make_project(ana)
    p2 = make_project(ana)
    search.index_entity(
        db, p1.id, "dataset", "D1", "ERA5 hourly precipitation", "Reanalysis from ECMWF, 0.25 deg"
    )
    search.index_entity(
        db, p1.id, "doc", "X1", "Paper draft", "We downscale precipitation with a U-Net"
    )
    search.index_entity(db, p2.id, "dataset", "D2", "Other precipitation", "")
    db.commit()
    hits, total = search.search(db, p1.id, "precipitation")
    assert total == 2 and {h.entity_id for h in hits} == {"D1", "D2"} - {"D2"} | {"X1"}
    hits, _ = search.search(db, p1.id, "precip")  # prefix match
    assert len(hits) == 2
    hits, _ = search.search(db, p1.id, "ecmwf reanalysis")  # all words, any order
    assert [h.entity_id for h in hits] == ["D1"]
    hits, _ = search.search(db, p1.id, "precipitation", entity_types=["doc"])
    assert [h.entity_id for h in hits] == ["X1"]
    assert search.search(db, [p1.id, p2.id], "precipitation")[1] == 3
    # odd characters do not break FTS
    assert search.search(db, p1.id, 'AND OR "( * NEAR')[1] == 0
    assert search.search(db, p1.id, "")[1] == 0
    # re-index replaces, remove deletes
    search.index_entity(db, p1.id, "dataset", "D1", "ERA5 hourly temperature", "")
    assert search.search(db, p1.id, "ecmwf")[1] == 0
    search.remove_entity(db, "doc", "X1")
    assert search.search(db, p1.id, "precipitation")[1] == 0


def test_search_api(client, anon_client, db, make_user, make_project, actor_for, login):
    ana = make_user("ana@example.org")
    p = make_project(ana, "public", slug="pub")
    q = make_project(ana, "private", slug="priv")
    for proj in (p, q):
        d = Dataset(
            project_id=proj.id,
            name="Snow cover",
            slug="snow",
            description="MODIS snow",
            **actor_for(ana).creator_fields(),
        )
        db.add(d)
        db.flush()
        search.index_entity(db, proj.id, "dataset", d.id, d.name, d.description)
    search.index_entity(db, p.id, "dataset", "gone", "Snow ghost", "")  # stale row is skipped
    db.commit()
    r = anon_client.get("/api/projects/pub/search?q=snow").json()
    assert [h["title"] for h in r["items"]] == ["Snow cover"]
    assert r["items"][0]["url"].startswith("/p/pub/datasets/")
    assert anon_client.get("/api/projects/priv/search?q=snow").status_code == 404
    assert anon_client.get("/api/search?q=snow").json()["items"][0]["project_slug"] == "pub"
    login(client, ana)
    slugs = {h["project_slug"] for h in client.get("/api/search?q=modis").json()["items"]}
    assert slugs == {"pub", "priv"}
