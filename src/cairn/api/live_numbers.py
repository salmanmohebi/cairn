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


# --------------------------------------------------------------------------- numbers.tex (item 10)
# LaTeX macros for every live number of a doc (or a submission, or a list of refs), with the
# trust state, so a paper's numbers come from the record instead of being copied by hand:
#
#   GET /api/projects/{slug}/numbers.tex?doc=<doc>|submission=<id>|refs=run:x#rmse,result:3#acc
#   GET /api/projects/{slug}/numbers.json?...  (the same list as JSON; MCP get_numbers; CLI
#   `cairn numbers`)
#
# Macro name: \cairn + CamelCase(label, or run name, or "result" + number) + CamelCase(metric);
# letters only (digits are spelled), so it is stable while the run name stays. A clash gets a
# suffix letter and a comment. A run in a seed group gets a second macro ...Pm = mean \pm std.
# A number whose trust is not "checked" (needs a new check, not checked, made by an agent and
# not reviewed) or that an open data issue affects is still written, wrapped in \cairnStale{...},
# and listed in a "% WARNING" block.

from fastapi import APIRouter, Depends, HTTPException, Query  # noqa: E402
from fastapi.responses import PlainTextResponse  # noqa: E402

router = APIRouter(tags=["docs"])

MAX_NUMBERS = 500
_DIGITS = ("Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine")
_SUFFIXES = "BCDEFGHIJKLMNOPQRSTUVWXYZ"
_REF_SPEC = re.compile(
    r"^\s*(run|runs|result|results|finding):([^#|\s][^#|]*?)\s*(?:#\s*([^|]+?))?\s*(?:\|\s*(.+?))?\s*$"
)


@dataclass
class NumberRef:
    etype: str  # run | finding
    key: str
    metric: str = ""  # "" = every metric of the item (cards)
    label: str = ""


def camel(text: str) -> str:
    """'unet-v3 baseline' -> 'UnetVThreeBaseline' (letters only; digits spelled)."""
    out = []
    for w in re.findall(r"[A-Za-z]+|\d", text or ""):
        out.append(_DIGITS[int(w)] if w.isdigit() else w[0].upper() + w[1:].lower())
    return "".join(out)


def parse_number_refs(text: str) -> list[NumberRef]:
    """`run:x#rmse, result:3#acc|Main` (comma separated) -> refs."""
    out: list[NumberRef] = []
    for part in (text or "").split(","):
        m = _REF_SPEC.match(part)
        if not m:
            if part.strip():
                raise ValueError(
                    f"Bad ref {part.strip()!r}. Use run:<id>#<metric> or result:<number>#<metric>."
                )
            continue
        etype = LIVE_TYPES.get(m.group(1), "run")
        out.append(
            NumberRef(
                etype, m.group(2).strip(), (m.group(3) or "").strip(), (m.group(4) or "").strip()
            )
        )
    return out


def refs_in_markdown(md: str) -> list[NumberRef]:
    """Every live number of a Markdown text: `[[run:x#metric|label]]` values, and the cards
    `![[run:x]]` / `![[result:3]]` (all their metrics). Code and math are skipped."""
    spans = _protected_spans(md or "")
    out: list[NumberRef] = []
    for m in VALUE.finditer(md or ""):
        if _inside(spans, m.start()):
            continue
        label = ""
        raw = m.group(0)
        if "|" in raw:
            label = raw.split("|", 1)[1].rstrip("]").strip()
        out.append(NumberRef(LIVE_TYPES[m.group(1)], m.group(2).strip(), m.group(3).strip(), label))
    for m in EMBED.finditer(md or ""):
        if _inside(spans, m.start()):
            continue
        out.append(NumberRef(LIVE_TYPES[m.group(1)], m.group(2).strip()))
    return out


def _doc_row(db: Session, project: Project, key: str) -> Any:
    from cairn.models import Doc

    k = (key or "").strip()
    if k.startswith("doc:"):
        k = k[4:]
    row = entities.get_entity(db, project.id, "doc", k)
    return row if isinstance(row, Doc) else None


def collect_refs(
    db: Session,
    project: Project,
    *,
    doc: str | None = None,
    submission: str | None = None,
    refs: str | None = None,
) -> tuple[list[NumberRef], str]:
    """(refs, source text) for one of doc / submission / refs."""
    if sum(bool((x or "").strip()) for x in (doc, submission, refs)) != 1:
        raise ValueError("Give exactly one of doc, submission or refs.")
    if refs:
        return parse_number_refs(refs), f"refs:{refs.strip()[:200]}"
    if doc:
        row = _doc_row(db, project, doc)
        if row is None:
            raise LookupError(f"No doc {doc!r} in this project.")
        return refs_in_markdown(row.body or ""), f"doc:{row.slug}"
    from cairn.api import submissions as sub_service
    from cairn.models import Finding

    try:
        sub = sub_service.get_submission_or_404(db, project, submission or "")
    except HTTPException:
        raise LookupError(f"No submission {submission!r} in this project.") from None
    out: list[NumberRef] = []
    if sub.paper_doc_id:
        from cairn.models import Doc

        d = db.get(Doc, sub.paper_doc_id)
        if d is not None:
            out += refs_in_markdown(d.body or "")
    linked: list[tuple[str, str]] = []
    for row in db.execute(
        select(Link.src_type, Link.src_id, Link.dst_type, Link.dst_id).where(
            Link.project_id == project.id,
            ((Link.src_type == "submission") & (Link.src_id == sub.id))
            | ((Link.dst_type == "submission") & (Link.dst_id == sub.id)),
        )
    ):
        other = (row[2], row[3]) if row[0] == "submission" else (row[0], row[1])
        if other[0] in ("finding", "run") and other not in linked:
            linked.append(other)
    for etype, rid in linked:
        if etype == "finding":
            f = db.get(Finding, rid)
            if f is not None:
                out.append(NumberRef("finding", f.id))
        else:
            out.append(NumberRef("run", rid))
    return out, f"submission:{sub.slug}"


def _fmt_tex(v: float) -> str:
    text = fmt(v)
    m = re.match(r"^(-?[\d.]+)e([+-]?)0*(\d+)$", text)
    if m:  # 1.2e-05 -> 1.2\times10^{-5}
        sign = "-" if m.group(2) == "-" else ""
        return f"{m.group(1)}\\times10^{{{sign}{m.group(3)}}}"
    return text


def data_text(run: Run | None) -> str:
    """The data a run used, short (`dataset:era5@v3,...`): for numbers.tex comments and file
    embeds."""
    if run is None:
        return ""
    parts = []
    for d in run.data_used or []:
        if not isinstance(d, dict):
            continue
        name = d.get("slug") or d.get("name") or d.get("id") or ""
        version = d.get("version") or ""
        parts.append(
            f"{d.get('type', 'data')}:{str(name)[:12]}{'@' + str(version) if version else ''}"
        )
    return ",".join(parts[:3])


def build_numbers(
    db: Session, project: Project, refs: list[NumberRef], allows: Any = None
) -> list[dict[str, Any]]:
    """One entry per (item, metric): value, text, macro name, trust, stale and why."""
    from cairn.experiments import project_seed_groups

    items: dict[tuple[str, str], dict[str, Any]] = {}
    rows: dict[tuple[str, str], Any] = {}
    member: dict[str, str] | None = None
    groups: dict[str, Any] = {}
    entries: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for ref in refs[:MAX_NUMBERS]:
        row = find_row(db, project, ref.etype, ref.key)
        if row is not None and allows is not None and not allows(ref.etype, row.id):
            row = None  # not shared with this reader: the same answer as a missing item
        if row is None:
            entries.append(
                {
                    "ref": f"{'result' if ref.etype == 'finding' else 'run'}:{ref.key}",
                    "base": ref.label or ref.key,
                    "metric": ref.metric,
                    "label": ref.label,
                    "value": None,
                    "stale": True,
                    "reason": "not found",
                    "trust": None,
                }
            )
            continue
        k = (ref.etype, row.id)
        if k not in items:
            items[k] = live_item(db, project, ref.etype, row)
            rows[k] = row
        it = items[k]
        metrics = it["metrics"] or {}
        names = [ref.metric] if ref.metric else list(metrics)[:10]
        for metric in names:
            key3 = (ref.etype, row.id, metric)
            if key3 in seen:
                continue
            seen.add(key3)
            value = metrics.get(metric)
            if value is None and ref.etype == "run":
                value = _num((row.metrics or {}).get(metric))
            trust = it.get("trust") or {}
            state = trust.get("state") if isinstance(trust, dict) else None
            label_t = trust.get("label") if isinstance(trust, dict) else None
            reasons = []
            if value is None:
                reasons.append(f"no metric {metric!r}")
            if state != "checked":
                reasons.append(label_t or "Not checked")
            if it.get("affected"):
                nums = ", ".join(f"#{i['number']}" for i in it.get("issues", [])[:3])
                reasons.append(f"open data issue {nums}")
            run = row if ref.etype == "run" else None
            if run is None and it.get("metrics_from"):
                run = db.get(Run, it["metrics_from"]["id"])
            # a run by its name; a result (no number, often edited) by the end of its id:
            # give it a label in the doc, [[result:<id>#acc|Main]], for a readable name
            base = ref.label or (row.name if ref.etype == "run" else f"result {row.id[-4:]}")
            entry: dict[str, Any] = {
                "ref": f"run:{row.id}" if ref.etype == "run" else f"result:{row.id}",
                "title": it["title"],
                "metric": metric,
                "label": ref.label,
                "base": base,
                "value": value,
                "text": fmt(value) if value is not None else "",
                "trust": label_t,
                "trust_state": state,
                "stale": bool(reasons),
                "reason": "; ".join(reasons),
                "run": f"run:{run.id}" if run is not None else None,
                "commit": ((run.code or {}).get("commit") or "")[:7]
                if run is not None and isinstance(run.code, dict)
                else "",
                "data": data_text(run),
                "url": it["url"],
            }
            if run is not None and value is not None:
                if member is None:
                    member, groups = project_seed_groups(db, project)
                g = groups.get(member.get(run.id, ""))
                st = g.metrics.get(metric) if g is not None else None
                if st is not None and st.std is not None and st.n >= 2:
                    entry["mean"] = st.mean
                    entry["std"] = st.std
                    entry["n"] = st.n
                    entry["pm_text"] = f"{fmt(st.mean)} ± {fmt(st.std)}"
            entries.append(entry)
    _name_macros(entries)
    return entries


def _name_macros(entries: list[dict[str, Any]]) -> None:
    """Give each entry its macro name; a clash gets a suffix letter (in a stable order)."""
    used: dict[str, list[dict[str, Any]]] = {}
    for e in entries:
        if "base" not in e:
            e["base"] = e["ref"]
        name = "cairn" + (camel(e["base"]) or "Number") + camel(e.get("metric") or "value")
        used.setdefault(name, []).append(e)
    taken = set(used)
    for name, group in used.items():
        group.sort(key=lambda e: (e["ref"], e.get("metric") or ""))
        for i, e in enumerate(group):
            if i == 0:
                e["macro"] = name
                continue
            for s in _SUFFIXES:
                cand = name + s
                if cand not in taken:
                    taken.add(cand)
                    e["macro"] = cand
                    e["clash"] = f"\\{name} is {group[0]['ref']}#{group[0].get('metric')}"
                    break
        for e in group:
            if "mean" in e:
                e["pm_macro"] = e["macro"] + "Pm"


def _tex_comment(text: str) -> str:
    return " ".join(str(text or "").split()).replace("%", "\\%")


def numbers_tex(entries: list[dict[str, Any]], project: Project, source: str) -> str:
    made = dt.datetime.now(dt.UTC).strftime("%Y-%m-%d %H:%M UTC")
    stale = [e for e in entries if e.get("stale")]
    lines = [
        "% numbers.tex, made by Cairn from the live record. Do not edit: download it again.",
        f"% project: {_tex_comment(project.slug)}   source: {_tex_comment(source)}   made: {made}",
        "% \\cairnStale{...} marks a number whose check does not hold (needs a new check, not",
        "% checked, or an open data issue). Put \\def\\cairnshowstale{} before \\input{numbers}",
        "% to show them in red (needs \\usepackage{xcolor}).",
        "\\providecommand{\\cairnStale}[1]{#1}",
        "\\ifdefined\\cairnshowstale\\renewcommand{\\cairnStale}[1]{\\textcolor{red}{#1}}\\fi",
        "",
    ]
    if stale:
        lines.append(f"% WARNING: {len(stale)} of {len(entries)} numbers are stale:")
        for e in stale:
            lines.append(
                f"%   \\{e.get('macro', '?')}  {_tex_comment(e['ref'])}#{_tex_comment(e.get('metric'))}: "
                f"{_tex_comment(e.get('reason'))}"
            )
        lines.append("")
    if not entries:
        lines.append("% No live numbers found. In the doc, write [[run:<id>#<metric>]] or")
        lines.append("% [[result:<number>#<metric>]] (or embed ![[result:<number>]]).")
    for e in entries:
        if "macro" not in e:
            continue
        bits = [e["ref"]]
        if e.get("run") and e["run"] != e["ref"]:
            bits.append(f"via {e['run']}")
        if e.get("commit"):
            bits.append(f"commit:{e['commit']}")
        bits.append(f"trust:{e.get('trust') or 'unknown'}")
        if e.get("data"):
            bits.append(f"data:{e['data']}")
        if e.get("clash"):
            bits.append(f"name clash: {e['clash']}")
        lines.append("% " + _tex_comment(" ".join(bits)))
        value = _fmt_tex(e["value"]) if e.get("value") is not None else "??"
        body = f"\\cairnStale{{{value}}}" if e.get("stale") else value
        if "\\times" in value:  # 1.2\times10^{-5} is math: also right in a sentence
            body = f"\\ensuremath{{{body}}}"
        lines.append(f"\\newcommand{{\\{e['macro']}}}{{{body}}}")
        if e.get("pm_macro"):
            pm = f"{_fmt_tex(e['mean'])} \\pm {_fmt_tex(e['std'])}"
            pm_body = f"\\cairnStale{{{pm}}}" if e.get("stale") else pm
            lines.append(f"% mean \\pm std over {e['n']} seeds")
            lines.append(f"\\newcommand{{\\{e['pm_macro']}}}{{\\ensuremath{{{pm_body}}}}}")
    return "\n".join(lines) + "\n"


def numbers_json(entries: list[dict[str, Any]], project: Project, source: str) -> dict[str, Any]:
    keep = (
        "macro",
        "pm_macro",
        "ref",
        "title",
        "metric",
        "label",
        "value",
        "text",
        "mean",
        "std",
        "n",
        "pm_text",
        "trust",
        "trust_state",
        "stale",
        "reason",
        "run",
        "commit",
        "data",
        "url",
        "clash",
    )
    return {
        "project": project.slug,
        "source": source,
        "made_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "count": len(entries),
        "stale": sum(1 for e in entries if e.get("stale")),
        "numbers": [{k: e[k] for k in keep if k in e and e[k] not in (None, "")} for e in entries],
    }


def numbers_md(entries: list[dict[str, Any]]) -> str:
    lines = ["| Macro | Ref | Value | Trust |", "|---|---|---|---|"]
    for e in entries:
        value = e.get("text") or "??"
        if e.get("pm_text"):
            value += f" ({e['pm_text']})"
        flag = f"stale: {e['reason']}" if e.get("stale") else (e.get("trust") or "")
        lines.append(
            f"| `\\{e.get('macro', '?')}` | {_cell(e['ref'])}#{_cell(e.get('metric') or '')} | "
            f"{_cell(value)} | {_cell(flag)} |"
        )
    return "\n".join(lines) + "\n"


def numbers_for(
    db: Session,
    project: Project,
    *,
    doc: str | None = None,
    submission: str | None = None,
    refs: str | None = None,
    allows: Any = None,
) -> tuple[list[dict[str, Any]], str]:
    found, source = collect_refs(db, project, doc=doc, submission=submission, refs=refs)
    return build_numbers(db, project, found, allows), source


def _numbers_route(
    slug: str, doc: str | None, submission: str | None, refs: str | None, actor: Any, db: Session
):
    from cairn.permissions import require_project_role, visibility_for

    project = require_project_role(db, slug, actor, "viewer", section="docs" if doc else "project")
    vis = visibility_for(db, project, actor)
    allows = None if vis.full else vis.allows
    try:
        entries, source = numbers_for(
            db, project, doc=doc, submission=submission, refs=refs, allows=allows
        )
    except LookupError as e:
        raise HTTPException(404, str(e).strip("'\"")) from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return project, entries, source


def _deps() -> tuple[Any, Any]:
    from cairn.auth import current_actor
    from cairn.db import get_db

    return current_actor, get_db


_current_actor, _get_db = _deps()


@router.get("/projects/{slug}/numbers.tex", response_class=PlainTextResponse)
def get_numbers_tex(
    slug: str,
    doc: str | None = Query(None, max_length=300),
    submission: str | None = Query(None, max_length=300),
    refs: str | None = Query(None, max_length=4000),
    actor: Any = Depends(_current_actor),
    db: Session = Depends(_get_db),
) -> PlainTextResponse:
    """LaTeX macros for the live numbers of a doc, a submission or a list of refs."""
    project, entries, source = _numbers_route(slug, doc, submission, refs, actor, db)
    stale = sum(1 for e in entries if e.get("stale"))
    return PlainTextResponse(
        numbers_tex(entries, project, source),
        media_type="application/x-tex; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="numbers.tex"',
            "X-Cairn-Stale": str(stale),
        },
    )


@router.get("/projects/{slug}/numbers.json")
def get_numbers_json(
    slug: str,
    doc: str | None = Query(None, max_length=300),
    submission: str | None = Query(None, max_length=300),
    refs: str | None = Query(None, max_length=4000),
    actor: Any = Depends(_current_actor),
    db: Session = Depends(_get_db),
) -> dict[str, Any]:
    """The same numbers as JSON (value, macro, trust, stale and why)."""
    project, entries, source = _numbers_route(slug, doc, submission, refs, actor, db)
    return numbers_json(entries, project, source)
