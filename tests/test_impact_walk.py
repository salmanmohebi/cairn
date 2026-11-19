"""Final round, PLAN A8: the upward issue walk (one recursive query from the requested items)
gives the same answer as the old walk down from every issue of the project."""

from __future__ import annotations

from cairn.links import Ref, _project_issue_impact, add_link, issue_impact
from cairn.models.data import Dataset, Issue, Pointer
from cairn.models.log import Finding, Run, Step


def _nearest(hits):
    """{issue_id: depth} with the nearest depth per issue."""
    out: dict[str, int] = {}
    for issue_id, depth, _via in hits:
        out[issue_id] = min(depth, out.get(issue_id, depth))
    return out


def test_walk_matches_the_full_project_map(db, make_user, make_project, actor_for) -> None:
    ana = make_user("ana@example.org", "Ana")
    project = make_project(ana, slug="walk")
    actor = actor_for(ana)
    pid = project.id

    def add(model, **kw):
        row = model(project_id=pid, created_by_user_id=ana.id, **kw)
        db.add(row)
        db.flush()
        return row

    raw = add(Dataset, name="Raw", slug="raw")
    clean = add(Dataset, name="Clean", slug="clean")
    other = add(Dataset, name="Other", slug="other")
    p_raw = add(Pointer, owner_type="dataset", owner_id=raw.id, path="raw/2020.nc")
    p_out = add(Pointer, owner_type="run", owner_id="x", path="out.nc")
    regrid = add(Step, title="Regrid")
    train = add(Step, title="Train")
    run = add(Run, name="unet")
    p_out.owner_id = run.id
    result = add(Finding, title="Better")
    lone = add(Finding, title="No evidence")
    # lineage: clean <- regrid <- raw ; run <- train <- clean ; result -> run ; out.nc <- train
    for src, rel, dst in [
        (regrid, "derived_from", raw),
        (clean, "produced_by", regrid),
        (train, "derived_from", clean),
        (run, "produced_by", train),
        (result, "evidence", run),
        (p_out, "produced_by", train),
        (run, "derived_from", other),
    ]:
        add_link(db, pid, actor, _ref(src), rel, _ref(dst), record=False)
    # a cycle must not loop forever
    add_link(db, pid, actor, _ref(raw), "derived_from", _ref(clean), record=False)

    def issue(n, status, *targets):
        row = add(Issue, number=n, title=f"Issue {n}", status=status)
        for t in targets:
            add_link(db, pid, actor, ("issue", row.id), "affects", _ref(t), record=False)
        return row

    on_raw = issue(1, "open", raw)
    on_pointer = issue(2, "confirmed", p_raw)
    on_train = issue(3, "open", train)
    issue(4, "fixed", clean)  # not open: never shows with the default statuses
    db.commit()

    everything = [_ref(x) for x in (raw, clean, other, p_raw, p_out, regrid, train, run, result)]
    everything.append(_ref(lone))
    old = _project_issue_impact(db, pid, ("open", "confirmed"), None)
    new = issue_impact(db, pid, refs=everything)
    for ref in everything:
        assert _nearest(new.get(ref, [])) == _nearest(old.get(ref, [])), ref

    # spot checks: depth and via
    hits = {i: (d, v) for i, d, v in new[_ref(result)]}
    assert hits[on_raw.id][0] == 5  # result -> run -> train -> clean -> regrid -> raw
    assert hits[on_train.id] == (2, Ref("step", train.id))
    assert on_pointer.id in {i for i, _, _ in new[_ref(raw)]}  # a pointer counts for its owner
    assert new[_ref(raw)][0][1] == 0  # nearest first: the issue on raw itself
    assert _ref(lone) not in new and _ref(other) not in new
    # issue_ids and statuses filter like before
    only = issue_impact(db, pid, ("fixed",), refs=[_ref(run)])
    assert [h[0] for h in only[_ref(run)]] != []
    assert issue_impact(db, pid, issue_ids=[], refs=everything) == {}
    assert issue_impact(db, pid, issue_ids=[on_train.id], refs=[_ref(raw)]) == {}


def test_walk_handles_more_refs_than_one_query(db, make_user, make_project, actor_for) -> None:
    ana = make_user("ana@example.org", "Ana")
    project = make_project(ana, slug="many")
    actor = actor_for(ana)
    ds = Dataset(project_id=project.id, name="D", slug="d", created_by_user_id=ana.id)
    db.add(ds)
    db.flush()
    steps = [
        Step(project_id=project.id, title=f"s{i}", created_by_user_id=ana.id) for i in range(450)
    ]
    db.add_all(steps)
    db.flush()
    for s in steps:
        add_link(db, project.id, actor, ("step", s.id), "derived_from", _ref(ds), record=False)
    bug = Issue(project_id=project.id, number=1, title="Bug", created_by_user_id=ana.id)
    db.add(bug)
    db.flush()
    add_link(db, project.id, actor, ("issue", bug.id), "affects", _ref(ds), record=False)
    db.commit()
    out = issue_impact(db, project.id, refs=[_ref(s) for s in steps])
    assert len(out) == 450
    assert all(hits == [(bug.id, 1, _ref(ds))] for hits in out.values())


def _ref(row) -> Ref:
    kind = {
        Dataset: "dataset",
        Pointer: "pointer",
        Step: "step",
        Run: "run",
        Finding: "finding",
    }[type(row)]
    return Ref(kind, row.id)
