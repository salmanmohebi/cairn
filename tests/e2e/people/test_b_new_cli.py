"""Plan section 4 B, the (new) CLI twins: scenario 8 (`cairn task`) and scenario 15 (`cairn search`).

Everything goes through the real `cairn` CLI (python -m cairn.cli of the code under test) against
the live server at CAIRN_E2E_URL, with person and agent tokens; results are checked through REST,
the bell and the project folder.
"""

from __future__ import annotations

import json
import time
from typing import Any

import pytest

from conftest import (
    RUN,
    Api,
    add_member,
    agent_token,
    cli,
    files_raw,
    new_project,
    person_token,
    wait_for,
)


class Crew:
    owner: Api
    bob: Api
    slug: str
    owner_tok: str
    bob_tok: str
    agent: dict[str, Any]
    agent_tok: str
    bob_handle: str

    def p(self, tail: str = "") -> str:
        return f"/api/projects/{self.slug}{tail}"


@pytest.fixture(scope="module")
def crew(people) -> Crew:
    c = Crew()
    c.owner = people.get("owner")
    c.bob = people.get("bob")
    c.slug = new_project(c.owner, "clinew")["slug"]
    add_member(c.owner, c.slug, c.bob, "editor")
    c.owner_tok = person_token(c.owner)
    c.bob_tok = person_token(c.bob)
    c.agent, c.agent_tok = agent_token(c.owner, "clibot", ["log"], [c.slug])
    members = c.owner.get(c.p("/members"))
    c.bob_handle = next(m["handle"] for m in members if m["user"]["id"] == c.bob.user["id"])
    return c


def _j(p) -> Any:  # noqa: ANN001
    return json.loads(p.stdout)


# --------------------------------------------------------------------------- 8 (new)


def test_s08_cli_task_full_loop(crew):
    o, slug = crew.owner, crew.slug
    ds = o.post(crew.p("/datasets"), {"name": f"Task data {RUN}"})
    title = f"CLI task: regrid the masks {RUN}"
    # add, assigned by @handle, with a due date and a link
    out = _j(
        cli(
            "task",
            "add",
            title,
            "--assign",
            f"@{crew.bob_handle}",
            "--due",
            "2026-12-01",
            "--link",
            f"dataset:{ds['slug'] if ds.get('slug') else ds['id']}",
            "--json",
            token=crew.owner_tok,
            project=slug,
        )
    )
    num = out["number"]
    assert out["links_added"], out
    t = o.get(crew.p(f"/tasks/{num}"))
    assert t["title"] == title and t["status"] == "todo", t
    assert t["assignee_user_id"] == crew.bob.user["id"], t
    assert str(t.get("due_date", "")).startswith("2026-12-01"), t
    links = o.get(crew.p("/links"), params={"type": "task", "id": t["id"]})
    links = links.get("items", links) if isinstance(links, dict) else links
    assert ds["id"] in json.dumps(links), links
    # Bob's bell
    wait_for(
        lambda: any(title in json.dumps(n) for n in crew.bob.notifications()),
        what="Bob's bell for the CLI-assigned task",
    )
    # Bob: `task ls --mine` shows it (text), claim, done with a note
    mine = cli("task", "ls", "--mine", token=crew.bob_tok, project=slug).stdout
    assert f"#{num}" in mine and title in mine and "[todo]" in mine, mine
    assert "due 2026-12-01" in mine, mine
    claim = cli("task", "claim", f"#{num}", token=crew.bob_tok, project=slug).stdout
    assert "[doing]" in claim, claim
    assert o.get(crew.p(f"/tasks/{num}"))["status"] == "doing"
    doing = cli("task", "ls", "--state", "doing", token=crew.bob_tok, project=slug).stdout
    assert title in doing, doing
    done = cli(
        "task",
        "done",
        str(num),
        "--note",
        f"Masks regridded {RUN}",
        token=crew.bob_tok,
        project=slug,
    ).stdout
    assert "Done" in done, done
    t = o.get(crew.p(f"/tasks/{num}"))
    assert t["status"] == "done", t
    com = o.get(crew.p("/comments"), params={"target_type": "task", "target_id": t["id"]})["items"]
    assert any(f"Masks regridded {RUN}" in x["body"] for x in com), com
    # open list hides it, --all shows it
    assert title not in cli("task", "ls", token=crew.bob_tok, project=slug).stdout
    assert title in cli("task", "ls", "--all", token=crew.bob_tok, project=slug).stdout
    # the project folder has the final state
    path = o.get(crew.p("/files/entity"), params={"type": "task", "id": t["id"]})["path"]
    text = files_raw(o, slug, path)
    assert "status: done" in text, text


def test_s08_cli_task_assign_by_name_and_me(crew):
    first = crew.bob.user["name"].split()[0]
    out = _j(
        cli(
            "task",
            "add",
            f"By first name {RUN}",
            "--assign",
            first,
            "--json",
            token=crew.owner_tok,
            project=crew.slug,
        )
    )
    assert out["assignee_user_id"] == crew.bob.user["id"], out
    out = _j(
        cli(
            "task",
            "add",
            f"By email {RUN}",
            "--assign",
            crew.bob.email,
            "--json",
            token=crew.owner_tok,
            project=crew.slug,
        )
    )
    assert out["assignee_user_id"] == crew.bob.user["id"], out
    out = _j(
        cli(
            "task",
            "add",
            f"For me {RUN}",
            "--assign",
            "me",
            "--json",
            token=crew.owner_tok,
            project=crew.slug,
        )
    )
    assert out["assignee_user_id"] == crew.owner.user["id"], out


def test_s08_cli_task_agent_claims(crew):
    """A log-scoped agent token claims and finishes a task from the shell; the task shows the agent."""
    t = crew.owner.post(crew.p("/tasks"), {"title": f"Agent picks this {RUN}", "status": "todo"})
    out = _j(
        cli("task", "claim", str(t["number"]), "--json", token=crew.agent_tok, project=crew.slug)
    )
    assert out["status"] == "doing", out
    got = crew.owner.get(crew.p(f"/tasks/{t['number']}"))
    assert got["assignee_agent_id"] == crew.agent["id"], got
    ls = cli("task", "ls", "--mine", token=crew.agent_tok, project=crew.slug).stdout
    assert f"Agent picks this {RUN}" in ls and crew.agent["name"] in ls, ls
    # a log token may claim but not move a task to done (same rule as MCP update_task(status=)):
    # `task done` records the agent state "done" instead (exit 0); the task stays in doing
    p = cli(
        "task",
        "done",
        str(t["number"]),
        "--note",
        "done by the agent",
        token=crew.agent_tok,
        project=crew.slug,
        check=False,
    )
    assert p.returncode == 0 and "a person moves it" in p.stdout, p.stdout + p.stderr
    assert "traceback" not in p.stderr.lower()
    assert crew.owner.get(crew.p(f"/tasks/{t['number']}"))["status"] == "doing"
    # the twin of update_task(state=) works with a log token too
    p = cli(
        "task",
        "state",
        str(t["number"]),
        "waiting",
        "-m",
        "Which year?",
        token=crew.agent_tok,
        project=crew.slug,
        check=False,
    )
    assert p.returncode == 0, p.stdout + p.stderr
    # a full agent token finishes it
    _a, full = agent_token(crew.owner, "clifull", ["read", "write"], [crew.slug])
    t2 = crew.owner.post(crew.p("/tasks"), {"title": f"Full agent task {RUN}", "status": "todo"})
    cli("task", "claim", str(t2["number"]), token=full, project=crew.slug)
    cli("task", "done", str(t2["number"]), "--note", "finished", token=full, project=crew.slug)
    assert crew.owner.get(crew.p(f"/tasks/{t2['number']}"))["status"] == "done"


def test_s08_cli_task_errors_are_clear(crew):
    n_before = crew.owner.get(crew.p("/tasks"), params={"limit": 200})["total"]
    p = cli(
        "task",
        "add",
        f"Nobody {RUN}",
        "--assign",
        "@nobody-here",
        token=crew.owner_tok,
        project=crew.slug,
        check=False,
    )
    assert p.returncode != 0 and "nobody-here" in (p.stderr + p.stdout), p.stdout + p.stderr
    p = cli(
        "task",
        "add",
        f"Bad due {RUN}",
        "--due",
        "1st of May",
        token=crew.owner_tok,
        project=crew.slug,
        check=False,
    )
    assert p.returncode != 0 and "--due" in (p.stderr + p.stdout), p.stdout + p.stderr
    assert crew.owner.get(crew.p("/tasks"), params={"limit": 200})["total"] == n_before, (
        "a failed add made a task"
    )
    p = cli("task", "claim", "99999", token=crew.owner_tok, project=crew.slug, check=False)
    assert p.returncode != 0, p.stdout
    err = (p.stderr + p.stdout).lower()
    assert "not found" in err or "no task" in err, err
    assert "traceback" not in err, err
    p = cli(
        "task", "ls", "--state", "finished", token=crew.owner_tok, project=crew.slug, check=False
    )
    assert p.returncode != 0 and "finished" in p.stderr + p.stdout


def test_s08_cli_task_viewer_cannot_write(crew, people):
    viewer = people.get("viewer")
    add_member(crew.owner, crew.slug, viewer, "viewer")
    tok = person_token(viewer)
    p = cli("task", "add", f"Viewer task {RUN}", token=tok, project=crew.slug, check=False)
    assert p.returncode != 0, p.stdout
    assert "traceback" not in p.stderr.lower(), p.stderr
    assert not crew.owner.get(crew.p("/tasks"), params={"q": f"Viewer task {RUN}"})["items"]


# --------------------------------------------------------------------------- 15 (new)


def test_s15_cli_search_body_word_fast(crew):
    o = crew.owner
    word = f"qwplex{RUN}"
    step = o.post(
        crew.p("/steps"),
        {
            "title": f"CLI searchable step {RUN}",
            "how": f"we ran the {word} filter on tiles",
            "status": "done",
        },
    )
    t0 = time.time()
    p = cli("search", word, token=crew.owner_tok, project=crew.slug)
    took = time.time() - t0
    assert f"step:{step['id']}" in p.stdout, p.stdout
    assert f"CLI searchable step {RUN}" in p.stdout
    assert word in p.stdout, "no snippet with the word: " + p.stdout
    assert f"/p/{crew.slug}/steps/{step['id']}" in p.stdout, p.stdout
    print(f"cairn search took {took:.2f}s (incl. CLI start)")
    # JSON out parses and has the hit
    data = _j(cli("search", word, "--json", token=crew.owner_tok, project=crew.slug))
    assert any(h["id"] == step["id"] for h in data["items"]), data


def test_s15_cli_search_types_limit_and_empty(crew):
    o = crew.owner
    word = f"vortal{RUN}"
    run = o.post(crew.p("/runs"), {"name": f"run-{word}", "status": "done"})
    res = o.post(
        crew.p("/findings"),
        {
            "title": f"Result about {word}",
            "status": "published",
            "evidence": [{"type": "run", "id": run["id"]}],
        },
    )
    step = o.post(crew.p("/steps"), {"title": f"Step about {word}", "status": "done"})
    # --type result (alias of finding) keeps only results, printed as result:<id>
    out = cli("search", word, "--type", "result", token=crew.owner_tok, project=crew.slug).stdout
    assert f"result:{res['id']}" in out, out
    assert step["id"] not in out and run["id"] not in out, out
    out = cli(
        "search", word, "--type", "result,run", token=crew.owner_tok, project=crew.slug
    ).stdout
    assert res["id"] in out and run["id"] in out and step["id"] not in out, out
    data = _j(
        cli("search", word, "--limit", "1", "--json", token=crew.owner_tok, project=crew.slug)
    )
    assert len(data["items"]) == 1 and data["total"] >= 3, data
    txt = cli("search", word, "--limit", "1", token=crew.owner_tok, project=crew.slug).stdout
    assert "showing 1" in txt, txt
    p = cli("search", f"nohitword{RUN}zz", token=crew.owner_tok, project=crew.slug)
    assert "Nothing found." in p.stdout, p.stdout


def test_s15_cli_search_agent_token_and_private_project(crew, people):
    """A log-scoped agent can search its project; a person outside a private project cannot."""
    word = f"glimmer{RUN}"
    d = crew.owner.post(crew.p("/docs"), {"title": f"Doc {RUN}", "body": f"The {word} section."})
    out = cli("search", word, token=crew.agent_tok, project=crew.slug).stdout
    assert d["id"] in out, out
    outsider = people.get("outsider")
    tok = person_token(outsider)
    p = cli("search", word, token=tok, project=crew.slug, check=False)
    assert p.returncode != 0 or d["id"] not in p.stdout, p.stdout
    assert "traceback" not in p.stderr.lower(), p.stderr


# --------------------------------------------------------------------------- 10 + 13 CLI twins (item 7)


def test_s10_cli_decide_person_accepted_agent_proposed(crew):
    o = crew.owner
    out = _j(
        cli(
            "decide",
            f"Use the 1 km grid {RUN}",
            "-m",
            "the model needs it",
            "--json",
            token=crew.owner_tok,
            project=crew.slug,
        )
    )
    assert out["status"] == "accepted", out
    txt = cli(
        "decide",
        f"Drop March {RUN}",
        "-m",
        "gaps in March",
        token=crew.agent_tok,
        project=crew.slug,
    ).stdout
    assert "proposed" in txt and "To approve" in txt, txt
    rows = o.get(crew.p("/decisions"), params={"q": f"Drop March {RUN}"})["items"]
    d = next(x for x in rows if x["title"] == f"Drop March {RUN}")
    assert d["status"] == "proposed" and "gaps in March" in (d.get("context") or ""), d
    assert f"Drop March {RUN}" in json.dumps(o.get(crew.p("/waiting")))
    # the owner accepts it (REST twin of the To approve button)
    o.patch(crew.p(f"/decisions/{d['number']}"), {"status": "accepted"})
    assert f"Drop March {RUN}" not in json.dumps(o.get(crew.p("/waiting")))


def test_s13_cli_result_add_with_evidence_and_check_request(crew):
    o = crew.owner
    run = o.post(
        crew.p("/runs"), {"name": f"cli-res-run-{RUN}", "status": "done", "metrics": {"rmse": 0.3}}
    )
    out = _j(
        cli(
            "result",
            "add",
            f"RMSE is 0.3 {RUN}",
            "--evidence",
            f"run:{run['id']}",
            "--request-check",
            f"@{crew.bob_handle}",
            "--json",
            token=crew.owner_tok,
            project=crew.slug,
        )
    )
    assert out["check_requested"] is True, out
    f = o.get(crew.p(f"/findings/{out['id']}"))
    assert f["status"] == "draft" and run["id"] in json.dumps(f.get("evidence")), f
    wait_for(
        lambda: any(f"RMSE is 0.3 {RUN}" in json.dumps(n) for n in crew.bob.notifications()),
        what="Bob's check request from the CLI",
    )
    # --group/--best picks the best run
    for i, v in enumerate((0.5, 0.2, 0.4)):
        o.post(
            crew.p("/runs"),
            {
                "name": f"sw-{i}-{RUN}",
                "status": "done",
                "group": f"sw-{RUN}",
                "metrics": {"val_rmse": v},
            },
        )
    p = cli(
        "result",
        "add",
        f"Best of sweep {RUN}",
        "--group",
        f"sw-{RUN}",
        "--best",
        "val_rmse",
        "--json",
        token=crew.owner_tok,
        project=crew.slug,
    )
    data = json.loads(p.stdout)
    best = o.get(crew.p("/runs"), params={"group": f"sw-{RUN}"})["items"]
    best_id = next(r["id"] for r in best if r["metrics"].get("val_rmse") == 0.2)
    assert best_id in json.dumps(data.get("evidence")), (data.get("evidence"), p.stderr)


# --------------------------------------------------------------------------- 7 CLI twin (item 7)


def test_s07_cli_note_shows_in_log_file_and_open(crew, tmp_path):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (
        ["git", "init", "-q"],
        [
            "git",
            "-c",
            "user.email=a@b.c",
            "-c",
            "user.name=A",
            "commit",
            "--allow-empty",
            "-qm",
            "init",
        ],
    ):
        subprocess.run(cmd, cwd=repo, check=True)
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True
    ).stdout.strip()
    ds = crew.owner.post(crew.p("/datasets"), {"name": f"Note data {RUN}"})
    out = _j(
        cli(
            "note",
            f"Clipped the masks {RUN}\nused gdal warp",
            "--on",
            f"dataset:{ds['id']}",
            "--json",
            token=crew.owner_tok,
            project=crew.slug,
            cwd=str(repo),
        )
    )
    step = crew.owner.get(crew.p(f"/steps/{out['id']}"))
    assert step["status"] == "done" and step["how"].strip() == "used gdal warp", step
    assert step.get("git_commit") == commit, step.get("git_commit")
    assert [i["id"] for i in step["inputs"]] == [ds["id"]], step["inputs"]
    assert (
        f"Clipped the masks {RUN}"
        in cli("log", "--limit", "10", token=crew.owner_tok, project=crew.slug).stdout
    )
    path = crew.owner.get(crew.p("/files/entity"), params={"type": "step", "id": step["id"]})[
        "path"
    ]
    assert "used gdal warp" in files_raw(crew.owner, crew.slug, path)
    url = cli("open", f"step:{step['id']}", token=crew.owner_tok, project=crew.slug).stdout.strip()
    assert url.endswith(f"/p/{crew.slug}/steps/{step['id']}"), url


def test_cli_python_m_has_daily_subcommands(crew):
    """`python -m cairn.cli step start` / `result add` must exist like in the installed `cairn`."""
    import os
    import subprocess

    from conftest import PY, py_env

    env = py_env(
        {
            "CAIRN_URL": os.environ["CAIRN_E2E_URL"],
            "CAIRN_TOKEN": crew.owner_tok,
            "CAIRN_PROJECT": crew.slug,
        }
    )
    missing = []
    for sub in (
        ["step", "start", "--help"],
        ["step", "finish", "--help"],
        ["result", "add", "--help"],
    ):
        p = subprocess.run([PY, "-m", "cairn.cli", *sub], capture_output=True, text=True, env=env)
        if p.returncode != 0:
            missing.append(" ".join(sub[:2]))
    assert not missing, f"`python -m cairn.cli` lacks: {missing}"
