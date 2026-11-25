"""Module D (tasks): tasks router. Prefix: /api/projects/{slug}/tasks

Routes:
  GET    ""                 list; filters: status, priority, stage, assignee (id | me | none),
                            assignee_kind (user | agent), label, source_meeting, due (overdue | week),
                            q, sort (board | number | updated | due | priority), limit, offset
  POST   ""                 create (TaskIn)
  GET    "/assignees"       members and their agents (who a task can be assigned to)
  GET    "/stats"           counts by status, open, overdue, mine
  GET    "/{key}"           one task (key = number or id)
  PATCH  "/{key}"           change fields (TaskPatch; send null to clear a field)
  POST   "/{key}/move"      move on the board (status + position or neighbours)
  POST   "/{key}/claim"     assign to me (or to my agent)
  DELETE "/{key}"           delete

Service functions (create_task, update_task, move_task, claim_task, task_out, tasks_out) do the
permission-free part of each write (change -> record_event -> index_entity) and do not commit.
Other modules (MCP, meetings extract) can call them after their own permission check.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from cairn import search
from cairn.auth import Actor
from cairn.db import (
    PageParams,
    apply_text_filter,
    existing_by_client_key,
    get_or_404,
    next_number,
    page_params,
)
from cairn.enums import status_word
from cairn.events import record_event
from cairn.links import remove_links_of
from cairn.models.core import Agent, Membership, Project, User
from cairn.models.docs import Comment, Meeting
from cairn.models.tasks import Task
from cairn.permissions import ProjectContext, project_dep
from cairn.schemas.core import Page, UserRef
from cairn.schemas.tasks import (
    AssigneeAgent,
    AssigneesOut,
    MeetingRef,
    TaskClaimIn,
    TaskIn,
    TaskMoveIn,
    TaskOut,
    TaskPatch,
    TaskStatsOut,
)

router = APIRouter(tags=["tasks"])

GAP = 1024.0
STATUSES = ("backlog", "todo", "doing", "review", "done")
OPEN_STATUSES = ("backlog", "todo", "doing", "review")
PRIORITY_RANK = {"high": 0, "normal": 1, "low": 2}


# --------------------------------------------------------------------------- helpers


def _split(value: str | None) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


def _label(task: Task) -> str:
    return f'#{task.number} "{task.title}"'


def _index(db: Session, task: Task) -> None:
    body = task.body or ""
    if task.labels:
        body = f"{body}\n\nLabels: {', '.join(task.labels)}"
    search.index_entity(db, task.project_id, "task", task.id, f"#{task.number} {task.title}", body)


def _sync_mentions(db: Session, project: Project, actor: Actor, task: Task) -> None:
    """Turn [[wikilinks]] in the body into `mentions` links (cairn.wikilinks, module C)."""
    from cairn.wikilinks import sync_mentions

    with db.begin_nested():
        sync_mentions(db, project.id, actor, ("task", task.id), task.body or "")


def _is_member(db: Session, project_id: str, user_id: str) -> bool:
    return (
        db.scalar(
            select(Membership.id).where(
                Membership.project_id == project_id, Membership.user_id == user_id
            )
        )
        is not None
    )


def resolve_assignee(
    db: Session, project: Project, user_id: str | None, agent_id: str | None
) -> tuple[str | None, str | None]:
    """Check an assignee and return (user_id, agent_id). An agent always comes with its owner."""
    if agent_id:
        agent = db.get(Agent, agent_id)
        if agent is None or not _is_member(db, project.id, agent.owner_user_id):
            raise HTTPException(422, "This agent cannot be assigned in this project")
        if user_id and user_id != agent.owner_user_id:
            raise HTTPException(422, "The agent must act for its own user")
        return agent.owner_user_id, agent.id
    if user_id:
        if not _is_member(db, project.id, user_id):
            raise HTTPException(422, "The assignee must be a member of this project")
        return user_id, None
    return None, None


def _assignee_name(db: Session, user_id: str | None, agent_id: str | None) -> str:
    if user_id is None and agent_id is None:
        return "nobody"
    user = db.get(User, user_id) if user_id else None
    agent = db.get(Agent, agent_id) if agent_id else None
    if agent is not None:
        return f"{agent.name} (for {user.name if user else 'someone'})"
    return user.name if user else "someone"


def _check_meeting(db: Session, project: Project, meeting_id: str | None) -> str | None:
    if not meeting_id:
        return None
    meeting = db.get(Meeting, meeting_id)
    if meeting is None or meeting.project_id != project.id:
        raise HTTPException(422, "Source meeting not found in this project")
    return meeting.id


def _column(db: Session, project_id: str, status: str, exclude_id: str | None) -> list[Task]:
    stmt = select(Task).where(Task.project_id == project_id, Task.status == status)
    if exclude_id:
        stmt = stmt.where(Task.id != exclude_id)
    return list(db.scalars(stmt.order_by(Task.position, Task.number)))


def _place(
    db: Session,
    project_id: str,
    status: str,
    moving_id: str | None,
    after_id: str | None = None,
    before_id: str | None = None,
) -> float:
    """Position for a task inserted into a column after/before a neighbour (default: at the end).
    Re-spaces the column when there is no room left between two neighbours."""
    col = _column(db, project_id, status, moving_id)
    idx = len(col)
    ids = [t.id for t in col]
    if after_id:
        if after_id not in ids:
            raise HTTPException(422, "after_id is not a task in that column")
        idx = ids.index(after_id) + 1
    elif before_id:
        if before_id not in ids:
            raise HTTPException(422, "before_id is not a task in that column")
        idx = ids.index(before_id)
    prev = col[idx - 1].position if idx > 0 else None
    nxt = col[idx].position if idx < len(col) else None
    if prev is None and nxt is None:
        return GAP
    if prev is None:
        assert nxt is not None
        return nxt - GAP
    if nxt is None:
        return prev + GAP
    if nxt - prev > 1e-6:
        return (prev + nxt) / 2
    for i, t in enumerate(col):
        t.position = (i + (1 if i < idx else 2)) * GAP
    return (idx + 1) * GAP


def tasks_out(db: Session, rows: list[Task]) -> list[TaskOut]:
    """Response models for many tasks, with comment counts and source meetings in two queries."""
    if not rows:
        return []
    ids = [t.id for t in rows]
    counts = dict(
        db.execute(
            select(Comment.target_id, func.count())
            .where(Comment.target_type == "task", Comment.target_id.in_(ids))
            .group_by(Comment.target_id)
        ).all()
    )
    meeting_ids = {t.source_meeting_id for t in rows if t.source_meeting_id}
    meetings = (
        {m.id: m for m in db.scalars(select(Meeting).where(Meeting.id.in_(meeting_ids)))}
        if meeting_ids
        else {}
    )
    out = []
    for t in rows:
        item = TaskOut.model_validate(t)
        item.comment_count = int(counts.get(t.id, 0))
        m = meetings.get(t.source_meeting_id or "")
        if m is not None:
            item.source_meeting = MeetingRef(
                id=m.id, title=m.title or f"Meeting {m.date.isoformat()}", date=m.date
            )
        out.append(item)
    return out


def task_out(db: Session, task: Task) -> TaskOut:
    return tasks_out(db, [task])[0]


# --------------------------------------------------------------------------- services


def create_task(db: Session, project: Project, actor: Actor, data: TaskIn) -> Task:
    """Create a task (no permission check, no commit)."""
    user_id, agent_id = resolve_assignee(db, project, data.assignee_user_id, data.assignee_agent_id)
    task = Task(
        project_id=project.id,
        number=next_number(db, Task, project.id),
        title=data.title,
        body=data.body,
        status=data.status,
        priority=data.priority,
        stage=data.stage,
        due_date=data.due_date,
        labels=list(data.labels),
        assignee_user_id=user_id,
        assignee_agent_id=agent_id,
        source_meeting_id=_check_meeting(db, project, data.source_meeting_id),
        position=0.0,
        client_key=data.client_key,
        **actor.creator_fields(),
    )
    task.position = (
        data.position if data.position is not None else _place(db, project.id, data.status, None)
    )
    db.add(task)
    db.flush()
    record_event(
        db,
        project.id,
        actor,
        "task.created",
        "task",
        task.id,
        f"Created task {_label(task)}",
        {
            "number": task.number,
            "title": task.title,
            "status": task.status,
            "priority": task.priority,
            "stage": task.stage,
            "assignee_user_id": task.assignee_user_id,
            "assignee_agent_id": task.assignee_agent_id,
            "source_meeting_id": task.source_meeting_id,
        },
    )
    _index(db, task)
    _sync_mentions(db, project, actor, task)
    return task


def _record_assignment(
    db: Session,
    project: Project,
    actor: Actor,
    task: Task,
    old: tuple[str | None, str | None],
    claimed: bool = False,
) -> None:
    db.expire(task, ["assignee_user", "assignee_agent"])  # reload the viewonly relationships
    new = (task.assignee_user_id, task.assignee_agent_id)
    name = _assignee_name(db, *new)
    if claimed:
        summary = f"{name} claimed task {_label(task)}"
    elif new == (None, None):
        summary = f"Unassigned task {_label(task)}"
    else:
        summary = f"Assigned task {_label(task)} to {name}"
    record_event(
        db,
        project.id,
        actor,
        "task.assigned",
        "task",
        task.id,
        summary,
        {
            "number": task.number,
            "assignee_user_id": new[0],
            "assignee_agent_id": new[1],
            "previous_user_id": old[0],
            "previous_agent_id": old[1],
            "claimed": claimed,
            "stage": task.stage,
        },
    )


def _record_move(db: Session, project: Project, actor: Actor, task: Task, old_status: str) -> None:
    if old_status != task.status:
        summary = f"Moved task {_label(task)} from {status_word(old_status)} to {status_word(task.status)}"
    else:
        summary = f"Reordered task {_label(task)} in {status_word(task.status)}"
    record_event(
        db,
        project.id,
        actor,
        "task.moved",
        "task",
        task.id,
        summary,
        {
            "number": task.number,
            "from": old_status,
            "to": task.status,
            "position": task.position,
            "stage": task.stage,
        },
    )


def update_task(db: Session, project: Project, actor: Actor, task: Task, patch: TaskPatch) -> Task:
    """Apply a patch. Records task.assigned / task.moved / task.updated as needed. No commit."""
    sent = patch.model_fields_set
    changes: dict[str, list[Any]] = {}
    old_status = task.status
    old_assignee = (task.assignee_user_id, task.assignee_agent_id)

    for field in ("title", "body", "priority"):
        if field in sent:
            value = getattr(patch, field)
            if value is None:
                raise HTTPException(422, f"{field} cannot be null")
            if value != getattr(task, field):
                # long text is not copied into the log; the event says that it changed
                changes[field] = ["…", "…"] if field == "body" else [getattr(task, field), value]
                setattr(task, field, value)
    for field in ("stage", "due_date"):
        if field in sent and getattr(patch, field) != getattr(task, field):
            old, new = getattr(task, field), getattr(patch, field)
            changes[field] = [str(old) if old else None, str(new) if new else None]
            setattr(task, field, new)
    if "labels" in sent:
        labels = patch.labels or []
        if labels != list(task.labels or []):
            changes["labels"] = [list(task.labels or []), labels]
            task.labels = labels
    if "source_meeting_id" in sent:
        mid = _check_meeting(db, project, patch.source_meeting_id)
        if mid != task.source_meeting_id:
            changes["source_meeting_id"] = [task.source_meeting_id, mid]
            task.source_meeting_id = mid

    if "assignee_user_id" in sent or "assignee_agent_id" in sent:
        user_id = patch.assignee_user_id if "assignee_user_id" in sent else None
        agent_id = patch.assignee_agent_id if "assignee_agent_id" in sent else None
        if "assignee_user_id" not in sent and agent_id is None:
            user_id = task.assignee_user_id  # only the agent was cleared: keep the user
        task.assignee_user_id, task.assignee_agent_id = resolve_assignee(
            db, project, user_id, agent_id
        )

    moved = False
    if "status" in sent and patch.status is not None and patch.status != task.status:
        task.status = patch.status
        task.position = (
            patch.position
            if patch.position is not None
            else _place(db, project.id, task.status, task.id)
        )
        moved = True
    elif "position" in sent and patch.position is not None and patch.position != task.position:
        task.position = patch.position
        moved = True

    db.flush()
    if (task.assignee_user_id, task.assignee_agent_id) != old_assignee:
        _record_assignment(db, project, actor, task, old_assignee)
    if moved:
        _record_move(db, project, actor, task, old_status)
    if changes:
        fields = ", ".join(changes)
        record_event(
            db,
            project.id,
            actor,
            "task.updated",
            "task",
            task.id,
            f"Updated task {_label(task)} ({fields})",
            {"number": task.number, "changes": changes, "stage": task.stage},
        )
        _index(db, task)
        if "body" in changes:
            _sync_mentions(db, project, actor, task)
    return task


def move_task(db: Session, project: Project, actor: Actor, task: Task, data: TaskMoveIn) -> Task:
    old_status = task.status
    old_position = task.position
    if data.position is not None:
        position = data.position
    else:
        position = _place(db, project.id, data.status, task.id, data.after_id, data.before_id)
    if data.status == old_status and position == old_position:
        return task
    task.status = data.status
    task.position = position
    db.flush()
    _record_move(db, project, actor, task, old_status)
    return task


def claim_task(db: Session, project: Project, actor: Actor, task: Task, data: TaskClaimIn) -> Task:
    """Assign to the actor (or one of the actor's agents). No permission check, no commit."""
    if actor.user is None:
        raise HTTPException(401, "Please log in to claim a task")
    if data.agent_id and data.agent_id != actor.agent_id:
        agent = db.get(Agent, data.agent_id)
        if agent is None or agent.owner_user_id != actor.user.id:
            raise HTTPException(422, "You can only assign a task to your own agents")
        new = (actor.user.id, agent.id)
    else:
        new = (actor.user.id, actor.agent_id)
    old = (task.assignee_user_id, task.assignee_agent_id)
    old_status = task.status
    if new != old:
        task.assignee_user_id, task.assignee_agent_id = new
        db.flush()
        _record_assignment(db, project, actor, task, old, claimed=True)
    if data.start and task.status in ("backlog", "todo"):
        task.status = "doing"
        task.position = _place(db, project.id, "doing", task.id)
        db.flush()
        _record_move(db, project, actor, task, old_status)
    return task


def delete_task(db: Session, project: Project, actor: Actor, task: Task) -> None:
    record_event(
        db,
        project.id,
        actor,
        "task.deleted",
        "task",
        task.id,
        f"Deleted task {_label(task)}",
        {"number": task.number, "title": task.title, "status": task.status, "stage": task.stage},
    )
    search.remove_entity(db, "task", task.id)
    remove_links_of(db, ("task", task.id))
    db.delete(task)
    db.flush()


# --------------------------------------------------------------------------- routes


@router.get("", response_model=Page[TaskOut])
def list_tasks(
    status: str | None = Query(None, description="comma-separated statuses"),
    priority: str | None = Query(None, description="comma-separated priorities"),
    stage: str | None = Query(None, description="comma-separated stages"),
    assignee: str | None = Query(None, description="user id, agent id, 'me' or 'none'"),
    assignee_kind: str | None = Query(None, pattern="^(user|agent)$"),
    label: str | None = None,
    source_meeting: str | None = None,
    due: str | None = Query(None, pattern="^(overdue|week|any|none)$"),
    sort: str = Query("board", pattern="^(board|number|-number|updated|due|priority)$"),
    page: PageParams = Depends(page_params),
    ctx: ProjectContext = Depends(project_dep("viewer", "tasks")),
) -> Page[TaskOut]:
    db, project = ctx.db, ctx.project
    stmt = select(Task).where(Task.project_id == project.id)
    if statuses := _split(status):
        stmt = stmt.where(Task.status.in_(statuses))
    if priorities := _split(priority):
        stmt = stmt.where(Task.priority.in_(priorities))
    if stages := _split(stage):
        stmt = stmt.where(Task.stage.in_(stages))
    if assignee == "none":
        stmt = stmt.where(Task.assignee_user_id.is_(None), Task.assignee_agent_id.is_(None))
    elif assignee == "me":
        if ctx.actor.user_id is None:
            stmt = stmt.where(Task.id.is_(None))
        else:
            stmt = stmt.where(Task.assignee_user_id == ctx.actor.user_id)
    elif assignee:
        stmt = stmt.where(
            or_(Task.assignee_user_id == assignee, Task.assignee_agent_id == assignee)
        )
    if assignee_kind == "agent":
        stmt = stmt.where(Task.assignee_agent_id.is_not(None))
    elif assignee_kind == "user":
        stmt = stmt.where(Task.assignee_user_id.is_not(None), Task.assignee_agent_id.is_(None))
    if source_meeting:
        stmt = stmt.where(Task.source_meeting_id == source_meeting)
    today = date.today()
    if due == "overdue":
        stmt = stmt.where(Task.due_date < today, Task.status != "done")
    elif due == "week":
        stmt = stmt.where(Task.due_date >= today, Task.due_date <= today + timedelta(days=7))
    elif due == "any":
        stmt = stmt.where(Task.due_date.is_not(None))
    elif due == "none":
        stmt = stmt.where(Task.due_date.is_(None))
    stmt = apply_text_filter(stmt, page.q, Task.title, Task.body)

    if sort == "board":
        status_rank = case({s: i for i, s in enumerate(STATUSES)}, value=Task.status, else_=99)
        stmt = stmt.order_by(status_rank, Task.position, Task.number)
    elif sort == "number":
        stmt = stmt.order_by(Task.number)
    elif sort == "-number":
        stmt = stmt.order_by(Task.number.desc())
    elif sort == "updated":
        stmt = stmt.order_by(Task.updated_at.desc(), Task.number.desc())
    elif sort == "due":
        stmt = stmt.order_by(Task.due_date.is_(None), Task.due_date, Task.number)
    elif sort == "priority":
        prio = case(PRIORITY_RANK, value=Task.priority, else_=9)
        stmt = stmt.order_by(prio, Task.number)

    if label:
        # labels are a JSON list; filter in Python for portability (SQLite and Postgres)
        wanted = label.strip().lower()
        matched = [t for t in db.scalars(stmt) if wanted in (t.labels or [])]
        total = len(matched)
        rows = matched[page.offset : page.offset + page.limit]
    else:
        total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
        rows = list(db.scalars(stmt.limit(page.limit).offset(page.offset)))
    return Page(items=tasks_out(db, rows), total=total)


@router.post("", response_model=TaskOut, status_code=201)
def create_task_route(
    data: TaskIn, ctx: ProjectContext = Depends(project_dep("editor", "tasks"))
) -> TaskOut:
    old = existing_by_client_key(ctx.db, Task, ctx.project, ctx.actor, data.client_key)
    if old is not None:  # a retry with the same client_key: no second task
        return task_out(ctx.db, old)
    if ctx.actor.log_only and data.status == "done":  # like MCP create_task
        raise HTTPException(403, "With this token you cannot create a task as done.")
    task = create_task(ctx.db, ctx.project, ctx.actor, data)
    ctx.db.commit()
    return task_out(ctx.db, task)


@router.get("/assignees", response_model=AssigneesOut)
def list_assignees(ctx: ProjectContext = Depends(project_dep("viewer", "tasks"))) -> AssigneesOut:
    db, project = ctx.db, ctx.project
    users = list(
        db.scalars(
            select(User)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.project_id == project.id)
            .order_by(User.name)
        )
    )
    user_ids = [u.id for u in users]
    agents = (
        list(
            db.scalars(select(Agent).where(Agent.owner_user_id.in_(user_ids)).order_by(Agent.name))
        )
        if user_ids
        else []
    )
    return AssigneesOut(
        users=[UserRef(id=u.id, name=u.name) for u in users],
        agents=[
            AssigneeAgent(
                id=a.id,
                name=a.name,
                kind=a.kind,
                owner=UserRef(id=a.owner.id, name=a.owner.name),
            )
            for a in agents
        ],
    )


@router.get("/stats", response_model=TaskStatsOut)
def task_stats(ctx: ProjectContext = Depends(project_dep("viewer", "tasks"))) -> TaskStatsOut:
    db, project = ctx.db, ctx.project
    by_status = {s: 0 for s in STATUSES}
    for st, n in db.execute(
        select(Task.status, func.count()).where(Task.project_id == project.id).group_by(Task.status)
    ).all():
        by_status[st] = int(n)
    overdue = (
        db.scalar(
            select(func.count()).where(
                Task.project_id == project.id,
                Task.status != "done",
                Task.due_date < date.today(),
            )
        )
        or 0
    )
    mine = 0
    if ctx.actor.user_id:
        mine = (
            db.scalar(
                select(func.count()).where(
                    Task.project_id == project.id,
                    Task.status != "done",
                    Task.assignee_user_id == ctx.actor.user_id,
                )
            )
            or 0
        )
    return TaskStatsOut(
        by_status=by_status,
        open=sum(by_status[s] for s in OPEN_STATUSES),
        overdue=int(overdue),
        mine=int(mine),
    )


@router.get("/{key}", response_model=TaskOut)
def get_task(key: str, ctx: ProjectContext = Depends(project_dep("viewer", "tasks"))) -> TaskOut:
    task = get_or_404(ctx.db, Task, ctx.project.id, key, "Task")
    return task_out(ctx.db, task)


# A commenter (or a viewer) who is the assignee of a task may move their own task on the
# board (status and position), for example a task from meeting minutes. Everything else
# about tasks needs the editor role.
ASSIGNEE_FIELDS = frozenset({"status", "position"})


def _editor_or_assignee(ctx: ProjectContext, task: Task, fields: set[str]) -> None:
    from cairn.enums import ROLE_RANK

    if ROLE_RANK.get(ctx.role or "", 0) >= ROLE_RANK["editor"]:
        return
    own = (
        ctx.actor.user_id is not None
        and ctx.actor.agent is None
        and task.assignee_user_id == ctx.actor.user_id
        and ROLE_RANK.get(ctx.role or "", 0) >= ROLE_RANK["commenter"]
    )
    if own and fields <= ASSIGNEE_FIELDS:
        return
    if own:
        raise HTTPException(
            403,
            "As the assignee you can change the status of this task; other changes need "
            "the editor role in this project",
        )
    raise HTTPException(403, "You need the editor role in this project")


@router.patch("/{key}", response_model=TaskOut)
def patch_task(
    key: str, patch: TaskPatch, ctx: ProjectContext = Depends(project_dep("commenter", "tasks"))
) -> TaskOut:
    task = get_or_404(ctx.db, Task, ctx.project.id, key, "Task")
    _editor_or_assignee(ctx, task, set(patch.model_dump(exclude_unset=True)))
    update_task(ctx.db, ctx.project, ctx.actor, task, patch)
    ctx.db.commit()
    return task_out(ctx.db, task)


@router.post("/{key}/move", response_model=TaskOut)
def move_task_route(
    key: str, data: TaskMoveIn, ctx: ProjectContext = Depends(project_dep("commenter", "tasks"))
) -> TaskOut:
    task = get_or_404(ctx.db, Task, ctx.project.id, key, "Task")
    _editor_or_assignee(ctx, task, {"status", "position"})
    move_task(ctx.db, ctx.project, ctx.actor, task, data)
    ctx.db.commit()
    return task_out(ctx.db, task)


@router.post("/{key}/claim", response_model=TaskOut)
def claim_task_route(
    key: str,
    data: TaskClaimIn | None = None,
    ctx: ProjectContext = Depends(project_dep("editor", "tasks")),
) -> TaskOut:
    task = get_or_404(ctx.db, Task, ctx.project.id, key, "Task")
    if ctx.actor.log_only:  # like MCP claim_task without force: never take someone else's task
        other_user = task.assignee_user_id not in (None, ctx.actor.user_id)
        other_agent = (
            task.assignee_agent_id is not None and task.assignee_agent_id != ctx.actor.agent_id
        )
        if other_user or other_agent:
            raise HTTPException(
                403, f"Task #{task.number} is assigned to someone else. Ask its owner first."
            )
    claim_task(ctx.db, ctx.project, ctx.actor, task, data or TaskClaimIn())
    ctx.db.commit()
    return task_out(ctx.db, task)


@router.delete("/{key}", status_code=204)
def delete_task_route(
    key: str, ctx: ProjectContext = Depends(project_dep("editor", "tasks"))
) -> None:
    task = get_or_404(ctx.db, Task, ctx.project.id, key, "Task")
    delete_task(ctx.db, ctx.project, ctx.actor, task)
    ctx.db.commit()
