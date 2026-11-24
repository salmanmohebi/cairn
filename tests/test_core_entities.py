from datetime import date

from cairn import entities
from cairn.enums import ENTITY_TYPES
from cairn.models import Board, BoardNote, Dataset, Doc, Idea, Issue, Meeting, Post, Thread


def test_registry_covers_all_entity_types():
    assert set(entities.REGISTRY) == set(ENTITY_TYPES)


def test_resolve_keys_and_urls(client, db, make_user, make_project, actor_for, login):
    ana = make_user("ana@example.org")
    p = make_project(ana, slug="p1")
    c = actor_for(ana).creator_fields()
    ds = Dataset(project_id=p.id, name="ERA5", slug="era5", **c)
    issue = Issue(project_id=p.id, number=12, title="Bad units", **c)
    doc = Doc(project_id=p.id, title="Paper Draft", slug="paper-draft", **c)
    idea = Idea(project_id=p.id, number=3, title="Use snow depth too", **c)
    board = Board(project_id=p.id, title="What next?", **c)
    thread = Thread(project_id=p.id, number=5, title="Which loss?", **c)
    meeting = Meeting(project_id=p.id, date=date(2026, 3, 2), **c)
    db.add_all([ds, issue, doc, idea, board, thread, meeting])
    db.flush()
    note = BoardNote(project_id=p.id, board_id=board.id, text="Try a diffusion model", **c)
    post = Post(project_id=p.id, thread_id=thread.id, body="I think MSE is fine", **c)
    db.add_all([note, post])
    db.commit()

    assert entities.resolve(db, p, "dataset", "era5").url == f"/p/p1/datasets/{ds.id}"
    assert entities.resolve(db, p, "issue", "12").title == "#12 Bad units"
    assert entities.resolve(db, p, "doc", "paper draft").id == doc.id
    assert entities.resolve(db, p, "idea", "3").url == "/p/p1/ideas/3"
    assert entities.resolve(db, p, "thread", "5").url == "/p/p1/discussions/5"
    # a board has no page any more: its notes open the board's file (or the boards folder)
    assert entities.resolve(db, p, "note", note.id).url.startswith("/p/p1/files/boards")
    assert entities.resolve(db, p, "post", post.id).url == f"/p/p1/discussions/5#post-{post.id}"
    assert entities.resolve(db, p, "meeting", meeting.id).title == "Meeting 2026-03-02"
    assert entities.resolve(db, p, "project", p.id).url == "/p/p1"
    assert entities.resolve(db, p, "dataset", "nope") is None

    login(client, ana)
    r = client.get("/api/projects/p1/entities/issue/12").json()
    assert r["title"] == "#12 Bad units" and r["status"] == "open" and r["number"] == 12
    assert client.get("/api/projects/p1/entities/spaceship/1").status_code == 404
    many = client.get(
        f"/api/projects/p1/entities?refs=dataset:{ds.id},idea:{idea.id},doc:missing"
    ).json()
    assert [m["type"] for m in many] == ["dataset", "idea"]


def test_run_ref_by_name(db, make_user, make_project, actor_for):
    from cairn.models import Run

    ana = make_user("ana@example.org")
    p = make_project(ana, slug="p1")
    run = Run(project_id=p.id, name="unet-baseline-01", **actor_for(ana).creator_fields())
    db.add(run)
    db.commit()
    assert entities.resolve(db, p, "run", run.id).id == run.id
    assert entities.resolve(db, p, "run", "unet-baseline-01").id == run.id
    assert entities.resolve(db, p, "run", "no-such-run") is None


def test_soft_lookup_of_a_missing_ref_is_not_a_404(
    client, new_client, db, make_user, make_project, actor_for, login
):
    """Regression: a broken [[wikilink]] (or one being typed in the doc editor) must not log a
    404 in the browser. ?soft=true answers 200 with found=false."""
    ana = make_user("ana@example.org")
    p = make_project(ana, slug="p1")
    c = actor_for(ana).creator_fields()
    db.add(Dataset(project_id=p.id, name="Gridded snow 1km", slug="gridded-snow-1km", **c))
    db.add(Doc(project_id=p.id, title="Paper Draft", slug="paper-draft", **c))
    db.commit()
    login(client, ana)
    base = "/api/projects/p1/entities"
    # [[Gridded snow 1km]] is a doc link, and there is no doc with that title
    assert client.get(f"{base}/doc/Gridded snow 1km").status_code == 404
    r = client.get(f"{base}/doc/Gridded snow 1km", params={"soft": "true"})
    assert r.status_code == 200
    assert r.json() == {
        "type": "doc",
        "id": "Gridded snow 1km",
        "title": "Gridded snow 1km",
        "url": "",
        "status": None,
        "number": None,
        "stage": None,
        "found": False,
    }
    for partial in ("G", "Gr", "Gri"):  # what the editor preview asks while you type
        r = client.get(f"{base}/doc/{partial}", params={"soft": "true"})
        assert r.status_code == 200 and r.json()["found"] is False
    r = client.get(f"{base}/spaceship/1", params={"soft": "true"})
    assert r.status_code == 200 and r.json()["found"] is False
    # found refs are the same as before, with found=true
    r = client.get(f"{base}/doc/Paper Draft", params={"soft": "true"}).json()
    assert r["found"] is True and r["url"].startswith("/p/p1/docs/")
    # a project you cannot see is still a 404, also with soft
    assert new_client().get(f"{base}/doc/Paper Draft", params={"soft": "true"}).status_code == 404
