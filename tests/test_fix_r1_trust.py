"""Round-1 fixes in trust.py:
- linking a checked result to an idea (a "tests" link) or setting its stance keeps the check;
  a check pinned before tests links were left out (its hash has the idea) still holds;
- after an issue on the evidence is fixed and the run is redone, the chip names the newer run
  (not "data issue"); while the issue is still open it stays "data issue"."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from cairn import trust
from cairn.models.core import Link
from cairn.models.log import Finding

P = "/api/projects/lab"


@pytest.fixture
def lab(make_user, make_project, add_member, new_client, login, client):
    ana = make_user("ana@example.org", "Ana")
    tom = make_user("tom@example.org", "Tom")
    p = make_project(ana, "private", slug="lab")
    add_member(p, tom, "editor")
    login(client, ana)
    return {"p": p, "ana": client, "tom": login(new_client(), tom)}


def _post(c, path, body, code=201):
    r = c.post(f"{P}{path}", json=body)
    assert r.status_code == code, r.text
    return r.json()


def _checked(lab, evidence, title="UNet gets rmse 0.81"):
    f = _post(lab["ana"], "/findings", {"title": title, "status": "draft", "evidence": evidence})
    r = lab["tom"].patch(f"{P}/findings/{f['id']}", json={"status": "checked", "check_note": "ok"})
    assert r.status_code == 200, r.text
    assert r.json()["trust"]["state"] == "checked", r.json()["trust"]
    return f


def _trust(lab, f):
    return lab["ana"].get(f"{P}/findings/{f['id']}").json()["trust"]


def test_linking_a_checked_result_to_an_idea_keeps_the_check(lab, db) -> None:
    run = _post(lab["ana"], "/runs", {"name": "unet", "status": "done", "metrics": {"rmse": 0.81}})
    f = _checked(lab, [f"run:{run['id']}"])
    idea = _post(lab["ana"], "/ideas", {"title": "UNet is enough"})
    for dst_type, dst_id in (("idea", idea["id"]),):
        _post(
            lab["ana"],
            "/links",
            {
                "src_type": "finding",
                "src_id": f["id"],
                "rel": "evidence",
                "dst_type": dst_type,
                "dst_id": dst_id,
            },
        )
    t = _trust(lab, f)
    assert t["state"] == "checked", t
    # the stance of the tests link (For and against) does not touch the check either
    link = db.scalar(
        select(Link).where(Link.src_id == f["id"], Link.dst_type == "idea", Link.rel == "evidence")
    )
    r = lab["ana"].patch(f"{P}/links/{link.id}", json={"stance": "opposes"})
    assert r.status_code == 200, r.text
    assert _trust(lab, f)["state"] == "checked"
    # "What changed since the check" lists no idea as evidence
    card = lab["ana"].get(f"{P}/findings/{f['id']}/check-card").json()
    assert card["since_check"]["changes"] == [], card["since_check"]
    # real evidence still counts: a new run as evidence asks for a new check
    run2 = _post(lab["ana"], "/runs", {"name": "unet2", "status": "done"})
    _post(
        lab["ana"],
        "/links",
        {
            "src_type": "finding",
            "src_id": f["id"],
            "rel": "evidence",
            "dst_type": "run",
            "dst_id": run2["id"],
        },
    )
    t = _trust(lab, f)
    assert t["state"] == "needs_check" and t["reason"] == trust.REASON_EVIDENCE, t


def test_old_pin_with_the_idea_in_its_hash_still_holds(lab, db) -> None:
    run = _post(lab["ana"], "/runs", {"name": "unet", "status": "done", "metrics": {"rmse": 0.81}})
    idea = _post(lab["ana"], "/ideas", {"title": "UNet is enough"})
    f = _checked(lab, [f"run:{run['id']}", f"idea:{idea['id']}"])
    # a check made by the old code hashed the idea link too
    row = db.get(Finding, f["id"])
    refs = trust.evidence_refs(db, [row.id])[row.id]
    assert ("idea", idea["id"]) in refs
    assert ("idea", idea["id"]) not in trust.check_refs(db, [row.id])[row.id]
    row.checked_evidence_sha = trust.evidence_sha(refs, trust.fingerprints(db, refs))
    db.commit()
    assert _trust(lab, f)["state"] == "checked"


def _issue_world(lab):
    ds = _post(lab["ana"], "/datasets", {"name": "Labels"})
    old = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    run = _post(
        lab["ana"],
        "/runs",
        {
            "name": "unet-s1",
            "status": "done",
            "metrics": {"rmse": 0.81},
            "inputs": [f"dataset:{ds['slug']}"],
            "started_at": old,
        },
    )
    f = _checked(lab, [f"run:{run['id']}"])
    issue = _post(
        lab["ana"],
        "/issues",
        {"title": "Labels shifted by one day", "affects": [{"type": "dataset", "id": ds["slug"]}]},
    )
    return ds, run, f, issue["number"]


def test_fixed_issue_and_redo_says_newer_run_available(lab) -> None:
    _ds, run, f, n = _issue_world(lab)
    assert _trust(lab, f)["reason"] == trust.REASON_ISSUE
    r = lab["ana"].patch(f"{P}/issues/{n}", json={"status": "fixed"})
    assert r.status_code == 200, r.text
    assert _trust(lab, f)["reason"] == trust.REASON_ISSUE  # fixed, but nothing redone yet
    _post(
        lab["ana"],
        "/runs",
        {"name": "unet-s1-redo", "status": "done", "metrics": {"rmse": 0.79},
         "rerun_of": run["id"]},
    )  # fmt: skip
    t = _trust(lab, f)
    assert t["state"] == "needs_check", t
    assert t["reason"] == 'newer run available: "unet-s1-redo" (0.81 → 0.79)', t
    assert t["label"] == f"Needs a new check: {t['reason']}"


def test_open_issue_with_a_redo_still_says_data_issue(lab) -> None:
    _ds, run, f, _n = _issue_world(lab)
    _post(
        lab["ana"],
        "/runs",
        {"name": "unet-s1-redo", "status": "done", "metrics": {"rmse": 0.79},
         "rerun_of": run["id"]},
    )  # fmt: skip
    assert _trust(lab, f)["reason"] == trust.REASON_ISSUE
