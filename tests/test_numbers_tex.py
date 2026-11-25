"""Item 10 (functional plan 2026-11-24): numbers.tex from the live numbers of a doc.

Macro names are stable and unique, a run with seeds gets a `...Pm` macro, stale numbers are
wrapped in \\cairnStale{...} and listed in a WARNING block, `cairn numbers --strict` exits 2 when
a number is stale, the JSON has one entry per number, and the file compiles with pdflatex.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from cairn import cli
from cairn.api.live_numbers import camel, parse_number_refs, refs_in_markdown
from cairn.mcp_server import CairnToolError, run_tool

URL = "http://testserver"

DOC = """# Paper numbers

Our UNet reaches [[run:unet-v3#val_rmse]] (the baseline: [[run:baseline#val_rmse]]).
The main claim: [[result:RID#val_rmse|Main]]. Seeds: [[run:unet-s1#val_rmse]].

`[[run:unet-v3#ignored_in_code]]`
"""


@pytest.fixture
def paper(client, make_user, make_project, add_member, make_agent_token, login, new_client):
    ann = make_user("ann@example.org", "Ann")
    tom = make_user("tom@example.org", "Tom")
    p = make_project(ann, slug="lab", name="Lab")
    add_member(p, tom, "editor")
    tok = make_agent_token(ann).token
    unet = run_tool(
        "register_run",
        tok,
        project="lab",
        name="unet-v3",
        intent="main model",
        status="done",
        metrics={"val_rmse": 0.812, "val_mae": 0.5},
        code={"repo": "x", "commit": "abc1234def"},
    )
    run_tool(
        "register_run",
        tok,
        project="lab",
        name="baseline",
        intent="baseline",
        status="done",
        metrics={"val_rmse": 0.9},
    )
    for seed, v in ((1, 0.80), (2, 0.81), (3, 0.82)):
        run_tool(
            "register_run",
            tok,
            project="lab",
            name=f"unet-s{seed}",
            intent="seeds",
            group="unet-seeds",
            status="done",
            config={"lr": 0.001},
            seed=seed,
            metrics={"val_rmse": v},
        )
    a = login(client, ann)
    r = a.post(
        "/api/projects/lab/findings",
        json={
            "title": "UNet beats the baseline",
            "evidence": [f"run:{unet['id']}"],
            "status": "published",
        },
    )
    assert r.status_code == 201, r.text
    result = r.json()
    t = login(new_client(), tom)
    r = t.patch(
        f"/api/projects/lab/findings/{result['id']}",
        json={"status": "checked", "check_note": "reran it"},
    )
    assert r.status_code == 200, r.text
    body = DOC.replace("RID", result["id"])
    r = a.post(
        "/api/projects/lab/docs",
        json={"title": "Paper numbers", "slug": "paper-numbers", "body": body},
    )
    assert r.status_code == 201, r.text
    return {"ann": ann, "tom": tom, "p": p, "tok": tok, "unet": unet, "client": a, "result": result}


def test_camel_and_ref_parsing():
    assert camel("unet-v3") == "UnetVThree"
    assert camel("val_rmse") == "ValRmse"
    assert camel("ResNet50 base") == "ResnetFiveZeroBase"
    refs = parse_number_refs("run:x#rmse, result:3#acc|Main")
    assert [(r.etype, r.key, r.metric, r.label) for r in refs] == [
        ("run", "x", "rmse", ""),
        ("finding", "3", "acc", "Main"),
    ]
    with pytest.raises(ValueError):
        parse_number_refs("dataset:x")
    found = refs_in_markdown(DOC.replace("RID", "1") + "\n![[result:1]]\n")
    assert ("run", "unet-v3", "val_rmse") in [(r.etype, r.key, r.metric) for r in found]
    assert all(r.metric != "ignored_in_code" for r in found)
    assert ("finding", "1", "") in [(r.etype, r.key, r.metric) for r in found]


def test_numbers_tex_names_pm_and_stale(paper):
    c = paper["client"]
    r = c.get("/api/projects/lab/numbers.tex", params={"doc": "paper-numbers"})
    assert r.status_code == 200, r.text
    tex = r.text
    assert r.headers["content-disposition"] == 'attachment; filename="numbers.tex"'
    # checked through the result: plain value
    assert "\\newcommand{\\cairnUnetVThreeValRmse}{0.812}" in tex
    assert "\\newcommand{\\cairnMainValRmse}{0.812}" in tex  # the label of the link
    # the comment line of a macro: run, commit, trust
    assert "commit:abc1234" in tex and "trust:Checked by Tom" in tex
    # not checked: still written, wrapped, and in the WARNING block
    assert "\\newcommand{\\cairnBaselineValRmse}{\\cairnStale{0.9}}" in tex
    assert "% WARNING:" in tex and "\\cairnBaselineValRmse" in tex.split("% WARNING:")[1]
    # seeds: a second macro with mean \pm std
    assert (
        "\\newcommand{\\cairnUnetSOneValRmsePm}{\\ensuremath{\\cairnStale{0.81 \\pm 0.01}}}" in tex
    )
    # names are unique and stable
    macros = [line.split("}")[0] for line in tex.splitlines() if line.startswith("\\newcommand")]
    assert len(macros) == len(set(macros))
    again = c.get("/api/projects/lab/numbers.tex", params={"doc": "paper-numbers"}).text
    strip = lambda t: [x for x in t.splitlines() if "made:" not in x]  # noqa: E731
    assert strip(again) == strip(tex)


def test_numbers_json_shape(paper):
    r = paper["client"].get("/api/projects/lab/numbers.json", params={"doc": "paper-numbers"})
    data = r.json()
    assert data["source"] == "doc:paper-numbers" and data["count"] == 4
    one = next(n for n in data["numbers"] if n["macro"] == "cairnUnetVThreeValRmse")
    assert one["value"] == 0.812 and one["stale"] is False and one["trust_state"] == "checked"
    assert one["run"] == f"run:{paper['unet']['id']}"
    base = next(n for n in data["numbers"] if n["macro"] == "cairnBaselineValRmse")
    assert base["stale"] is True and base["reason"]


def test_issue_makes_numbers_stale(paper):
    c = paper["client"]
    run_tool(
        "report_issue",
        paper["tok"],
        project="lab",
        title="Labels shifted",
        affects=[f"run:{paper['unet']['id']}"],
    )
    tex = c.get("/api/projects/lab/numbers.tex", params={"doc": "paper-numbers"}).text
    assert "\\newcommand{\\cairnUnetVThreeValRmse}{\\cairnStale{0.812}}" in tex
    assert "open data issue #1" in tex


def test_refs_and_errors(paper):
    c = paper["client"]
    r = c.get("/api/projects/lab/numbers.json", params={"refs": "run:unet-v3#val_mae,run:nope#x"})
    data = r.json()
    assert [n.get("macro") for n in data["numbers"]] == ["cairnUnetVThreeValMae", "cairnNopeX"]
    assert data["numbers"][1]["reason"] == "not found"
    assert c.get("/api/projects/lab/numbers.tex").status_code == 400
    assert c.get("/api/projects/lab/numbers.tex", params={"doc": "missing"}).status_code == 404
    assert c.get("/api/projects/lab/numbers.json", params={"refs": "dataset:x"}).status_code == 400


def test_name_clash_gets_a_suffix(paper):
    r = paper["client"].get(
        "/api/projects/lab/numbers.json",
        params={"refs": "run:unet-v3#val_rmse|Same,run:baseline#val_rmse|Same"},
    )
    macros = sorted(n["macro"] for n in r.json()["numbers"])
    assert macros == ["cairnSameValRmse", "cairnSameValRmseB"]
    assert any(n.get("clash") for n in r.json()["numbers"])


def test_submission_numbers(paper, db):
    c = paper["client"]
    r = c.post("/api/projects/lab/submissions", json={"title": "NeurIPS", "slug": "neurips"})
    assert r.status_code == 201, r.text
    from sqlalchemy import select

    from cairn.links import Ref, add_link
    from cairn.models.submissions import Submission

    db.rollback()
    sub = db.scalar(select(Submission).where(Submission.slug == "neurips"))
    add_link(
        db,
        paper["p"].id,
        None,
        Ref("submission", sub.id),
        "relates",
        Ref("finding", paper["result"]["id"]),
        record=False,
    )
    db.commit()
    data = c.get("/api/projects/lab/numbers.json", params={"submission": "neurips"}).json()
    assert data["source"] == "submission:neurips"
    assert any(n["ref"] == f"result:{paper['result']['id']}" for n in data["numbers"])


def test_mcp_get_numbers(paper):
    out = run_tool("get_numbers", paper["tok"], project="lab", doc="paper-numbers")
    assert "\\cairnUnetVThreeValRmse" in out["tex"] and out["count"] == 4
    assert any(s["macro"] == "cairnBaselineValRmse" for s in out["stale"])
    md = run_tool("get_numbers", paper["tok"], project="lab", doc="paper-numbers", format="md")
    assert md["table"].startswith("| Macro |")
    with pytest.raises(CairnToolError):
        run_tool("get_numbers", paper["tok"], project="lab")


def test_cli_numbers_strict(paper, app, tmp_path, monkeypatch, make_user_token):
    monkeypatch.setenv("CAIRN_CONFIG", str(tmp_path / "cfg" / "config.toml"))
    for var in ("CAIRN_URL", "CAIRN_TOKEN", "CAIRN_PROJECT"):
        monkeypatch.delenv(var, raising=False)
    clients: list[TestClient] = []

    def factory(base_url, headers):
        c = TestClient(app, base_url=base_url, headers=headers)
        clients.append(c)
        return c

    monkeypatch.setattr(cli, "CLIENT_FACTORY", factory)
    runner = CliRunner()
    tok = make_user_token(paper["ann"]).token
    assert (
        runner.invoke(
            cli.app, ["login", "--url", URL, "--token", tok, "--project", "lab"]
        ).exit_code
        == 0
    )
    out = tmp_path / "paper" / "numbers.tex"
    # only checked numbers: --strict passes
    res = runner.invoke(
        cli.app, ["numbers", "--refs", "run:unet-v3#val_rmse", "--tex", "-o", str(out), "--strict"]
    )
    assert res.exit_code == 0, res.output
    assert "\\cairnUnetVThreeValRmse}{0.812}" in out.read_text()
    # the doc has a stale number: exit 2, the file is still written
    res = runner.invoke(cli.app, ["numbers", "--doc", "paper-numbers", "-o", str(out), "--strict"])
    assert res.exit_code == 2
    assert "\\cairnStale{0.9}" in out.read_text()
    res = runner.invoke(cli.app, ["numbers", "--doc", "paper-numbers", "--json"])
    assert res.exit_code == 0 and json.loads(res.stdout.split("\nstale:")[0])["count"] == 4
    for c in clients:
        c.close()


@pytest.mark.skipif(shutil.which("pdflatex") is None, reason="pdflatex is not installed")
def test_numbers_tex_compiles(paper, tmp_path: Path):
    tex = paper["client"].get("/api/projects/lab/numbers.tex", params={"doc": "paper-numbers"}).text
    (tmp_path / "numbers.tex").write_text(tex)
    (tmp_path / "main.tex").write_text(
        "\\documentclass{article}\\usepackage{xcolor}\\def\\cairnshowstale{}\\input{numbers}\n"
        "\\begin{document}RMSE \\cairnUnetVThreeValRmse, baseline \\cairnBaselineValRmse, "
        "seeds $\\cairnUnetSOneValRmsePm$.\\end{document}\n"
    )
    done = subprocess.run(
        ["pdflatex", "-interaction=nonstopmode", "-halt-on-error", "main.tex"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stdout[-2000:]
