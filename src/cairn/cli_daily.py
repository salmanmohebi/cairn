"""Daily commands of the `cairn` CLI (night build item 7): the daily loop from a terminal, a
Slurm script or a shell-only agent, without MCP.

    cairn note "Clipped the masks" [--on dataset:snow] [--stage data]     a done step
    cairn search snow mask [type:run is:open by:me since:7d] [--type result,run]   search
    cairn task ls [--mine] [--state doing] | add "title" [--assign @tom] [--due DATE] [--link ref]
    cairn task claim N | cairn task done N [--note TEXT] | cairn task state N waiting -m why
    cairn result add "claim" --evidence run:ID [--group G --best val_rmse] [--outcome negative]
    cairn decide "title" -m "why" [--link ref]                             a decision
    cairn step start "title" -m why [--in ref] [--env-file F]  |  cairn step finish [ID|--last]
    cairn open run:ID [--browser]                                          the item's URL

Each command is a thin wrapper over a REST route (the same routes as the web app), takes
`--json`, sends a `client_key` and the session header ($CAIRN_SESSION), and writes to the local
outbox when Cairn cannot be reached (see cairn.outbox). The MCP twins: log_step, search,
create_task / claim_task / update_task, share_result / request_check, record_decision,
start_step / finish_step, get_entity.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import date
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote

import typer

from cairn import cli as c

TYPE_ALIASES = {"result": "finding", "results": "finding", "runs": "run", "steps": "step",
                "tasks": "task", "decisions": "decision", "issues": "issue", "docs": "doc",
                "ideas": "idea", "datasets": "dataset", "meetings": "meeting", "papers": "paper"}  # fmt: skip
OPEN_TASK_STATES = "backlog,todo,doing,review"
TASK_STATES = ("backlog", "todo", "doing", "review", "done")
AGENT_STATES = ("working", "waiting", "done", "failed")  # cairn task state (update_task state=)

task_app = typer.Typer(help="Tasks: list, add, claim, finish.", no_args_is_help=True)

JsonOpt = Annotated[bool, typer.Option("--json", help="Print the answer as JSON")]


def _print_json(data: Any) -> None:
    typer.echo(json.dumps(data, indent=2, default=str))


def _ref(value: str, what: str = "ref") -> dict[str, str]:
    kind, sep, key = value.partition(":")
    kind = TYPE_ALIASES.get(kind, kind)
    if not sep or not key or kind not in c.ENTITY_TYPES:
        c.fail(f"{what} takes type:key, for example run:<id> or dataset:snow-daily (got {value!r})")
    return {"type": kind, "id": key}


def _queued_note(out: Any) -> bool:
    if isinstance(out, dict) and out.get("offline"):
        typer.secho("Cairn not reachable: saved locally. Send it with: cairn sync",
                    fg=typer.colors.YELLOW, err=True)  # fmt: skip
        return True
    return False


def _members(api: c.Api, slug: str) -> list[dict[str, Any]]:
    try:
        out = api.get(c.proj(slug, "/members"))
        return out if isinstance(out, list) else []
    except c.CliError:
        return []


def resolve_person(api: c.Api, slug: str, handle: str) -> dict[str, str | None]:
    """'@tom', 'Tom Lee', 'tom@x.org' or an agent name -> {user_id, agent_id}."""
    want = handle.strip().lstrip("@").lower()
    if not want:
        c.fail("Give a person, e.g. @tom")
    members = _members(api, slug)

    def keys(m: dict[str, Any]) -> set[str]:
        user = m.get("user") or {}
        name = str(user.get("name") or "").lower()
        email = str(m.get("email") or "").lower()
        out = {name, name.replace(" ", "-"), name.replace(" ", "."), name.replace(" ", "")}
        if name:
            out.add(name.split()[0])
        if email:
            out |= {email, email.split("@")[0]}
        if m.get("handle"):
            out.add(str(m["handle"]).lower().lstrip("@"))
        return {k for k in out if k}

    hits = [m for m in members if want in keys(m)]
    if len(hits) == 1:
        return {"user_id": hits[0]["user"]["id"], "agent_id": None}
    if len(hits) > 1:
        names = ", ".join(str(m["user"]["name"]) for m in hits)
        c.fail(f"@{want} matches several members: {names}. Use the e-mail.")
    try:
        assignees = api.get(c.proj(slug, "/tasks/assignees")) or {}
    except c.CliError:
        assignees = {}
    agents = [a for a in assignees.get("agents") or [] if str(a.get("name", "")).lower() == want]
    if len(agents) == 1:
        return {"user_id": agents[0]["owner"]["id"], "agent_id": agents[0]["id"]}
    c.fail(f"No member or agent called @{want} in this project.")


def _git_fields(cwd: Path) -> dict[str, Any]:
    git = c.git_info(cwd)
    env: dict[str, Any] = {}
    if git.get("branch"):
        env["git_branch"] = git["branch"]
    if git:
        env["git_dirty"] = git.get("dirty")
    return {"git_repo": git.get("repo", ""), "git_commit": git.get("commit", ""), "env": env}


def _state_dir() -> Path:
    from cairn.outbox import outbox_root

    return outbox_root().parent / "last-step"


def _host() -> str:
    import socket

    return socket.gethostname().split(".")[0]


def step_scope() -> str:
    """Where `cairn step start` ran, so that `cairn step finish` (no id) finishes the step
    started in the same place, never one of another job or terminal: inside `cairn run` that
    run; in Slurm the job (and array task); in an agent window its session; else this
    terminal (the parent shell)."""
    if os.environ.get("CAIRN_PARENT_STEP"):
        return f"run:{os.environ['CAIRN_PARENT_STEP']}"
    job = os.environ.get("SLURM_JOB_ID")
    if job:
        cluster = os.environ.get("SLURM_CLUSTER_NAME") or "-"
        task = os.environ.get("SLURM_ARRAY_TASK_ID") or "-"
        return f"slurm:{cluster}:{job}:{task}"
    if os.environ.get("CAIRN_SESSION"):
        return f"{_host()}:session:{os.environ['CAIRN_SESSION']}"
    return f"{_host()}:shell:{os.getppid()}"


def _state_name(slug: str, scope: str) -> str:
    import hashlib

    return hashlib.sha1(f"{slug}\n{scope}".encode()).hexdigest()[:20] + ".json"


def _remember_step(slug: str, step_id: str) -> None:
    """One small file per (project, scope), written atomically: jobs that share $HOME never
    overwrite each other's step."""
    from cairn.outbox import _write_atomic

    d = _state_dir()
    data = {"slug": slug, "scope": step_scope(), "host": _host(), "id": step_id,
            "at": time.time()}  # fmt: skip
    try:
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        _write_atomic(d / _state_name(slug, data["scope"]), json.dumps(data).encode())
        cutoff = time.time() - 30 * 86400
        for f in d.iterdir():
            if f.stat().st_mtime < cutoff:
                f.unlink(missing_ok=True)
    except OSError:
        pass


def _read_state(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("id") else None


def _last_step(slug: str, anywhere: bool = False) -> str | None:
    """The step `cairn step start` remembered in this scope (step_scope). anywhere=True: the
    newest step started on this machine for the project (`--last`)."""
    data = _read_state(_state_dir() / _state_name(slug, step_scope()))
    if data is not None and data.get("slug") == slug:
        return str(data["id"])
    if not anywhere:
        return None
    best: dict[str, Any] | None = None
    try:
        files = list(_state_dir().glob("*.json"))
    except OSError:
        files = []
    for f in files:
        d = _read_state(f)
        if d is None or d.get("slug") != slug or d.get("host") != _host():
            continue
        if best is None or float(d.get("at") or 0) > float(best.get("at") or 0):
            best = d
    return str(best["id"]) if best else None


# --------------------------------------------------------------------------- note


def note(
    text: Annotated[str, typer.Argument(help="What was done. First line = title, rest = how.")],
    on: Annotated[
        list[str] | None, typer.Option("--on", help="What it is about: type:key (repeat)")
    ] = None,
    stage: Annotated[str, typer.Option(help="Lifecycle stage")] = "other",
    why: Annotated[str, typer.Option("--why", "-m", help="Why")] = "",
    as_json: JsonOpt = False,
    project: c.ProjectOpt = None,
) -> None:
    """Log a short done step (a note) with the git commit of this folder. Inside `cairn run`
    it is linked to that run ($CAIRN_RUN_ID)."""
    if stage not in c.STAGES:
        c.fail(f"Unknown stage {stage!r}. Use one of: {', '.join(c.STAGES)}")
    lines = text.strip().splitlines()
    if not lines or not lines[0].strip():
        c.fail("The note is empty.")
    api, slug = c.connection(project)
    body: dict[str, Any] = {
        "stage": stage,
        "title": lines[0].strip()[:500],
        "why": why,
        "how": "\n".join(lines[1:]).strip(),
        "status": "done",
        "source": "cli",
        "inputs": [_ref(r, "--on") for r in on or []],
        **_git_fields(Path.cwd()),
    }
    if os.environ.get("CAIRN_RUN_ID"):
        body["run_id"] = os.environ["CAIRN_RUN_ID"]
    step = c.call(lambda: api.post(c.proj(slug, "/steps"), json=body))
    if as_json:
        _print_json(step)
        return
    if _queued_note(step):
        return
    typer.echo(f"Noted: {step['title']}  {c.link(api, f'/p/{slug}/steps/{step["id"]}')}")
    c._warn_open_issues(api, step)


# --------------------------------------------------------------------------- search


def search(
    words: Annotated[
        list[str],
        typer.Argument(
            help="Search words and filters, e.g. snow mask type:run is:open by:me since:7d"
        ),
    ],
    types: Annotated[
        str | None, typer.Option("--type", help="Only these types, e.g. result,run,doc")
    ] = None,
    limit: Annotated[int, typer.Option(help="How many hits (1-100)")] = 20,
    as_json: JsonOpt = False,
    project: c.ProjectOpt = None,
) -> None:
    """Search the project (titles and text of every item), with filters.

    Filters (combine them with words; filters alone list the items, newest first):
    type:run,result  by:ana | by:me  agent:claude-code | agent:any
    is:open | mine | negative | checked | needs-check | unchecked | lost
    since:2026-11-01 (or 7d)  until:2026-11-20  on:2026-11-20
    """
    api, slug = c.connection(project)
    q = " ".join(words)
    params: dict[str, Any] = {"q": q, "limit": max(1, min(limit, 100))}
    if types:
        params["types"] = ",".join(
            TYPE_ALIASES.get(t.strip(), t.strip()) for t in types.split(",") if t.strip()
        )
    try:
        out = api.get(c.proj(slug, "/search"), params=params) or {}
    except c.CliError as e:
        if e.status == 400:  # a filter that cannot be read: the server says why
            c.fail(str(e).removeprefix("400: "))
        c.fail(str(e))
    if as_json:
        _print_json(out)
        return
    items = out.get("items") or []
    if not items:
        typer.echo("Nothing found.")
        return
    for h in items:
        kind = "result" if h.get("type") == "finding" else h.get("type")
        typer.echo(f"{kind}:{h.get('id')}  {h.get('title', '')}")
        snippet = re.sub(r"\s+", " ", str(h.get("snippet") or "")).strip()
        if snippet:
            typer.echo(f"  {snippet[:160]}")
        typer.echo(f"  {c.link(api, str(h.get('url') or ''))}")
    if (out.get("total") or 0) > len(items):
        typer.echo(f"{out['total']} hits; showing {len(items)}.")


# --------------------------------------------------------------------------- tasks


def _who_task(t: dict[str, Any]) -> str:
    a = t.get("assignee") or {}
    if not a:
        return ""
    user = (a.get("user") or {}).get("name") or a.get("name") or ""
    agent = (a.get("agent") or {}).get("name")
    return f"{agent} (for {user})" if agent else str(user)


@task_app.command("ls")
def task_ls(
    mine: Annotated[bool, typer.Option("--mine", help="Only tasks assigned to you")] = False,
    state: Annotated[
        str | None, typer.Option("--state", help="backlog, todo, doing, review, done (comma list)")
    ] = None,
    all_states: Annotated[bool, typer.Option("--all", help="Also done tasks")] = False,
    limit: Annotated[int, typer.Option(help="How many")] = 50,
    as_json: JsonOpt = False,
    project: c.ProjectOpt = None,
) -> None:
    """List open tasks (or --state, --all)."""
    api, slug = c.connection(project)
    params: dict[str, Any] = {"limit": max(1, min(limit, 200))}
    if state:
        bad = [s for s in state.split(",") if s.strip() and s.strip() not in TASK_STATES]
        if bad:
            c.fail(f"Unknown state {bad[0]!r}. Use: {', '.join(TASK_STATES)}")
        params["status"] = state
    elif not all_states:
        params["status"] = OPEN_TASK_STATES
    if mine:
        params["assignee"] = "me"
    out = c.call(lambda: api.get(c.proj(slug, "/tasks"), params=params)) or {}
    if as_json:
        _print_json(out)
        return
    items = out.get("items") or []
    if not items:
        typer.echo("No tasks.")
        return
    for t in items:
        who = _who_task(t)
        due = f"  due {t['due_date']}" if t.get("due_date") else ""
        typer.echo(
            f"#{t['number']:<4} [{t['status']}] {t['title']}{'  @' + who if who else ''}{due}"
        )


@task_app.command("add")
def task_add(
    title: Annotated[str, typer.Argument(help="What needs to be done")],
    body: Annotated[str, typer.Option("--body", "-m", help="Details (Markdown)")] = "",
    assign: Annotated[
        str | None, typer.Option("--assign", help="@handle, name, e-mail or agent; 'me' for you")
    ] = None,
    due: Annotated[str | None, typer.Option("--due", help="Due date, YYYY-MM-DD")] = None,
    state: Annotated[str, typer.Option("--state", help="backlog, todo, doing, review")] = "todo",
    links: Annotated[
        list[str] | None, typer.Option("--link", help="A related item, type:key (repeat)")
    ] = None,
    as_json: JsonOpt = False,
    project: c.ProjectOpt = None,
) -> None:
    """Add a task to the board."""
    if state not in TASK_STATES:
        c.fail(f"Unknown state {state!r}. Use: {', '.join(TASK_STATES)}")
    if due:
        try:
            date.fromisoformat(due)
        except ValueError:
            c.fail("--due takes a date like 2026-12-01")
    refs = [_ref(r, "--link") for r in links or []]
    api, slug = c.connection(project)
    payload: dict[str, Any] = {"title": title, "body": body, "status": state}
    if due:
        payload["due_date"] = due
    if assign:
        if assign.strip().lstrip("@").lower() == "me":
            me = c.call(lambda: api.get("/api/me")) or {}
            payload["assignee_user_id"] = (me.get("user") or {}).get("id")
            payload["assignee_agent_id"] = (me.get("agent") or {}).get("id")
        else:
            who = resolve_person(api, slug, assign)
            payload["assignee_user_id"] = who["user_id"]
            payload["assignee_agent_id"] = who["agent_id"]
    task = c.call(lambda: api.post(c.proj(slug, "/tasks"), json=payload))
    linked = _link_all(api, slug, {"type": "task", "id": str(task.get("id"))}, refs)
    if as_json:
        _print_json({**task, "links_added": linked})
        return
    if _queued_note(task):
        return
    typer.echo(f"Added task #{task['number']}: {task['title']}  "
               f"{c.link(api, f'/p/{slug}/tasks/{task["number"]}')}")  # fmt: skip


def _link_all(api: c.Api, slug: str, me: dict[str, str], refs: list[dict[str, str]]) -> list[str]:
    done = []
    for r in refs:
        try:
            api.post(
                c.proj(slug, "/links"),
                json={"src_type": me["type"], "src_id": me["id"], "rel": "relates",
                      "dst_type": r["type"], "dst_id": r["id"]},
            )  # fmt: skip
            done.append(f"{r['type']}:{r['id']}")
        except c.CliError as e:
            typer.secho(f"Could not link {r['type']}:{r['id']}: {e}", fg=typer.colors.YELLOW,
                        err=True)  # fmt: skip
    return done


def _task_key(value: str) -> str:
    return value.strip().lstrip("#")


@task_app.command("claim")
def task_claim(
    number: Annotated[str, typer.Argument(help="Task number, e.g. 12 or #12")],
    start: Annotated[bool, typer.Option("--start", help="Also move it to doing")] = True,
    as_json: JsonOpt = False,
    project: c.ProjectOpt = None,
) -> None:
    """Take a task: assign it to you (or this agent) and move it to doing."""
    api, slug = c.connection(project)
    key = _task_key(number)
    task = c.call(lambda: api.post(c.proj(slug, f"/tasks/{key}/claim"), json={"start": start}))
    if as_json:
        _print_json(task)
        return
    typer.echo(f"Claimed task #{task['number']} [{task['status']}]: {task['title']}")


@task_app.command("done")
def task_done(
    number: Annotated[str, typer.Argument(help="Task number, e.g. 12 or #12")],
    note_text: Annotated[
        str, typer.Option("--note", "-m", help="What was done (a comment on the task)")
    ] = "",
    as_json: JsonOpt = False,
    project: c.ProjectOpt = None,
) -> None:
    """Mark a task done (with an optional note as a comment).

    With a token that can only log work, the task cannot be moved; then this records that you
    finished it (like `cairn task state N done`), and a person moves it to done."""
    api, slug = c.connection(project)
    key = _task_key(number)
    try:
        task = api.request("PATCH", c.proj(slug, f"/tasks/{key}"), json={"status": "done"})
    except c.CliError as e:
        if e.status != 403 or "only log work" not in str(e):
            c.fail(str(e))
        state = c.call(
            lambda: api.post(
                c.proj(slug, f"/task-agent-state/{quote(key, safe='')}"),
                json={"state": "done", "note": note_text.strip()},
            )
        )
        if as_json:
            _print_json({"number": key, "moved": False, "agent_state": state})
            return
        typer.echo(
            f"Recorded: you finished task #{key}. This token can only log work, so the task "
            "stays where it is; a person moves it to done."
        )
        return
    comment = None
    if note_text.strip():
        try:
            comment = api.post(
                c.proj(slug, "/comments"),
                json={"target_type": "task", "target_id": task["id"], "body": note_text.strip()},
            )
        except c.CliError as e:
            typer.secho(f"The task is done, but the note was not saved: {e}",
                        fg=typer.colors.YELLOW, err=True)  # fmt: skip
    if as_json:
        _print_json({**task, "note": comment})
        return
    typer.echo(f"Done: task #{task['number']} {task['title']}")


@task_app.command("state")
def task_state(
    number: Annotated[str, typer.Argument(help="Task number, e.g. 12 or #12")],
    state: Annotated[str, typer.Argument(help="working, waiting, done or failed")],
    note_text: Annotated[
        str, typer.Option("--note", "-m", help="A short line, e.g. the question you wait on")
    ] = "",
    as_json: JsonOpt = False,
    project: c.ProjectOpt = None,
) -> None:
    """Say how your work on a task goes (working, waiting, done, failed). It does not move the
    task; the team sees it on the task. Works with a token that can only log work.
    MCP twin: update_task(state=...)."""
    if state not in AGENT_STATES:
        c.fail(f"Use one of: {', '.join(AGENT_STATES)}")
    api, slug = c.connection(project)
    key = _task_key(number)
    out = c.call(
        lambda: api.post(
            c.proj(slug, f"/task-agent-state/{quote(key, safe='')}"),
            json={"state": state, "note": note_text.strip()},
        )
    )
    if as_json:
        _print_json(out)
        return
    label = out.get("label") if isinstance(out, dict) else None
    typer.echo(f"Task #{key}: {label or state}")


# --------------------------------------------------------------------------- results


def result_add(
    claim: Annotated[str, typer.Argument(help="The claim, e.g. 'The new loss lowers RMSE 4%'")],
    evidence: Annotated[
        list[str] | None, typer.Option("--evidence", "-e", help="Evidence: run:<id> ... (repeat)")
    ] = None,
    body: Annotated[str, typer.Option("--body", "-m", help="Details (Markdown)")] = "",
    group: Annotated[
        str | None, typer.Option("--group", help="With --best: take the best run of this group")
    ] = None,
    best: Annotated[
        str | None,
        typer.Option("--best", help="With --group: the metric to pick by; '-' first for higher"),
    ] = None,
    outcome: Annotated[
        str, typer.Option("--outcome", help="positive, negative (it did not work), mixed")
    ] = "positive",
    request_check: Annotated[
        list[str] | None,
        typer.Option("--request-check", help="Ask this person to check it, @handle (repeat)"),
    ] = None,
    as_json: JsonOpt = False,
    project: c.ProjectOpt = None,
) -> None:
    """Share a result as a draft with its evidence (a person shares it; another person checks
    it). With --group G --best val_rmse, the best run of the group is the evidence."""
    refs = [_ref(r, "--evidence") for r in evidence or []]
    if bool(group) != bool(best):
        c.fail("Use --group and --best together, e.g. --group sweep-3 --best val_rmse")
    api, slug = c.connection(project)
    if group and best:
        metric = best.lstrip("-")
        sort = f"metric:{metric}"
        page = (
            c.call(
                lambda: api.get(
                    c.proj(slug, "/runs"),
                    params={"group": group, "status": "done", "sort": sort, "limit": 200},
                )
            )
            or {}
        )
        rows = [r for r in page.get("items") or []
                if isinstance((r.get("metrics") or {}).get(metric), int | float)]  # fmt: skip
        if not rows:
            c.fail(f"No done run in group {group!r} has the metric {metric!r}.")
        higher = best.startswith("-")
        pick = (max if higher else min)(rows, key=lambda r: r["metrics"][metric])
        refs.append({"type": "run", "id": pick["id"]})
        typer.secho(f"Best run of {group} by {metric}: {pick['name']} "
                    f"({metric} {pick['metrics'][metric]})", fg=typer.colors.BLUE, err=True)  # fmt: skip
    payload = {
        "title": claim,
        "body": body,
        "status": "draft",
        "outcome": outcome,
        "evidence": refs,
    }
    reviewers = [resolve_person(api, slug, h)["user_id"] for h in request_check or []]
    res = c.call(lambda: api.post(c.proj(slug, "/findings"), json=payload))
    checked = None
    if reviewers:
        try:
            checked = api.post(
                c.proj(slug, f"/findings/{res['id']}/request-check"),
                json={"user_ids": reviewers},
            )
        except c.CliError as e:
            typer.secho(f"The result is saved, but the check request failed: {e}",
                        fg=typer.colors.YELLOW, err=True)  # fmt: skip
    if as_json:
        _print_json({**res, "check_requested": bool(checked)})
        return
    if _queued_note(res):
        return
    note_ = "" if refs else " (no evidence: it stays a draft)"
    typer.echo(f"Result (draft){note_}: {res['title']}  "
               f"{c.link(api, f'/p/{slug}/results/{res["id"]}')}")  # fmt: skip
    if checked:
        typer.echo(f"Check requested from {len(reviewers)} person(s).")


# --------------------------------------------------------------------------- decisions


def decide(
    title: Annotated[str, typer.Argument(help="Short name of the decision")],
    why: Annotated[str, typer.Option("--why", "-m", help="Why a decision was needed")] = "",
    decision: Annotated[
        str, typer.Option("--decision", "-d", help="What was decided (default: the title)")
    ] = "",
    alternatives: Annotated[str, typer.Option(help="Options considered and why not")] = "",
    links: Annotated[
        list[str] | None, typer.Option("--link", help="A related item, type:key (repeat)")
    ] = None,
    proposed: Annotated[
        bool, typer.Option("--proposed", help="Only propose it (a person accepts it)")
    ] = False,
    as_json: JsonOpt = False,
    project: c.ProjectOpt = None,
) -> None:
    """Record a decision with its reason. From an agent token it is proposed and waits in
    To approve (as the MCP tool record_decision); from a person it is accepted."""
    refs = [_ref(r, "--link") for r in links or []]
    api, slug = c.connection(project)
    status = "proposed"
    if not proposed:
        try:
            me = api.get("/api/me") or {}
            status = "proposed" if me.get("agent") else "accepted"
        except c.CliError:
            status = "proposed"
    payload = {
        "title": title,
        "context": why,
        "decision": decision or title,
        "alternatives": alternatives,
        "status": status,
        "links": [f"{r['type']}:{r['id']}" for r in refs],
    }
    d = c.call(lambda: api.post(c.proj(slug, "/decisions"), json=payload))
    if as_json:
        _print_json(d)
        return
    if _queued_note(d):
        return
    state = d.get("status", status)
    where = " (proposed: waits in To approve)" if state == "proposed" else f" ({state})"
    typer.echo(f"Decision D{d.get('number')}{where}: {d.get('title')}  "
               f"{c.link(api, f'/p/{slug}/decisions/{d.get("number")}')}")  # fmt: skip


# --------------------------------------------------------------------------- steps


def step_start(
    title: Annotated[str, typer.Argument(help="What you start")],
    why: Annotated[str, typer.Option("--why", "-m", help="Why")] = "",
    stage: Annotated[str, typer.Option(help="Lifecycle stage")] = "other",
    inputs: Annotated[
        list[str] | None, typer.Option("--in", help="Input: type:key or a path (repeat)")
    ] = None,
    env_file: Annotated[
        Path | None,
        typer.Option("--env-file", help="Append `export CAIRN_STEP=<id>` to this file"),
    ] = None,
    as_json: JsonOpt = False,
    project: c.ProjectOpt = None,
) -> None:
    """Start a step (status running) and print its id. Finish it with: cairn step finish."""
    if stage not in c.STAGES:
        c.fail(f"Unknown stage {stage!r}. Use one of: {', '.join(c.STAGES)}")
    api, slug = c.connection(project)
    in_refs, in_paths = c.resolve_io(api, slug, inputs or [])
    how = ""
    if in_paths:
        how = "Inputs (not in Cairn):\n" + "\n".join(f"- `{p}`" for p in in_paths)
    body: dict[str, Any] = {
        "stage": stage,
        "title": title,
        "why": why,
        "how": how,
        "source": "cli",
        "inputs": in_refs,
        "started_at": c._now(),
        **_git_fields(Path.cwd()),
    }
    if os.environ.get("CAIRN_RUN_ID"):
        body["run_id"] = os.environ["CAIRN_RUN_ID"]
    step = c.call(lambda: api.post(c.proj(slug, "/steps/start"), json=body))
    sid = str(step["id"])
    _remember_step(slug, sid)
    if env_file is not None:
        with open(env_file, "a", encoding="utf-8") as fh:
            fh.write(f"export CAIRN_STEP={sid}\n")
    if as_json:
        _print_json(step)
        return
    _queued_note(step)
    typer.echo(sid)
    if not step.get("offline"):
        typer.secho(f"Started: {step.get('title')}  {c.link(api, f'/p/{slug}/steps/{sid}')}",
                    fg=typer.colors.BLUE, err=True)  # fmt: skip
        c._warn_open_issues(api, step)


def step_finish(
    step_id: Annotated[
        str | None, typer.Argument(help="The step id (default: $CAIRN_STEP, or --last)")
    ] = None,
    last: Annotated[
        bool,
        typer.Option(
            "--last",
            help="The last step started here; if none, the newest started on this machine",
        ),
    ] = False,
    status: Annotated[str, typer.Option(help="done, failed or abandoned")] = "done",
    outcome: Annotated[str, typer.Option("--outcome", "-o", help="What came out of it")] = "",
    outputs: Annotated[
        list[str] | None, typer.Option("--out", help="Output: type:key (repeat)")
    ] = None,
    as_json: JsonOpt = False,
    project: c.ProjectOpt = None,
) -> None:
    """Finish a step that `cairn step start` (or start_step) began."""
    if status not in ("done", "failed", "abandoned"):
        c.fail("--status is done, failed or abandoned")
    api, slug = c.connection(project)
    sid = (
        step_id
        or (None if last else os.environ.get("CAIRN_STEP"))
        or _last_step(slug, anywhere=last)
    )
    if not sid:
        c.fail(
            "Which step? Give the id (cairn step start prints it), set $CAIRN_STEP, or use "
            "--last for the newest step started on this machine."
        )
    out_refs = [_ref(r, "--out") for r in outputs or []]
    body: dict[str, Any] = {"status": status, "ended_at": c._now(), "outputs": out_refs}
    if outcome:
        body["outcome"] = outcome
    step = c.call(lambda: api.post(c.proj(slug, f"/steps/{sid}/finish"), json=body))
    if as_json:
        _print_json(step)
        return
    if _queued_note(step):
        return
    typer.echo(f"Step {step.get('status')}: {step.get('title')}  "
               f"{c.link(api, f'/p/{slug}/steps/{sid}')}")  # fmt: skip


# --------------------------------------------------------------------------- open


def open_(
    ref: Annotated[str, typer.Argument(help="The item, e.g. run:<id>, result:<id>, issue:3")],
    browser: Annotated[bool, typer.Option("--browser", help="Open it in the web browser")] = False,
    as_json: JsonOpt = False,
    project: c.ProjectOpt = None,
) -> None:
    """Print the web address of an item (and open it with --browser)."""
    kind, sep, key = ref.partition(":")
    if not sep or not kind or not key:
        c.fail('Give the item as type:key, for example "run:<id>" or "issue:3".')
    api, slug = c.connection(project)
    info = (
        c.call(
            lambda: api.get(c.proj(slug, f"/entities/{quote(kind, safe='')}/{quote(key, safe='')}"))
        )
        or {}
    )
    url = c.link(api, str(info.get("url") or ""))
    if as_json:
        _print_json({**info, "url": url})
        return
    typer.echo(url)
    if browser:
        import webbrowser

        webbrowser.open(url)


# --------------------------------------------------------------------------- register


def _sub_app(app: typer.Typer, name: str, fallback: typer.Typer) -> typer.Typer:
    """The sub-app `name` mounted on `app` (not a second module copy's under `python -m`)."""
    for group in getattr(app, "registered_groups", []):
        if group.name == name and group.typer_instance is not None:
            return group.typer_instance
    return fallback


# a search word that looks like a negated filter or a word with a colon ("-is:open", "-run:x")
_DASH_WORD = re.compile(r"^-[A-Za-z][\w-]*:")


class _SearchCommand(typer.core.TyperCommand):
    """`cairn search`: "-is:open" is a search word, not an unknown option. Such words go after
    "--", so the server answers them like the web box and MCP do (a filter cannot be negated)."""

    def parse_args(self, ctx: Any, args: list[str]) -> list[str]:
        cut = args.index("--") if "--" in args else len(args)
        head, tail = args[:cut], args[cut + 1 :]
        dashed = [a for a in head if _DASH_WORD.match(a)]
        if dashed:
            args = [*(a for a in head if not _DASH_WORD.match(a)), "--", *dashed, *tail]
        return super().parse_args(ctx, args)


def register(app: typer.Typer) -> None:
    """Add the daily commands to the `cairn` app (called by cli._register_optional)."""
    app.command("note")(note)
    app.command("search", cls=_SearchCommand)(search)
    app.add_typer(task_app, name="task")
    result_app = _sub_app(app, "result", c.result_app)
    step_app = _sub_app(app, "step", c.step_app)
    if not any(cmd.name == "add" for cmd in result_app.registered_commands):
        result_app.command("add")(result_add)
    app.command("decide")(decide)
    if not any(cmd.name == "start" for cmd in step_app.registered_commands):
        step_app.command("start")(step_start)
        step_app.command("finish")(step_finish)
    app.command("open")(open_)
