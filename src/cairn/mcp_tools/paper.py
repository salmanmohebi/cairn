"""MCP tools for the paper loop (functional plan item 10): `get_numbers`.

`get_numbers(project, doc | submission, format)` gives the live numbers of a doc or a submission
as LaTeX macros (`numbers.tex`), JSON or a Markdown table, with the trust state of each number.
The same as GET /api/projects/{slug}/numbers.tex|json and `cairn numbers`.
"""

from __future__ import annotations

from typing import Any, Literal

from cairn.mcp_tools import Actor, Session, ToolFailed, absolute_url, project_for, tool

GUIDE = (
    "- `get_numbers(doc | submission, format)`: the live numbers of a paper doc or a submission "
    "as LaTeX macros (numbers.tex), JSON or a table, each with its trust state; stale numbers "
    "are wrapped in \\cairnStale{...}. Write numbers in docs as [[run:<id>#<metric>]]."
)


@tool(write=False, title="Get the numbers of a paper (numbers.tex)")
def get_numbers(
    db: Session,
    actor: Actor,
    project: str,
    doc: str | None = None,
    submission: str | None = None,
    format: Literal["tex", "json", "md"] = "tex",  # noqa: A002 - the name agents see
) -> dict[str, Any]:
    """The live numbers of a doc (every [[run:<id>#<metric>]] and ![[result:<n>]] in it) or of a
    submission (its paper doc and the results linked to it), as LaTeX macros for the paper
    (`\\cairnUnetRmse` = 0.812; `...Pm` = mean \\pm std when the run has seeds), JSON or a
    Markdown table. Each number says its run, commit and trust; a number that is not checked
    or that an open data issue affects is wrapped in \\cairnStale{...} and listed under
    `stale`. Give exactly one of doc or submission.

    Args:
        doc: the doc (slug, id or title), e.g. "paper-numbers".
        submission: the submission (slug or id).
        format: "tex" (numbers.tex text), "json" (the list) or "md" (a table).
    """
    from cairn.api import live_numbers as ln
    from cairn.permissions import visibility_for

    p = project_for(db, actor, project, "viewer", section="docs" if doc else "project")
    vis = visibility_for(db, p, actor)
    try:
        entries, source = ln.numbers_for(
            db,
            p,
            doc=doc,
            submission=submission,
            allows=None if vis.full else vis.allows,
        )
    except (LookupError, ValueError) as e:
        raise ToolFailed(str(e).strip("'\"")) from None
    data = ln.numbers_json(entries, p, source)
    out: dict[str, Any] = {
        "source": source,
        "count": data["count"],
        "stale": [
            {
                "macro": n.get("macro"),
                "ref": n["ref"],
                "metric": n.get("metric"),
                "why": n.get("reason"),
            }
            for n in data["numbers"]
            if n.get("stale")
        ][:30],
    }
    query = f"doc={doc}" if doc else f"submission={submission}"
    out["download"] = absolute_url(f"/api/projects/{p.slug}/numbers.tex?{query}")
    if format == "json":
        out["numbers"] = data["numbers"]
    elif format == "md":
        out["table"] = ln.numbers_md(entries)
    else:
        out["tex"] = ln.numbers_tex(entries, p, source)
    if not entries:
        out["hint"] = (
            "No live numbers: write [[run:<id>#<metric>]] or [[result:<n>#<metric>]] in the doc."
        )
    return out


def register(mcp: Any) -> None:  # tools need nothing here
    pass
