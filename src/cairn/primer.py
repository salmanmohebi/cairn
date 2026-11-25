"""Newcomer primer (0.2.0, plan section 5 item 4): a short "New here?" view of a project.

For a person or an agent with no earlier event in the project (joining does not count), the
briefing adds this primer; `briefing(primer=true)` (MCP), `GET /briefing?detail=primer` (REST)
and the "New here?" card on Home show it on request. It is at most `MAX_LINES` lines:

  Start here (first paragraph), key decisions, datasets in use, the best run per group,
  open issues, and the last 7 days.

It reads only: no event, no session, no write. A guest sees only what is shared with them
(the same Visibility as the Home status).
"""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from cairn.auth import Actor
from cairn.config import public_base_url
from cairn.db import utcnow
from cairn.models import Event, Issue, Project
from cairn.permissions import visibility_for

MAX_LINES = 20
RECENT_DAYS = 7
JOIN_KINDS = ("member.",)  # joining (or a role change by someone else) is not "earlier work"


def _short(text: Any, n: int) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[: n - 1].rstrip() + "…"


def _plain(text: str) -> str:
    """Markdown → one plain line (no **, links, headings or list marks)."""
    t = re.sub(r"\[\[([^\]|]+)\|?([^\]]*)\]\]", lambda m: m.group(2) or m.group(1), text or "")
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"[*_`#>]+", "", t)
    return " ".join(t.split())


def first_paragraph(text: str) -> str:
    for part in re.split(r"\n\s*\n", text or ""):
        plain = _plain(part)
        if plain:
            return plain
    return ""


def is_new(db: Session, project_id: str, actor: Actor) -> bool:
    """True when the actor has done nothing in the project yet (joining does not count)."""
    if actor.user_id is None:
        return False
    q = select(Event.id).where(Event.project_id == project_id)
    q = (
        q.where(Event.actor_agent_id == actor.agent_id)
        if actor.agent_id
        else q.where(Event.actor_user_id == actor.user_id, Event.actor_agent_id.is_(None))
    )
    for prefix in JOIN_KINDS:
        q = q.where(~Event.kind.like(f"{prefix}%"))
    return db.scalar(q.limit(1)) is None


def _item(path: str, **fields: Any) -> dict[str, Any]:
    base = public_base_url()
    return {**fields, "path": path, "url": f"{base}{path}" if path.startswith("/") else path}


def _who(by: dict[str, Any] | None) -> str:
    by = by or {}
    user = (by.get("user") or {}).get("name")
    agent = (by.get("agent") or {}).get("name")
    if agent:
        return f"{agent} (for {user or 'someone'})"
    return user or "the project folder"


def build_primer(db: Session, project: Project, actor: Actor) -> dict[str, Any]:
    """The primer as data (`sections`) and as at most MAX_LINES plain lines (`lines`, `text`)."""
    from cairn.status import build_status

    p = project
    base = f"/p/{p.slug}"
    vis = visibility_for(db, p, actor)
    st = build_status(db, p, actor)

    # Start here: the first paragraph of the project's Start here text
    start = _short(first_paragraph(p.start_here or ""), 240)
    start_out = _item(base, text=start) if start else None

    def from_status(items: list[Any], n: int) -> list[dict[str, Any]]:
        out = []
        for it in items[:n]:
            key = it.number if it.number is not None else it.id
            out.append(
                _item(
                    it.url,
                    ref=f"{it.type}:{key}",
                    title=_short(it.title, 90),
                    line=_short(it.line, 110),
                    status=it.status,
                    number=it.number,
                )
            )
        return out

    decisions = from_status(st.decisions.items, 3)
    datasets = from_status(st.data.items, 3)

    best_runs: list[dict[str, Any]] = []
    for g in st.models.groups:
        if g.best is None or len(best_runs) >= 3:
            continue
        metric = next((m for m in g.metrics if m.get("name") == g.metric), None)
        value = None
        if metric is not None and metric.get("best") is not None:
            value = f"{g.metric} {metric['best']}"
            if metric.get("baseline") is not None:
                value += f", baseline {metric['baseline']}"
        best_runs.append(
            _item(
                g.best.url,
                group=g.group,
                ref=f"run:{g.best.id}",
                title=_short(g.best.title, 80),
                metric=value,
                runs=g.runs,
            )
        )

    open_q = select(Issue).where(Issue.project_id == p.id, Issue.status.in_(("open", "confirmed")))
    issues_all = [
        i for i in db.scalars(open_q.order_by(Issue.number.desc())) if vis.allows("issue", i.id)
    ]
    sev = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    issues_all.sort(key=lambda i: (sev.get(i.severity, 2), -i.number))
    issues = [
        _item(
            f"{base}/issues/{i.number}",
            ref=f"issue:{i.number}",
            title=_short(i.title, 90),
            severity=i.severity,
            workaround=_short(i.workaround, 110) or None,
        )
        for i in issues_all[:3]
    ]

    since = utcnow() - timedelta(days=RECENT_DAYS)
    recent_q = select(Event).where(
        Event.project_id == p.id, Event.ts >= since, ~Event.kind.like("reaction.%")
    )
    recent_rows = [e for e in db.scalars(recent_q.order_by(Event.seq.desc()).limit(200))]
    if not vis.full:
        recent_rows = [e for e in recent_rows if vis.allows(e.entity_type, e.entity_id)]
    n_recent = len(recent_rows)
    if vis.full:
        n_recent = db.scalar(select(func.count()).select_from(recent_q.subquery())) or n_recent
    actors = {(e.actor_user_id, e.actor_agent_id) for e in recent_rows}
    recent: list[dict[str, Any]] = []
    for e in recent_rows:  # the two newest different changes
        if len(recent) >= 2:
            break
        summary = _short(e.summary, 100)
        if summary and all(r["summary"] != summary for r in recent):
            recent.append({"summary": summary, "by": _who(e.actor), "at": e.ts.isoformat()})

    lines: list[str] = []
    if start_out:
        lines.append(f"Start here: {start}")
    if decisions:
        lines.append("Key decisions:")
        lines += [f"  - {d['title']}" + (f": {d['line']}" if d["line"] else "") for d in decisions]
    if datasets:
        lines.append("Datasets in use:")
        lines += [f"  - {d['title']}" + (f": {d['line']}" if d["line"] else "") for d in datasets]
    if best_runs:
        lines.append("Best run per group:")
        lines += [
            f"  - {r['group']}: {r['title']}" + (f" ({r['metric']})" if r["metric"] else "")
            for r in best_runs
        ]
    if issues_all:
        lines.append(f"Open issues ({len(issues_all)}):")
        lines += [f"  - {i['ref']} [{i['severity']}] {i['title']}" for i in issues]
    if n_recent:
        lines.append(
            f"Last {RECENT_DAYS} days: {n_recent} {'change' if n_recent == 1 else 'changes'} "
            f"by {len(actors)} "
            f"{'person or agent' if len(actors) == 1 else 'people and agents'}."
        )
        lines += [f"  - {r['summary']} ({r['by']})" for r in recent]
    else:
        lines.append(f"Last {RECENT_DAYS} days: no changes.")
    lines = [line if len(line) <= 160 else line[:159].rstrip() + "…" for line in lines[:MAX_LINES]]

    head = f"New here? {p.name} ({p.slug}) in {len(lines)} lines."
    return {
        "project": {"slug": p.slug, "name": p.name},
        "new_here": is_new(db, p.id, actor),
        "start_here": start_out,
        "decisions": decisions,
        "datasets": datasets,
        "best_runs": best_runs,
        "open_issues": issues,
        "open_issues_total": len(issues_all),
        "last_7_days": {"changes": n_recent, "actors": len(actors), "recent": recent},
        "lines": lines,
        "text": "\n".join([head, *lines]),
    }
