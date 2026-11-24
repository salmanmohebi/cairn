"""Lane 1 (pro: experiments): the extra parts of run and step files.

Run files (`runs/<name>.md`) and step files get:

- `data_used:` in front matter: the data the run or step used, with the version it had then.

      data_used:
        - data: "[[snow-daily]]"
          version: v3
          files: 3f9a0c12            # fingerprint of the dataset's data files (optional)
          at: 2026-11-20T10:05:00+01:00
        - data: pointer:01JD...       # a single data file
          checksum: sha256:ab12...
          size: 1048576
          mtime: 2026-11-19T22:10:00Z
          at: 2026-11-20T10:05:00+01:00

- (runs only) two closing sections in the body, as fenced blocks that Obsidian shows as code:
  `## Output (end)` (the last lines of the command's output) and `## Uncommitted changes` (the
  `git diff HEAD` that `cairn run` saw; `git apply` takes it as it is).

The serializers in serializers_v1.py call these helpers (write_extra / read_extra).
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy.orm import Session

from cairn.vault import context as vctx
from cairn.vault.fmt import trunc_seconds

PROBLEMS = "_problems"
DATA_USED_KEY = "data_used"
DATA_TYPES = ("dataset", "pointer")
OUTPUT_HEADING = "Output (end)"
PATCH_HEADING = "Uncommitted changes"
# pin keys in the database -> keys in the file
_PIN_FILE_KEYS = (
    ("version", "version"),
    ("files", "files"),
    ("checksum", "checksum"),
    ("size_bytes", "size"),
    ("mtime", "mtime"),
)


# --------------------------------------------------------------------------- data_used


def data_used_to_fm(db: Session, obj: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for pin in obj.data_used or []:
        if not isinstance(pin, dict) or pin.get("type") not in DATA_TYPES or not pin.get("id"):
            continue
        entry: dict[str, Any] = {"data": vctx.ref_link(db, obj.project_id, pin["type"], pin["id"])}
        for db_key, file_key in _PIN_FILE_KEYS:
            if pin.get(db_key) not in (None, ""):
                entry[file_key] = pin[db_key]
        if pin.get("at"):
            entry["at"] = str(pin["at"])  # as stored (UTC), so a rebuild gives the same value
        out.append(entry)
    return out


def data_used_from_fm(
    db: Session, project: Any, raw: Any, problems: list[tuple[str | None, str]]
) -> list[dict[str, Any]]:
    if raw in (None, "", []):
        return []
    if not isinstance(raw, list):
        problems.append((DATA_USED_KEY, "data_used must be a list"))
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict) or not item.get("data"):
            problems.append((DATA_USED_KEY, "each data_used entry needs `data: [[...]]`"))
            continue
        hit = vctx.parse_ref(db, project.id, item["data"], DATA_TYPES)
        if hit is None:
            problems.append((DATA_USED_KEY, f"data_used {item['data']} points to nothing"))
            continue
        pin: dict[str, Any] = {"type": hit[0], "id": hit[1]}
        for db_key, file_key in _PIN_FILE_KEYS:
            v = item.get(file_key)
            if v in (None, ""):
                continue
            if db_key == "size_bytes":
                try:
                    v = int(v)
                except (TypeError, ValueError):
                    problems.append((DATA_USED_KEY, f"size '{v}' is not a whole number"))
                    continue
            elif db_key == "mtime" and not isinstance(v, str):
                v = trunc_seconds(v).isoformat() if hasattr(v, "isoformat") else str(v)
            else:
                v = str(v)
            pin[db_key] = v
        at = item.get("at")
        if at not in (None, ""):
            pin["at"] = at.isoformat() if hasattr(at, "isoformat") else str(at)
        out.append(pin)
    return out


def _problems_done(values: dict[str, Any], problems: list) -> None:
    if problems:
        values.setdefault(PROBLEMS, []).extend(problems)


def write_data_used(db: Session, obj: Any, fm: dict[str, Any], body: str) -> str:
    entries = data_used_to_fm(db, obj)
    if entries:
        fm[DATA_USED_KEY] = entries
    return body


def read_data_used(
    db: Session, project: Any, fm: dict[str, Any], body: str, values: dict[str, Any]
) -> str:
    problems: list[tuple[str | None, str]] = []
    values["data_used"] = data_used_from_fm(db, project, fm.get(DATA_USED_KEY), problems)
    _problems_done(values, problems)
    return body


# --------------------------------------------------------------------------- fenced sections


def _fence_for(text: str) -> str:
    longest = max((len(m.group(0)) for m in re.finditer(r"`{3,}", text)), default=0)
    return "`" * max(3, longest + 1)


def fenced_section(heading: str, lang: str, text: str) -> str:
    fence = _fence_for(text)
    return f"## {heading}\n\n{fence}{lang}\n{text}\n{fence}"


def _section_re(heading: str) -> re.Pattern[str]:
    return re.compile(
        r"(?m)^##[ \t]+" + re.escape(heading) + r"[ \t]*\n+(`{3,})[A-Za-z0-9_-]*[ \t]*\n"
    )


def _join(before: str, after: str) -> str:
    before, after = before.rstrip("\n"), after.lstrip("\n")
    if before and after:
        return before + "\n\n" + after
    return before or after


def take_fenced(body: str, heading: str) -> tuple[str, str | None]:
    """(body without the section, the text in its fence) or (body, None) when it is not there.
    A section that lost its fence (a hand edit) is taken as plain text up to the next "## "."""
    m = _section_re(heading).search(body)
    if m is not None:
        close = re.compile(r"(?m)^" + re.escape(m.group(1)) + r"[ \t]*$")
        end = close.search(body, m.end())
        if end is not None:
            inner = body[m.end() : end.start()]
            inner = inner[:-1] if inner.endswith("\n") else inner
            return _join(body[: m.start()], body[end.end() :]), inner
    plain = re.compile(r"(?m)^##[ \t]+" + re.escape(heading) + r"[ \t]*$").search(body)
    if plain is None:
        return body, None
    nxt = re.compile(r"(?m)^## ").search(body, plain.end())
    stop = nxt.start() if nxt else len(body)
    return _join(body[: plain.start()], body[stop:]), body[plain.end() : stop].strip("\n")


def write_run_text(obj: Any, body: str) -> str:
    """The intent, then "## Output (end)" and "## Uncommitted changes" when the run has them."""
    parts = [body] if body else []
    if obj.output_tail:
        parts.append(fenced_section(OUTPUT_HEADING, "text", obj.output_tail))
    if obj.patch:
        parts.append(fenced_section(PATCH_HEADING, "diff", obj.patch))
    return "\n\n".join(parts)


def read_run_text(body: str, values: dict[str, Any]) -> str:
    body, patch = take_fenced(body, PATCH_HEADING)
    body, output = take_fenced(body, OUTPUT_HEADING)
    values["patch"] = (patch or "").rstrip("\n")
    values["output_tail"] = (output or "").rstrip("\n")
    return body


# --------------------------------------------------------------------------- run / step hooks


def write_run(db: Session, obj: Any, fm: dict[str, Any], body: str) -> str:
    write_data_used(db, obj, fm, body)
    return write_run_text(obj, body)


def read_run(
    db: Session, project: Any, fm: dict[str, Any], body: str, values: dict[str, Any]
) -> str:
    body = read_data_used(db, project, fm, body, values)
    return read_run_text(body, values)
