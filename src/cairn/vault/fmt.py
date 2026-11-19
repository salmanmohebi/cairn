"""File formats of project folders (SPEC-V2 S.0, S.2): YAML front matter + Markdown body.

- `dump_yaml(data)` is a small, fast and deterministic YAML writer (block style, LF, plain scalars
  when safe, JSON-style double quotes otherwise, literal blocks for multi-line text). Its output is
  read back exactly by any YAML 1.1/1.2 loader (PyYAML, ruamel, Obsidian).
- `render_file(fm, body)` / `parse_file(text)` frame a Markdown file exactly:
  "---\\n<yaml>---\\n" then, when the body is not empty, "\\n<body>\\n".
- `join_sections` / `split_sections` put extra Markdown fields in the body as "## <Field>"
  sections that split back exactly.
- `merge_front_matter(old_text, fm, managed)` updates a file a person may have edited: it changes
  only the keys whose value changed, keeps key order, comments, quoting and unknown extra keys
  (ruamel round-trip).
"""

from __future__ import annotations

import contextvars
import hashlib
import io
import json
import math
import os
import re
import tempfile
import unicodedata
from contextlib import contextmanager
from datetime import UTC, date, datetime, tzinfo
from pathlib import Path
from typing import Any

import yaml

try:  # the C loader is much faster; fall back to the pure Python one
    _Loader: Any = yaml.CSafeLoader
except AttributeError:  # pragma: no cover
    _Loader = yaml.SafeLoader


class VaultParseError(ValueError):
    """A file could not be read. `line` is 1-based in the file (None when unknown)."""

    def __init__(self, message: str, line: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.line = line

    def __str__(self) -> str:
        return f"{self.message} (line {self.line})" if self.line else self.message


# --------------------------------------------------------------------------- small helpers


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def slugify(text: str, max_len: int = 60, fallback: str = "untitled") -> str:
    """A short, safe file-name slug: lowercase ASCII words joined by "-"."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    slug = slug[:max_len].strip("-")
    return slug or fallback


def to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


# --------------------------------------------------------------------------- time zone
#
# SPEC-V2 S.5.2: times in files are written in the project's time zone (`timezone:` in
# project.md, default UTC) without an offset, e.g. `2026-11-18T10:32`. The database stays UTC.
# The engine sets the zone of the project whose files it writes or reads (`tz_scope`); a time
# with an offset or a `Z` (older files, or typed by a person) is read as written.

_TZ: contextvars.ContextVar[tzinfo] = contextvars.ContextVar("cairn_vault_tz", default=UTC)


def get_tz(name: Any) -> tzinfo:
    """The time zone for a name such as "Europe/Zurich" (UTC for an empty or unknown name)."""
    if not name or str(name).strip().upper() in ("UTC", "Z", "GMT"):
        return UTC
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(str(name).strip())
    except (ValueError, KeyError, OSError, ImportError):
        return UTC


def valid_tz(name: Any) -> bool:
    if not name or str(name).strip().upper() in ("UTC", "Z", "GMT"):
        return True
    try:
        from zoneinfo import ZoneInfo

        ZoneInfo(str(name).strip())
        return True
    except (ValueError, KeyError, OSError, ImportError):
        return False


def file_tz() -> tzinfo:
    return _TZ.get()


@contextmanager
def tz_scope(tz: tzinfo | str | None):
    """Write and read times of files in this time zone inside the block."""
    token = _TZ.set(tz if isinstance(tz, tzinfo) else get_tz(tz))
    try:
        yield
    finally:
        _TZ.reset(token)


def local(value: datetime) -> datetime:
    """A datetime in the file time zone (aware)."""
    return to_utc(value).astimezone(file_tz())


def local_date(value: datetime | date | None) -> date | None:
    """The calendar date of a time in the file time zone (`created: 2026-11-18`)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return local(value).date()
    return value


def fmt_datetime(value: datetime) -> str:
    """Datetimes in files: the project's local time without an offset, minutes precision, plus
    seconds when they are not zero: 2026-11-18T10:32 or 2026-11-18T10:32:05."""
    loc = local(value)
    return loc.strftime("%Y-%m-%dT%H:%M:%S" if loc.second else "%Y-%m-%dT%H:%M")


def trunc_seconds(value: datetime | None) -> datetime | None:
    """The value a datetime has after a trip through a file (UTC, whole seconds)."""
    if value is None:
        return None
    return to_utc(value).replace(microsecond=0)


def parse_datetime(value: Any) -> datetime | None:
    """Read a datetime written by a person or by Cairn (YAML timestamp, date, or string). A
    time without an offset is in the project's time zone (file_tz)."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=file_tz())
        return trunc_seconds(value)
    if isinstance(value, date):
        return trunc_seconds(datetime(value.year, value.month, value.day, tzinfo=file_tz()))
    s = str(value).strip()
    if not s:
        return None
    s2 = s.replace(" ", "T", 1) if re.match(r"^\d{4}-\d\d-\d\d \d", s) else s
    if s2.endswith("Z"):
        s2 = s2[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s2)
    except ValueError as exc:
        raise ValueError(f"'{s}' is not a date and time (use 2026-11-18T10:32)") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=file_tz())
    return trunc_seconds(dt)


def is_date_only(value: Any) -> bool:
    """True for a value that names a day, not a time (`2026-11-18`)."""
    if isinstance(value, datetime):
        return False
    if isinstance(value, date):
        return True
    return bool(re.match(r"^\s*\d{4}-\d\d-\d\d\s*$", str(value or "")))


def parse_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    try:
        return date.fromisoformat(s[:10])
    except ValueError as exc:
        raise ValueError(f"'{s}' is not a date (use 2026-11-18)") from exc


# --------------------------------------------------------------------------- YAML writer

_PLAIN = re.compile(r"^[A-Za-z][A-Za-z0-9_ .,/()+@~'=-]*\Z")
_PLAIN_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*\Z")
_RESERVED = {
    "true",
    "false",
    "yes",
    "no",
    "on",
    "off",
    "y",
    "n",
    "null",
    "none",
    "nan",
    "inf",
}


def _needs_escape(ch: str) -> bool:
    cat = unicodedata.category(ch)
    return cat in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp") and ch not in "\n\t"


def _quote(s: str) -> str:
    out = json.dumps(s, ensure_ascii=False)
    if any(_needs_escape(ch) for ch in s if ord(ch) > 0x7E):
        out = "".join(
            f"\\u{ord(ch):04x}"
            if ord(ch) > 0x7E and _needs_escape(ch) and ord(ch) < 0x10000
            else ch
            for ch in out
        )
    return out


def _plain_ok(s: str) -> bool:
    return (
        bool(_PLAIN.match(s))
        and not s.endswith(" ")
        and "  " not in s
        and s.lower() not in _RESERVED
        and " -" not in s[:1]
    )


def _literal_ok(s: str) -> bool:
    if "\n" not in s or "\r" in s or s.startswith((" ", "\n", "\t")) or s.endswith("\n\n"):
        return False
    if any(_needs_escape(ch) for ch in s):
        return False
    return all(line == line.rstrip(" \t") for line in s.split("\n"))


def scalar(value: Any) -> str:
    """One YAML scalar (no multi-line literal)."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return ".nan"
        if math.isinf(value):
            return ".inf" if value > 0 else "-.inf"
        r = repr(value)
        if "e" in r or "E" in r:
            mant, _, exp = r.lower().partition("e")
            if "." not in mant:
                mant += ".0"
            if exp[:1] not in "+-":
                exp = "+" + exp
            r = f"{mant}e{exp}"
        elif "." not in r:
            r += ".0"
        return r
    if isinstance(value, datetime):
        return fmt_datetime(value)
    if isinstance(value, date):
        return value.isoformat()
    s = str(value)
    return s if _plain_ok(s) else _quote(s)


def _key(k: Any) -> str:
    k = str(k)
    return k if _PLAIN_KEY.match(k) and k.lower() not in _RESERVED else _quote(k)


def _emit_value(lines: list[str], prefix: str, value: Any, indent: int) -> None:
    """Emit `prefix` (e.g. "key:" or "-") followed by value at `indent` spaces."""
    pad = " " * indent
    if isinstance(value, dict):
        if not value:
            lines.append(f"{pad}{prefix} {{}}")
            return
        if prefix == "-":
            first = True
            for k, v in value.items():
                sub_prefix = f"{_key(k)}:"
                if first:
                    _emit_inline_first(lines, pad + "- ", sub_prefix, v, indent + 2)
                    first = False
                else:
                    _emit_value(lines, sub_prefix, v, indent + 2)
            return
        lines.append(f"{pad}{prefix}")
        for k, v in value.items():
            _emit_value(lines, f"{_key(k)}:", v, indent + 2)
        return
    if isinstance(value, (list, tuple)):
        if not value:
            lines.append(f"{pad}{prefix} []")
            return
        if prefix == "-":
            lines.append(f"{pad}- " + _flow(value))
            return
        if indent > 0 and (short := _short_flow(value)) is not None:
            # machine data (a shape, chunks, dims): one line, so the file stays short to read
            lines.append(f"{pad}{prefix} {short}")
            return
        lines.append(f"{pad}{prefix}")
        for item in value:
            _emit_value(lines, "-", item, indent + 2)
        return
    if isinstance(value, str) and _literal_ok(value):
        chomp = "" if value.endswith("\n") else "-"
        body = value[:-1] if value.endswith("\n") else value
        lines.append(f"{pad}{prefix} |{chomp}")
        inner = " " * (indent + 2)
        for line in body.split("\n"):
            lines.append(f"{inner}{line}" if line else "")
        return
    lines.append(f"{pad}{prefix} {scalar(value)}")


def _emit_inline_first(lines: list[str], lead: str, prefix: str, value: Any, indent: int) -> None:
    """First key of a mapping inside a list item: "- key: value"."""
    start = len(lines)
    _emit_value(lines, prefix, value, indent)
    first = lines[start]
    lines[start] = lead + first[indent:]


_SIMPLE_WORD = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-/]*$")
FLOW_MAX_ITEMS = 16
FLOW_MAX_CHARS = 100


def _short_flow(value: list[Any] | tuple[Any, ...]) -> str | None:
    """`[1059, 2760, 4800]` for a short list of plain values inside a mapping, else None."""
    if len(value) > FLOW_MAX_ITEMS:
        return None
    parts = []
    for v in value:
        if isinstance(v, bool) or v is None or isinstance(v, int | float):
            parts.append(scalar(v))
        elif isinstance(v, str) and "\n" not in v:
            ok = _SIMPLE_WORD.match(v) and _plain_ok(v) and scalar(v) == v
            parts.append(v if ok else _quote(v))
        else:
            return None
    out = "[" + ", ".join(parts) + "]"
    return out if len(out) <= FLOW_MAX_CHARS else None


def _flow(value: Any) -> str:
    """Flow style for nested lists (rare): [a, "b c", 1]."""
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_flow(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{_key(k)}: {_flow(v)}" for k, v in value.items()) + "}"
    if isinstance(value, str):
        return value if _plain_ok(value) and "," not in value else _quote(value)
    return scalar(value)


def dump_yaml(data: dict[str, Any]) -> str:
    """Block-style YAML for a mapping, ending with a newline ("" for an empty mapping)."""
    lines: list[str] = []
    for k, v in data.items():
        _emit_value(lines, f"{_key(k)}:", v, 0)
    return "\n".join(lines) + ("\n" if lines else "")


# Front matter is small. YAML anchors and aliases can make a tiny file stand for a huge tree
# ("billion laughs": `&a [x, x, ...]`, `&b [*a, *a, ...]`, ...). PyYAML shares the aliased
# objects, so parsing is cheap, but walking or copying the value (serializers, search, the DB)
# is not. So the expanded tree is counted with early exit, before anything uses it.
MAX_FM_NODES = 20_000
MAX_FM_DEPTH = 50


def check_tree(data: Any, max_nodes: int = MAX_FM_NODES, max_depth: int = MAX_FM_DEPTH) -> None:
    """Raise VaultParseError if `data` (after alias expansion) is too large or too deep."""
    count = 0
    stack: list[tuple[Any, int]] = [(data, 0)]
    while stack:
        value, depth = stack.pop()
        count += 1
        if count > max_nodes:
            raise VaultParseError(
                "The front matter is too large once its YAML anchors and aliases are expanded "
                f"(more than {max_nodes} values)."
            )
        if depth > max_depth:
            raise VaultParseError(
                f"The front matter is nested too deeply (more than {max_depth} levels), "
                "or a YAML alias points to itself."
            )
        if isinstance(value, dict):
            for k, v in value.items():
                stack.append((k, depth + 1))
                stack.append((v, depth + 1))
        elif isinstance(value, list | tuple | set):
            stack.extend((v, depth + 1) for v in value)


_TOP_KEY = re.compile(r"^([A-Za-z_][\w-]*)[ \t]*:(?:[ \t]|$)")


def check_duplicate_keys(text: str, line_offset: int = 0) -> None:
    """Refuse front matter with the same top-level key twice. YAML loaders keep the last one
    without a word, and the next write by Cairn would drop the first one (and the data in it)."""
    seen: dict[str, int] = {}
    for i, raw in enumerate(text.splitlines(), start=1):
        m = _TOP_KEY.match(raw)
        if not m:
            continue
        key = m.group(1)
        if key in seen:
            a, b = seen[key] + line_offset, i + line_offset
            raise VaultParseError(
                f"The key {key} appears twice (lines {a} and {b}). Keep one of them, or put "
                "the values together in one list.",
                b,
            )
        seen[key] = i


def load_yaml(text: str, *, line_offset: int = 0) -> Any:
    try:
        data = yaml.load(text, Loader=_Loader)  # noqa: S506 - safe loader
        if "*" in text:  # aliases only exist with '*'; skip the walk for normal files
            check_tree(data)
        return data
    except yaml.MarkedYAMLError as exc:
        mark = exc.problem_mark or exc.context_mark
        line = (mark.line + 1 + line_offset) if mark is not None else None
        problem = exc.problem or exc.context or "bad YAML"
        if "mapping values are not allowed" in problem:
            problem = (
                'a value that has ": " in it needs quotes, for example '
                'title: "Idea: use snow depth"'
            )
        raise VaultParseError(f"The front matter is not valid YAML: {problem}", line) from exc
    except yaml.YAMLError as exc:
        raise VaultParseError(f"The front matter is not valid YAML: {exc}") from exc


# --------------------------------------------------------------------------- file framing


def render_file(fm: dict[str, Any], body: str) -> str:
    """The exact text of a Markdown file with front matter."""
    out = "---\n" + dump_yaml(fm) + "---\n"
    if body:
        out += "\n" + body + "\n"
    return out


def split_front_matter(text: str) -> tuple[str | None, str, int]:
    """(yaml text or None, body, number of lines before the body). Exact inverse of render_file."""
    if text.startswith("﻿"):
        text = text[1:]
    text = text.replace("\r\n", "\n")
    if not text.startswith("---\n") and text != "---":
        return None, text, 0
    m = re.search(r"(?m)^(---|\.\.\.)[ \t]*$", text[4:])
    if m is None:
        raise VaultParseError("The front matter has no closing '---' line.", 1)
    fm_text = text[4 : 4 + m.start()]
    rest = text[4 + m.end() :]
    if rest.startswith("\n"):
        rest = rest[1:]
    head_lines = fm_text.count("\n") + 2
    if rest.startswith("\n"):
        rest = rest[1:]
        head_lines += 1
    if rest.endswith("\n"):
        rest = rest[:-1]
    return fm_text, rest, head_lines


MAX_FM_BYTES = 64 * 1024  # A11: a longer front matter is refused


def parse_file(text: str) -> tuple[dict[str, Any], str]:
    """(front matter dict, body). Raises VaultParseError."""
    fm_text, body, _ = split_front_matter(text)
    if fm_text is None:
        return {}, body
    if len(fm_text.encode("utf-8")) > MAX_FM_BYTES:
        raise VaultParseError("The front matter is larger than 64 KB.", 1)
    # YAML anchors and aliases stay allowed (small ones are handy); an alias bomb is refused
    # by load_yaml / check_tree before anything walks the tree
    data = load_yaml(fm_text, line_offset=1) if fm_text.strip() else {}
    if data is None:
        data = {}
    if isinstance(data, dict):
        check_duplicate_keys(fm_text, line_offset=1)
    if not isinstance(data, dict):
        raise VaultParseError("The front matter must be a list of 'key: value' lines.", 2)
    return {str(k): unwrap_links(v) for k, v in data.items()}, body


def _link_of(value: Any) -> str | None:
    """`[[x]]` typed without quotes is a list in a list for YAML: [["x"]] -> "[[x]]"."""
    if (
        isinstance(value, list)
        and len(value) == 1
        and isinstance(value[0], list)
        and len(value[0]) == 1
        and isinstance(value[0][0], str)
        and value[0][0].strip()
        and "[" not in value[0][0]
    ):
        return f"[[{value[0][0].strip()}]]"
    return None


def unwrap_links(value: Any) -> Any:
    """Lenient reading (SPEC-V2 S.5.12): a wikilink written without quotes (`part_of: [[x]]`,
    `related: [[[a]], [[b]]]`, or `- [[a]]` list items) comes back as the text "[[x]]" (or a
    list of such texts). Other values are returned as they are."""
    link = _link_of(value)
    if link is not None:
        return link
    if not isinstance(value, list) or not value:
        return value
    links = [_link_of(v) for v in value]
    if not any(x is not None for x in links):
        return value
    if all(x is not None or isinstance(v, str) for x, v in zip(links, value, strict=True)):
        return [x if x is not None else v for x, v in zip(links, value, strict=True)]
    return value


# --------------------------------------------------------------------------- body sections


def join_sections(main: str, sections: list[tuple[str, str]]) -> str:
    parts = [main] if main else []
    for heading, text in sections:
        if text:
            parts.append(f"## {heading}\n\n{text}")
    return "\n\n".join(parts)


def split_sections(body: str, headings: list[str]) -> tuple[str, dict[str, str]]:
    """Inverse of join_sections: (main text, {heading: text}). Headings match case-insensitively;
    the first occurrence of each known heading starts its section."""
    if not headings:
        return body, {}
    pat = re.compile(
        r"(?m)^##[ \t]+(" + "|".join(re.escape(h) for h in headings) + r")[ \t]*$", re.IGNORECASE
    )
    canon = {h.lower(): h for h in headings}
    found: list[tuple[int, int, str]] = []
    seen: set[str] = set()
    for m in pat.finditer(body):
        h = canon[m.group(1).lower()]
        if h in seen:
            continue
        seen.add(h)
        found.append((m.start(), m.end(), h))
    if not found:
        return body, {}
    main = _strip_tail(body[: found[0][0]])
    out: dict[str, str] = {}
    for i, (_start, end, h) in enumerate(found):
        stop = found[i + 1][0] if i + 1 < len(found) else len(body)
        chunk = body[end:stop]
        chunk = chunk[2:] if chunk.startswith("\n\n") else chunk.lstrip("\n")
        out[h] = _strip_tail(chunk) if i + 1 < len(found) else chunk
    return main, out


def _strip_tail(chunk: str) -> str:
    return chunk[:-2] if chunk.endswith("\n\n") else chunk.rstrip("\n")


# --------------------------------------------------------------------------- markers (posts, comments)

_MARKER = re.compile(r"(?m)^<!-- (post|comment):([A-Za-z0-9_-]+) -->[ \t]*$")


def find_markers(body: str, kind: str) -> list[tuple[str, int, int]]:
    """[(id, start, end)] of `<!-- kind:ID -->` lines."""
    return [(m.group(2), m.start(), m.end()) for m in _MARKER.finditer(body) if m.group(1) == kind]


def marker(kind: str, ident: str) -> str:
    return f"<!-- {kind}:{ident} -->"


# --------------------------------------------------------------------------- normalised values


def plain(value: Any) -> Any:
    """Plain Python value (for comparisons): ruamel/PyYAML types -> dict/list/str/int/float,
    dates and datetimes -> the strings Cairn writes."""
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, datetime):
        return fmt_datetime(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value)
    if isinstance(value, str):
        return str(value)
    return value


# --------------------------------------------------------------------------- merge (ruamel)


def _ruamel(sequence: int = 4, offset: int = 2) -> Any:
    from ruamel.yaml import YAML

    y = YAML(typ="rt")
    y.preserve_quotes = True
    y.width = 4096
    y.indent(mapping=2, sequence=sequence, offset=offset)
    return y


def list_indent(fm_text: str) -> tuple[int, int]:
    """(sequence, offset) of the list style a file uses, for ruamel: "key:\n  - a" (Cairn and
    Obsidian) is (4, 2); "key:\n- a" (some editors) is (2, 0). Cairn keeps the file's style."""
    lines = fm_text.split("\n")
    for prev, line in zip(lines, lines[1:], strict=False):
        if prev.rstrip().endswith(":") and not prev.startswith((" ", "-")):
            if line.startswith("- "):
                return 2, 0
            m = re.match(r"^( +)- ", line)
            if m:
                n = len(m.group(1))
                return n + 2, n
    return 4, 2


def merge_front_matter(old_fm_text: str, new_fm: dict[str, Any], managed: set[str]) -> str:
    """Update YAML text `old_fm_text` to the values of `new_fm`, keeping everything a person
    wrote that Cairn does not manage. Keys in `managed` that are not in `new_fm` are removed;
    other unknown keys stay. Returns the new YAML text (ends with a newline)."""
    y = _ruamel(*list_indent(old_fm_text))
    try:
        load_yaml(old_fm_text)  # refuses alias bombs before ruamel walks the tree
    except VaultParseError:
        return dump_yaml(new_fm)
    old = y.load(old_fm_text) if old_fm_text.strip() else None
    if old is None or not hasattr(old, "items"):
        return dump_yaml(new_fm)
    keys_new = list(new_fm)
    for k in list(old.keys()):
        if str(k) in managed and str(k) not in new_fm:
            del old[k]
    for i, k in enumerate(keys_new):
        v = new_fm[k]
        if k in old and plain(unwrap_links(plain(old[k]))) == plain(v):
            continue
        node = y.load(dump_yaml({k: v}))[k]
        if k in old:
            old[k] = node
            continue
        # insert after the closest previous key that exists, to keep Cairn's order
        pos = None
        for prev in reversed(keys_new[:i]):
            if prev in old:
                pos = list(old.keys()).index(prev) + 1
                break
        if pos is None:
            pos = 0
        old.insert(pos, k, node)
    buf = io.StringIO()
    y.dump(old, buf)
    out = buf.getvalue()
    return out if out.endswith("\n") else out + "\n"


# --------------------------------------------------------------------------- disk


def atomic_write(path: Path, data: bytes) -> None:
    """Write via a temp file in the same folder + rename (never a half-written file)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".cairn-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
