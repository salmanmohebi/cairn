"""D5 (pro round, lane 4): live numbers in docs.

Syntax in any Markdown text (docs, meeting notes, result bodies):

    ![[result:3]]   ![[run:unet-v3]]       a compact card with the trust chip
    [[run:unet-v3#val_rmse]]                 the value inline (also [[result:3#rmse]]: the
                                             metric of the result's first evidence run)
    ```cairn-runs                            a table of runs with deltas
    group: unet-sweep                        runs of one group (or `runs: run:a, run:b`)
    metric: val_rmse                         default: the most common metric of the runs
    columns: val_mae                         more metric columns (optional)
    baseline: run:persistence                default: status.md models.groups.<g>.baseline,
                                             else a run named "...baseline..."
    status: done                             default: done
    limit: 10                                default: 10 (best first; `sort: newest`)
    ```

The values are read when the page is shown, and a value turns orange when an open data issue
affects the run or result. Obsidian shows the same text as plain links and a code block.
"Freeze numbers" (`freeze_text`) replaces every live part with plain Markdown (a table with a
date), and "Check this doc" (`unlinked_numbers`) lists numbers in the text that no run or
result backs.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from cairn import entities
from cairn.links import Ref, issue_impact
from cairn.models.core import Link, Project, User
from cairn.models.data import Issue
from cairn.models.log import Finding, Run

LIVE_TYPES = {
    "run": "run",
    "runs": "run",
    "result": "finding",
    "results": "finding",
    "finding": "finding",
}
MAX_RUNS = 50

# ![[type:key]] (a card), [[type:key#metric|label]] (a value)
EMBED = re.compile(
    r"!\[\[\s*(run|runs|result|results|finding):([^\[\]\n|#]+?)\s*(?:\|[^\[\]\n]*)?\]\]"
)
VALUE = re.compile(
    r"(?<!!)\[\[\s*(run|runs|result|results|finding):([^\[\]\n|#]+?)#([^\[\]\n|]+?)\s*(?:\|[^\[\]\n]*)?\]\]"
)
BLOCK = re.compile(
    r"(^|\n)([ \t]*)(```|~~~)[ \t]*cairn-runs[^\n]*\n([\s\S]*?)\n[ \t]*\3[ \t]*(?=\n|$)"
)
_FENCE = re.compile(r"(^|\n)[ \t]*(```|~~~)[\s\S]*?(\n[ \t]*\2[^\n]*|$)")
_INLINE_CODE = re.compile(r"`[^`\n]*`")
_MATH = re.compile(r"\$\$[\s\S]*?\$\$|\$[^$\n]+\$")


# --------------------------------------------------------------------------- lookups


def find_row(db: Session, project: Project, etype: str, key: str) -> Any | None:
    """A run or result by id, number, name or title (like a wikilink)."""
    from cairn.wikilinks import WikiRef, resolve_wikilink

    etype = LIVE_TYPES.get(etype, etype)
    key = (key or "").strip()
    if not key:
        return None
    row = entities.get_entity(db, project.id, etype, key)
    if row is not None:
        return row
    hit = resolve_wikilink(db, project.id, WikiRef(raw=key, type=etype, key=key))
    return hit[1] if hit is not None and hit[0] == etype else None


def _num(v: Any) -> float | None:
    from cairn.status import num

    return num(v)


def flat_metrics(run: Run) -> dict[str, float]:
    from cairn.status import flat_metrics as flat

    return flat(run)


def evidence_runs(db: Session, project: Project, f: Finding) -> list[Run]:
    """The runs a result links as evidence (in link order)."""
    ids = [
        dst_id
        for dst_id in db.scalars(
            select(Link.dst_id)
            .where(
                Link.project_id == project.id,
                Link.src_type == "finding",
                Link.src_id == f.id,
                Link.dst_type == "run",
            )
            .order_by(Link.created_at)
        )
    ]
    if not ids:
        return []
    rows = {r.id: r for r in db.scalars(select(Run).where(Run.id.in_(ids)))}
    return [rows[i] for i in dict.fromkeys(ids) if i in rows]


def open_issues(db: Session, project: Project, refs: list[Ref]) -> dict[Ref, list[dict[str, Any]]]:
    """{ref: [{number, title, url}]} of the open issues that affect each ref (or its inputs)."""
    if not refs:
        return {}
    imp = issue_impact(db, project.id, refs=refs)
    ids = {h[0] for hits in imp.values() for h in hits}
    if not ids:
        return {}
    rows = {i.id: i for i in db.scalars(select(Issue).where(Issue.id.in_(ids)))}
    out: dict[Ref, list[dict[str, Any]]] = {}
    for ref, hits in imp.items():
        seen: list[dict[str, Any]] = []
        for issue_id, _depth, _via in hits:
            i = rows.get(issue_id)
            if i is not None:
                seen.append(
                    {
                        "number": i.number,
                        "title": i.title,
                        "url": entities.entity_url(db, project.slug, "issue", i),
                    }
                )
        if seen:
            out[ref] = seen
    return out


def _trust(db: Session, project: Project, etype: str, row: Any) -> dict[str, Any] | None:
    """The one trust chip (lane 2, `cairn.trust`); a small fallback while it is missing."""
    try:
        from cairn.trust import trust_state
    except ImportError:  # pragma: no cover - lane 2 adds cairn.trust
        trust_state = None
    if trust_state is not None:
        try:
            return trust_state(db, project, etype, row)
        except Exception:  # noqa: BLE001 - a chip is never a reason to fail a page
            pass
    if etype == "finding" and getattr(row, "checked_by_user_id", None):
        u = db.get(User, row.checked_by_user_id)
        return {"state": "checked", "label": f"Checked by {u.name if u else 'a teammate'}"}
    if getattr(row, "created_by_agent_id", None):
        return {"state": "agent", "label": "Made by agent, not reviewed"}
    return {"state": "unchecked", "label": "Not checked"}


# --------------------------------------------------------------------------- one item


def live_item(db: Session, project: Project, etype: str, row: Any) -> dict[str, Any]:
    """What a card or an inline value shows for one run or result."""
    etype = LIVE_TYPES.get(etype, etype)
    ref = Ref(etype, row.id)
    out: dict[str, Any] = {
        "type": etype,
        "id": row.id,
        "title": row.name if etype == "run" else row.title,
        "url": entities.entity_url(db, project.slug, etype, row),
        "status": row.status or "",
        "trust": _trust(db, project, etype, row),
        "metrics": {},
        "metrics_from": None,
        "group": getattr(row, "group", "") or "",
        "outcome": getattr(row, "outcome", None) or None,
        "created_at": row.created_at,
    }
    refs = [ref]
    if etype == "run":
        out["metrics"] = flat_metrics(row)
    else:
        runs = evidence_runs(db, project, row)
        # the result's own numbers: a run that is not the baseline, newest first (a result
        # often cites the baseline it beats as evidence too)
        ordered = sorted(
            runs,
            key=lambda r: ("baseline" in (r.name or "").lower(), -r.created_at.timestamp()),
        )
        for r in ordered:
            m = flat_metrics(r)
            if m:
                out["metrics"] = m
                out["metrics_from"] = {
                    "id": r.id,
                    "title": r.name,
                    "url": entities.entity_url(db, project.slug, "run", r),
                }
                break
        refs += [Ref("run", r.id) for r in runs[:5]]
    hits = open_issues(db, project, refs)
    issues: list[dict[str, Any]] = []
    for r in refs:
        for i in hits.get(r, []):
            if i["number"] not in {x["number"] for x in issues}:
                issues.append(i)
    out["issues"] = issues
    out["affected"] = bool(issues)
    return out


# --------------------------------------------------------------------------- runs table


@dataclass
class RunsQuery:
    group: str = ""
    runs: list[str] = field(default_factory=list)
    metric: str = ""
    columns: list[str] = field(default_factory=list)
    baseline: str = ""
    status: str = "done"
    limit: int = 10
    sort: str = "best"  # best | newest
    goal: str = ""


def parse_block(text: str) -> RunsQuery:
    """The `key: value` lines of a ```cairn-runs``` block (unknown keys are ignored)."""
    q = RunsQuery()
    for line in (text or "").splitlines():
        key, sep, value = line.partition(":")
        if not sep:
            continue
        key, value = key.strip().lower(), value.strip()
        if key == "group":
            q.group = value
        elif key == "runs":
            q.runs = [v.strip() for v in value.split(",") if v.strip()]
        elif key == "metric":
            q.metric = value
        elif key == "columns":
            q.columns = [v.strip() for v in value.split(",") if v.strip()]
        elif key == "baseline":
            q.baseline = value
        elif key == "status":
            q.status = value.lower()
        elif key == "limit":
            try:
                q.limit = max(1, min(int(value), MAX_RUNS))
            except ValueError:
                pass
        elif key == "sort":
            q.sort = "newest" if value.lower().startswith("new") else "best"
        elif key == "goal":
            q.goal = value.lower()
    return q


def _ref_key(text: str) -> str:
    t = text.strip().strip("[]").strip()
    t = t.split("|", 1)[0]
    return t.split(":", 1)[1].strip() if t.lower().startswith(("run:", "runs:")) else t


def _group_baseline(db: Session, project: Project, group: str) -> Run | None:
    """status.md `models.groups.<group>.baseline`, else a run of the group named "baseline"."""
    try:
        from cairn.status import resolve_ref, status_file

        fm, _body, _raw, _problem = status_file(project)
        models = fm.get("models") if isinstance(fm.get("models"), dict) else {}
        groups = models.get("groups") if isinstance(models.get("groups"), dict) else {}
        conf = groups.get(group) if isinstance(groups.get(group), dict) else {}
        hit = resolve_ref(db, project, conf.get("baseline")) if conf.get("baseline") else None
        if hit is not None and hit[0] == "run":
            row = db.get(Run, hit[1])
            if row is not None and row.project_id == project.id:
                return row
    except Exception:  # noqa: BLE001 - a missing or broken status.md is no baseline
        pass
    return db.scalar(
        select(Run)
        .where(Run.project_id == project.id, Run.group == group, Run.name.ilike("%baseline%"))
        .order_by(Run.created_at.desc())
        .limit(1)
    )


def live_runs(db: Session, project: Project, q: RunsQuery, allows: Any = None) -> dict[str, Any]:
    """The rows of a ```cairn-runs``` table: runs, the metric, deltas to the baseline."""
    from cairn.status import goal_for, goal_key, pick_metric

    if q.runs:
        rows = []
        for key in q.runs[:MAX_RUNS]:
            r = find_row(db, project, "run", _ref_key(key))
            if r is not None and r not in rows:
                rows.append(r)
    elif q.group:
        stmt = select(Run).where(Run.project_id == project.id, Run.group == q.group)
        if q.status and q.status != "all":
            stmt = stmt.where(Run.status == q.status)
        rows = list(db.scalars(stmt.order_by(Run.created_at.desc()).limit(500)))
    else:
        rows = []
    if allows is not None:
        rows = [r for r in rows if allows("run", r.id)]
    baseline = None
    if q.baseline:
        baseline = find_row(db, project, "run", _ref_key(q.baseline))
    elif q.group:
        baseline = _group_baseline(db, project, q.group)
    if baseline is not None and allows is not None and not allows("run", baseline.id):
        baseline = None
    metric = q.metric or pick_metric(rows + ([baseline] if baseline else [])) or ""
    goal = goal_for(metric, q.goal) if metric else "min"
    key = goal_key(goal)
    flat = {r.id: flat_metrics(r) for r in rows}
    base_flat = flat_metrics(baseline) if baseline is not None else {}
    base_val = base_flat.get(metric)
    if q.sort == "best" and metric:
        rows.sort(
            key=lambda r: (flat[r.id].get(metric) is None, key(flat[r.id].get(metric) or 0.0))
        )
    total = len(rows)
    rows = rows[: q.limit]
    columns = [metric] + [c for c in q.columns if c and c != metric] if metric else list(q.columns)
    hits = open_issues(db, project, [Ref("run", r.id) for r in rows])
    try:
        from cairn.trust import run_trust_states

        chips = {
            k: v.model_dump(mode="json") for k, v in run_trust_states(db, project, rows).items()
        }
    except Exception:  # noqa: BLE001
        chips = {r.id: _trust(db, project, "run", r) for r in rows}
    out_rows = []
    for r in rows:
        values = {c: flat[r.id].get(c) for c in columns}
        v = flat[r.id].get(metric) if metric else None
        delta = None
        better = None
        if v is not None and base_val is not None and baseline is not None and r.id != baseline.id:
            delta = v - base_val
            better = key(v) < key(base_val) if v != base_val else None
        out_rows.append(
            {
                "id": r.id,
                "title": r.name,
                "url": entities.entity_url(db, project.slug, "run", r),
                "status": r.status,
                "values": values,
                "delta": delta,
                "better": better,
                "is_baseline": baseline is not None and r.id == baseline.id,
                "issues": hits.get(Ref("run", r.id), []),
                "affected": Ref("run", r.id) in hits,
                "trust": chips.get(r.id),
            }
        )
    return {
        "group": q.group,
        "metric": metric,
        "goal": goal,
        "columns": columns,
        "baseline": (
            {
                "id": baseline.id,
                "title": baseline.name,
                "url": entities.entity_url(db, project.slug, "run", baseline),
                "value": base_val,
            }
            if baseline is not None
            else None
        ),
        "rows": out_rows,
        "total": total,
    }


# --------------------------------------------------------------------------- freeze and check


def fmt(v: Any) -> str:
    from cairn.status import fmt_num

    n = _num(v)
    return "" if n is None else fmt_num(n)


def _cell(text: str) -> str:
    return (text or "").replace("|", "\\|").replace("\n", " ").strip()


def _protected_spans(md: str) -> list[tuple[int, int]]:
    """Spans of code (fenced, inline) and math: live syntax there is left as it is."""
    spans = [(m.start(), m.end()) for m in _FENCE.finditer(md)]
    spans += [(m.start(), m.end()) for m in _INLINE_CODE.finditer(md)]
    spans += [(m.start(), m.end()) for m in _MATH.finditer(md)]
    return spans


def _inside(spans: list[tuple[int, int]], pos: int) -> bool:
    return any(a <= pos < b for a, b in spans)


def _card_table(db: Session, project: Project, etype: str, key: str) -> str | None:
    row = find_row(db, project, etype, key)
    if row is None:
        return None
    it = live_item(db, project, etype, row)
    label = "Result" if it["type"] == "finding" else "Run"
    link = (
        f"[[{'result' if it['type'] == 'finding' else 'run'}:{key.strip()}|{_cell(it['title'])}]]"
    )
    metrics = list(it["metrics"].items())[:4]
    head = [label, "Status"] + [m for m, _ in metrics]
    trust = (it.get("trust") or {}).get("label") or it["status"]
    cells = [link, _cell(trust)] + [fmt(v) for _, v in metrics]
    lines = [
        "| " + " | ".join(_cell(h) if i else h for i, h in enumerate(head)) + " |",
        "|" + "---|" * len(head),
        "| " + " | ".join(cells) + " |",
    ]
    if it["affected"]:
        nums = ", ".join(f"[[issue:{i['number']}|#{i['number']}]]" for i in it["issues"][:3])
        lines.append("")
        lines.append(f"Open data issue: {nums}.")
    return "\n".join(lines)


def _runs_table(db: Session, project: Project, block: str) -> str:
    q = parse_block(block)
    data = live_runs(db, project, q)
    cols = data["columns"]
    head = ["Run"] + cols + (["Δ vs baseline"] if data["baseline"] else [])
    lines = [
        "| " + " | ".join(_cell(h) for h in head) + " |",
        "|" + "---|" * len(head),
    ]
    for r in data["rows"]:
        name = _cell(r["title"]) + (" (baseline)" if r["is_baseline"] else "")
        cells = [f"[[run:{r['id']}|{name}]]"] + [fmt(r["values"].get(c)) for c in cols]
        if data["baseline"]:
            d = r["delta"]
            cells.append("" if d is None else (("+" if d > 0 else "") + fmt(d)))
        if r["affected"]:
            cells[0] += " (open data issue)"
        lines.append("| " + " | ".join(cells) + " |")
    if not data["rows"]:
        lines.append("| " + " | ".join(["No runs"] + [""] * (len(head) - 1)) + " |")
    return "\n".join(lines)


def freeze_text(
    db: Session, project: Project, md: str, *, today: dt.date | None = None
) -> tuple[str, int]:
    """Replace every live part with plain Markdown (tables and values) plus a dated note.
    Returns (new text, number of live parts replaced)."""
    day = (today or dt.date.today()).isoformat()
    count = 0

    def block(m: re.Match[str]) -> str:
        nonlocal count
        count += 1
        table = _runs_table(db, project, m.group(4))
        q = parse_block(m.group(4))
        what = f" (group {q.group})" if q.group else ""
        return f"{m.group(1)}{table}\n\n_Numbers frozen on {day}{what}._"

    md = BLOCK.sub(block, md)
    spans = _protected_spans(md)

    def embed(m: re.Match[str]) -> str:
        nonlocal count
        if _inside(spans, m.start()):
            return m.group(0)
        table = _card_table(db, project, m.group(1), m.group(2))
        if table is None:
            return m.group(0)
        count += 1
        return f"{table}\n\n_Numbers frozen on {day}._"

    md = EMBED.sub(embed, md)
    spans = _protected_spans(md)

    def value(m: re.Match[str]) -> str:
        nonlocal count
        if _inside(spans, m.start()):
            return m.group(0)
        etype, key, metric = m.group(1), m.group(2).strip(), m.group(3).strip()
        row = find_row(db, project, etype, key)
        if row is None:
            return m.group(0)
        it = live_item(db, project, etype, row)
        v = it["metrics"].get(metric)
        if v is None:
            return m.group(0)
        count += 1
        kind = "result" if it["type"] == "finding" else "run"
        return f"{fmt(v)} ([[{kind}:{key}|{_cell(it['title'])}]], {day})"

    md = VALUE.sub(value, md)
    return md, count


# numbers that look like results: decimals (0.81), percentages (56 %), or numbers next to a
# metric word. Years, dates, versions, list numbers and small counts are left out.
_NUMBERLIKE = re.compile(r"(?<![\w.:/#-])([-+−]?\d+(?:[.,]\d+)?)(\s?%)?(?![\w.]*\d)(?![\w/])")
_METRIC_WORDS = re.compile(
    r"\b(rmse|mse|mae|acc(?:uracy)?|f1|auc|r2|r²|iou|crps|skill|loss|bias|corr(?:elation)?|"
    r"precision|recall|error|score|bleu|rouge|perplexity|ppl)\b",
    re.I,
)
_LIVE_OR_LINK = re.compile(r"\[\[\s*(?:run|runs|result|results|finding):[^\]]+\]\]", re.I)


def unlinked_numbers(md: str, limit: int = 50) -> list[dict[str, Any]]:
    """Numbers in the text that look like results but have no run or result link on the same
    line: [{value, line, text}]. Code, math, live parts and headings' numbering are skipped."""
    out: list[dict[str, Any]] = []
    in_fence = False
    for n, line in enumerate((md or "").splitlines(), start=1):
        s = line.strip()
        if s.startswith(("```", "~~~")):
            in_fence = not in_fence
            continue
        if in_fence or not s:
            continue
        if any("#" not in m.group(0) for m in _LIVE_OR_LINK.finditer(line)):
            continue  # the line names its run or result as the source of its numbers
        # live values ([[run:x#metric]]) are numbers themselves: other numbers on the line
        # still need a source
        line = _LIVE_OR_LINK.sub(" ", line)
        if s.startswith("|") and s.replace("|", "").replace("-", "").replace(":", "").strip() == "":
            continue  # a table rule line
        clean = _MATH.sub(" ", _INLINE_CODE.sub(" ", line))
        clean = re.sub(r"\[\[[^\]]*\]\]", " ", clean)  # other wikilinks (doc titles, issues)
        clean = re.sub(r"\]\([^)]*\)", "]", clean)  # Markdown link targets
        clean = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", " ", clean)  # dates
        clean = re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", clean)  # list markers
        clean = re.sub(r"^\s*#+\s*", "", clean)
        metric_line = bool(_METRIC_WORDS.search(clean))
        for m in _NUMBERLIKE.finditer(clean):
            raw = m.group(1)
            pct = bool(m.group(2))
            has_dec = "." in raw or "," in raw
            try:
                val = float(raw.replace(",", ".").replace("−", "-"))
            except ValueError:
                continue
            if not has_dec and not pct:
                if 1900 <= val <= 2100:
                    continue  # a year
                if not metric_line or abs(val) < 2:
                    continue  # a count ("3 runs"), not a result
            out.append(
                {
                    "value": raw + ("%" if pct else ""),
                    "line": n,
                    "text": s if len(s) <= 160 else s[:157] + "…",
                }
            )
            if len(out) >= limit:
                return out
    return out


def has_live_parts(md: str) -> bool:
    return bool(EMBED.search(md or "") or VALUE.search(md or "") or BLOCK.search(md or ""))
