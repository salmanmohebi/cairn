"""Module M: the chapter file in the project folder (story/<NN>-<slug>.md) round-trips."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from cairn.models import Agent, Chapter, Membership
from cairn.vault import registry
from cairn.vault.serializers_m import (
    chapter_from_file,
    chapter_path,
    chapter_to_file,
    parse_person,
    person_label,
)


@pytest.fixture
def chapter(db, make_user, make_project):
    lena = make_user("lena@example.org", "Lena Muster")
    p = make_project(lena, slug="lab")
    agent = Agent(owner_user_id=lena.id, name="claude-code", kind="claude-code")
    db.add(agent)
    db.flush()
    c = Chapter(
        project_id=p.id,
        number=3,
        title="Global évaluation: all regions!",
        stage="eval",
        summary="We test the model on all regions.\n\n## Notes\n\n- first try",
        status="active",
        start_date=date(2026, 10, 1),
        end_date=date(2026, 10, 20),
        position=2.5,
        created_by_user_id=lena.id,
        created_by_agent_id=agent.id,
        created_at=datetime(2026, 10, 1, 9, 30, tzinfo=UTC),
    )
    db.add(c)
    db.commit()
    return {"c": c, "p": p, "lena": lena, "agent": agent}


def test_registered():
    registry.load_serializers()
    s = registry.get_serializer("chapter")
    assert s is not None and s.folder == "story" and s.model is Chapter
    assert registry.serializer_for_path("story/03-x.md") is s
    assert registry.serializer_for_model(Chapter) is s


def test_path_is_numbered_and_stable(chapter):
    c = chapter["c"]
    assert chapter_path(c) == "story/03-global-evaluation-all-regions.md"


def test_round_trip(db, chapter):
    c, p = chapter["c"], chapter["p"]
    fm, body = chapter_to_file(db, c)
    # human keys first, machine keys last; no type key (SPEC-V2 S.5.1)
    assert list(fm)[:3] == ["title", "status", "stage"]
    assert list(fm)[-1] == "id" and "cairn_type" not in fm and "created_by" not in fm
    # the engine adds the keys every item has: a date, people by handle, agents as `via`
    from cairn.vault import engine, registry

    full = engine.assemble(db, registry.get_serializer("chapter"), c, fm)
    assert full["by"] == "lena" and full["via"] == "claude-code"
    assert fm["start"] == date(2026, 10, 1) and full["created"] == date(2026, 10, 1)
    assert list(full)[-1] == "id"
    assert "user_id" not in str(full) and chapter["lena"].id not in str(full)
    assert body.endswith("\n")
    values = chapter_from_file(db, p, fm, body)
    for key in (
        "id",
        "number",
        "title",
        "stage",
        "summary",
        "status",
        "start_date",
        "end_date",
        "position",
    ):
        assert values[key] == getattr(c, key), key
    # deterministic
    assert chapter_to_file(db, c) == (fm, body)


def test_handle_from_membership(db, chapter):
    c, p = chapter["c"], chapter["p"]
    m = db.query(Membership).filter_by(project_id=p.id, user_id=chapter["lena"].id).one()
    m.handle = "lm"
    db.commit()
    assert person_label(db, p.id, c.created_by_user_id, None) == "lm"
    assert parse_person(db, p.id, "lm")["created_by_user_id"] == chapter["lena"].id
    assert parse_person(db, p.id, "nobody") == {}


def test_hand_written_file(db, chapter):
    p = chapter["p"]
    values = chapter_from_file(db, p, {}, "# Writing the paper\n\nFirst draft.\n")
    assert values["title"] == "Writing the paper" and values["summary"] == "First draft."
    assert values["status"] == "planned" and values["stage"] is None
    assert "number" not in values and "id" not in values


@pytest.mark.parametrize(
    ("fm", "message"),
    [
        ({"title": "x", "status": "doing"}, "status 'doing' is unknown"),
        ({"title": "x", "stage": "cooking"}, "stage 'cooking' is unknown"),
        ({"title": "x", "start": "next week"}, "is not a date"),
        ({"title": "x", "start": "2026-10-02", "end": "2026-10-01"}, "end is before start"),
        ({"title": "x", "number": "three"}, "not a whole number"),
        ({}, "no title"),
    ],
)
def test_friendly_errors(db, chapter, fm, message):
    with pytest.raises(ValueError, match=message):
        chapter_from_file(db, chapter["p"], fm, "")
