"""The project export as a .zip, streamed (release 0.2.0; functional plan "Later" item 3).

`GET /api/projects/{slug}/export.zip` gives the project folder (without .git; Cairn-style links
like `[[issue:12]]` become links Obsidian can open). With `?history=1` the .zip also has:

    <slug>/...                  the project folder, as before
    <slug>.bundle               the full git history of the folder (`git bundle`)
    tables/runs.csv             one row per run: settings and metrics as columns
    tables/results.csv          one row per result: status, outcome, trust chip, evidence
    papers.bib                  the library as BibTeX
    README.md                   what is in the .zip and how to restore it

It answers "can we leave?": the bundle restores the folder with every version
(`git clone <slug>.bundle <slug>-git`), and `cairn vault rebuild` (or opening the folder as a project,
`POST /import-folder`) makes the database again from it.

The .zip is never held in memory: `zip_stream` writes it to a small buffer that is sent and
emptied after every chunk. Files are copied in 1 MB chunks. The tables and the BibTeX file are
written to a temp folder first, row by row. The bundle is a temp file too. The temp folder is
removed when the download ends (or is cancelled).
"""

from __future__ import annotations

import csv
import logging
import os
import shutil
import tempfile
import threading
import time
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

log = logging.getLogger(__name__)

CHUNK = 1 << 20  # 1 MB
RUN_BATCH = 500


@dataclass
class ExportPlan:
    """What the route knows before the stream starts (no request state is read later)."""

    project_id: str
    slug: str
    name: str
    pdir: Path
    history: bool
    base_url: str  # for the item URLs in the tables
    by: str  # who downloaded it (for the README)

    @property
    def tables_dir(self) -> str:
        # a project called "tables" keeps its own folder name free
        return "tables" if self.slug != "tables" else "tables-export"

    @property
    def git_dir(self) -> str:
        """The folder `git clone <slug>.bundle` makes in the README: never `<slug>/` (the .zip
        has that folder already, so git would refuse) and never a name of the .zip itself."""
        name = f"{self.slug}-git"
        taken = {self.slug, self.tables_dir}
        while name in taken:
            name += "-1"
        return name


# --------------------------------------------------------------------------- the zip stream


class _Sink:
    """A write-only file for zipfile that keeps the bytes until `drain` takes them. zipfile sees
    an unseekable stream and writes data descriptors, so nothing needs to go back."""

    def __init__(self) -> None:
        self._parts: list[bytes] = []
        self._pos = 0

    def write(self, b: bytes) -> int:
        if b:
            self._parts.append(bytes(b))
            self._pos += len(b)
        return len(b)

    def tell(self) -> int:
        return self._pos

    def flush(self) -> None:
        pass

    def seekable(self) -> bool:
        return False

    def drain(self) -> bytes:
        out = b"".join(self._parts)
        self._parts.clear()
        return out


def _file_entry(
    zf: zipfile.ZipFile, sink: _Sink, src: Path, arcname: str, compress: bool = True
) -> Iterator[bytes]:
    info = zipfile.ZipInfo.from_file(src, arcname)
    info.compress_type = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
    with src.open("rb") as fh, zf.open(info, "w") as dst:
        while True:
            chunk = fh.read(CHUNK)
            if not chunk:
                break
            dst.write(chunk)
            data = sink.drain()
            if data:
                yield data
    data = sink.drain()
    if data:
        yield data


def _bytes_entry(zf: zipfile.ZipFile, sink: _Sink, arcname: str, data: bytes) -> Iterator[bytes]:
    info = zipfile.ZipInfo(arcname, date_time=time.localtime()[:6])
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    zf.writestr(info, data)
    out = sink.drain()
    if out:
        yield out


def folder_files(pdir: Path) -> list[str]:
    """The files of the project folder that go into the .zip (posix paths, sorted): no .git,
    no reserved folders, no Cairn cache, no symlinks, nothing outside the folder."""
    from cairn.vault import reader

    out = []
    root = pdir.resolve()
    for base, dirs, files in os.walk(pdir):
        dirs[:] = sorted(
            d
            for d in dirs
            if d != ".git"
            and not (Path(base) == pdir and d in reader.RESERVED_DIRS)
            and not (Path(base) == pdir / ".cairn" and d == "cache")  # local notes of Cairn
        )
        for f in sorted(files):
            full = Path(base) / f
            if full.is_symlink():
                continue
            try:
                if root not in full.resolve().parents:
                    continue
            except OSError:
                continue
            out.append(full.relative_to(pdir).as_posix())
    return out


def zip_stream(
    plan: ExportPlan,
    session_factory: Callable[[], Session],
    rewrite_links: Callable[[Session, str, str], str],
) -> Iterator[bytes]:
    """Yield the .zip in chunks. `rewrite_links(db, project_id, text)` turns Cairn-style links
    into Obsidian links (api/vault.obsidian_links)."""
    tmp = Path(tempfile.mkdtemp(prefix="cairn-export-"))
    sink = _Sink()
    try:
        extras: list[tuple[str, Path, bool]] = []  # (arcname, file, compress)
        notes: dict[str, str] = {}
        if plan.history:
            bundle, why = make_bundle(plan.pdir, tmp / f"{plan.slug}.bundle")
            if bundle is not None:
                extras.append((f"{plan.slug}.bundle", bundle, False))
            else:
                notes["bundle"] = why
            db = session_factory()
            try:
                counts = write_tables(db, plan, tmp)
            finally:
                db.rollback()
                db.close()
            for name in ("runs.csv", "results.csv"):
                extras.append((f"{plan.tables_dir}/{name}", tmp / name, True))
            extras.append(("papers.bib", tmp / "papers.bib", True))
            readme = readme_text(plan, bundle is not None, notes, counts)
        with zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            if plan.history:
                yield from _bytes_entry(zf, sink, "README.md", readme.encode("utf-8"))
                for arc, path, compress in extras:
                    yield from _file_entry(zf, sink, path, arc, compress)
            db = session_factory()
            try:
                for rel in folder_files(plan.pdir):
                    src = plan.pdir / rel
                    arc = f"{plan.slug}/{rel}"
                    if rel.endswith(".md") and not rel.startswith(".cairn/"):
                        try:
                            text = src.read_text("utf-8")
                        except (OSError, UnicodeDecodeError):
                            text = None
                        if text is not None and "[[" in text:
                            out = rewrite_links(db, plan.project_id, text)
                            if out != text:
                                yield from _bytes_entry(zf, sink, arc, out.encode("utf-8"))
                                continue
                    try:
                        yield from _file_entry(zf, sink, src, arc)
                    except FileNotFoundError:  # removed while we read the folder
                        continue
            finally:
                db.rollback()
                db.close()
        data = sink.drain()
        if data:
            yield data
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- git bundle


_bundle_locks: dict[str, threading.Lock] = {}
_bundle_locks_guard = threading.Lock()


def _bundle_lock(pdir: Path) -> threading.Lock:
    """One `git bundle` at a time for each project (parallel downloads wait for each other, not
    for the project's commits)."""
    key = str(pdir)
    with _bundle_locks_guard:
        return _bundle_locks.setdefault(key, threading.Lock())


def make_bundle(pdir: Path, dest: Path) -> tuple[Path | None, str]:
    """`git bundle create` of the folder: every branch and tag with all their history. Pending
    commits of Cairn are made first. Returns (path, "") or (None, why there is none).

    The project's git lock (gitops.lock) is NOT held while git writes the bundle: that can take
    minutes, and every commit of the project takes that lock. git reads the refs once and then
    only objects, which never change, so commits made meanwhile are simply not in the bundle."""
    from cairn.vault import gitops

    if not gitops.available():
        return None, "git is not installed on the server."
    if not gitops.is_repo(pdir):
        return None, "the project folder has no git history on this server (git is off)."
    gitops.flush(pdir)
    try:
        if gitops.resolve(pdir, "HEAD") is None:  # takes the git lock for a moment only
            return None, "the project folder has no commit yet."
        with _bundle_lock(pdir):
            gitops.run(
                pdir, "bundle", "create", str(dest), "HEAD", "--branches", "--tags", timeout=900
            )
    except gitops.GitError as e:
        log.warning("git bundle failed for %s: %s", pdir, e)
        return None, f"git could not make the bundle ({e})."
    return dest, ""


# --------------------------------------------------------------------------- tables


def _iso(ts: datetime | None) -> str:
    if ts is None:
        return ""
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return ts.isoformat(timespec="seconds")


def _who(row: Any) -> str:
    by = getattr(row, "created_by", None) or {}
    user = (by.get("user") or {}).get("name") if isinstance(by, dict) else None
    agent = (by.get("agent") or {}).get("name") if isinstance(by, dict) else None
    if agent:
        return f"{agent} (for {user or 'someone'})"
    return user or ""


def write_tables(db: Session, plan: ExportPlan, out: Path) -> dict[str, int]:
    """tables/runs.csv, tables/results.csv and papers.bib into `out`. Returns the counts."""
    from cairn.models.core import Project

    project = db.get(Project, plan.project_id)
    if project is None:
        raise ValueError("Project not found")
    return {
        "runs": write_runs_csv(db, project, out / "runs.csv", plan.base_url),
        "results": write_results_csv(db, project, out / "results.csv", plan.base_url),
        "papers": write_bib(db, project, out / "papers.bib"),
    }


def write_runs_csv(db: Session, project: Any, path: Path, base_url: str = "") -> int:
    """The columns of `cairn runs export` (experiments.runs_csv), plus `url`; written row by
    row in two passes (the first finds the setting and metric columns)."""
    from cairn import entities
    from cairn import experiments as xp
    from cairn.models.log import Run

    base = select(Run).where(Run.project_id == project.id).order_by(Run.created_at, Run.id)
    ckeys: set[str] = set()
    mkeys: set[str] = set()
    for r in db.scalars(base.execution_options(yield_per=RUN_BATCH)):
        ckeys.update(xp.flatten(r.config or {}))
        mkeys.update(xp.numeric_metrics(r))
    cols, mcols = sorted(ckeys), sorted(mkeys)
    head = ["id", "name", "group", "status", "seed", "created", "commit", "tracker_url"]
    head += [f"config.{k}" for k in cols] + [f"metric.{k}" for k in mcols] + ["url"]
    n = 0
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow([xp.csv_safe(h) for h in head])
        for r in db.scalars(base.execution_options(yield_per=RUN_BATCH)):
            conf = xp.flatten(r.config or {})
            mets = xp.numeric_metrics(r)
            code = r.code if isinstance(r.code, dict) else {}
            seed = xp.run_seed(r)
            row: list[Any] = [
                r.id,
                r.name,
                r.group or "",
                r.status,
                "" if seed is None else xp._text(seed),
                _iso(r.started_at or r.created_at),
                code.get("commit") or "",
                r.tracker_url or "",
            ]
            row += [xp._text(conf[k]) if k in conf else "" for k in cols]
            row += [xp.repr_num(mets[k]) if k in mets else "" for k in mcols]
            row.append(base_url + entities.entity_url(db, project.slug, "run", r))
            w.writerow([xp.csv_safe(c) for c in row])
            n += 1
    return n


def write_results_csv(db: Session, project: Any, path: Path, base_url: str = "") -> int:
    """One row per result: id, title, status, outcome, trust (the chip's words), stage,
    created, by, checked_by, checked_at, check_note, evidence (refs), url."""
    from cairn import entities, trust
    from cairn import experiments as xp
    from cairn.models.log import Finding

    head = [
        "id",
        "title",
        "status",
        "outcome",
        "trust",
        "stage",
        "created",
        "by",
        "checked_by",
        "checked_at",
        "check_note",
        "evidence",
        "url",
    ]
    ids = list(
        db.scalars(
            select(Finding.id)
            .where(Finding.project_id == project.id)
            .order_by(Finding.created_at, Finding.id)
        )
    )
    n = 0
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(head)
        for i in range(0, len(ids), 200):
            chunk = ids[i : i + 200]
            rows = list(db.scalars(select(Finding).where(Finding.id.in_(chunk))))
            rows.sort(key=lambda f: chunk.index(f.id))
            try:
                chips = trust.finding_trust_states(db, project, rows)
            except Exception:  # noqa: BLE001 - the table matters more than the chip
                log.exception("trust states failed in the export")
                chips = {}
            ev = trust.evidence_refs(db, chunk)
            for f in rows:
                chip = chips.get(f.id)
                checked = f.checked_by
                row = [
                    f.id,
                    f.title,
                    f.status,
                    f.outcome,
                    chip.label if chip is not None else "",
                    f.stage or "",
                    _iso(f.created_at),
                    _who(f),
                    checked["name"] if checked else "",
                    _iso(f.checked_at),
                    f.check_note or "",
                    " ".join(f"{t}:{x}" for t, x in ev.get(f.id, [])),
                    base_url + entities.entity_url(db, project.slug, "finding", f),
                ]
                w.writerow([xp.csv_safe(c) for c in row])
                n += 1
    return n


def write_bib(db: Session, project: Any, path: Path) -> int:
    """The library as BibTeX, like Literature › Export BibTeX (papers sorted by citekey; a
    paper without a citekey gets one in the file only)."""
    from cairn.api.papers import _taken_citekeys, base_citekey, bibtex_entry, unique_citekey
    from cairn.models.lit import Paper

    papers = list(
        db.scalars(
            select(Paper).where(Paper.project_id == project.id).order_by(Paper.created_at, Paper.id)
        )
    )
    taken = _taken_citekeys(db, project.id)
    keyed: list[tuple[str, Any]] = []
    for p in papers:
        key = p.citekey
        if not key:
            key = unique_citekey(base_citekey(p.authors, p.year, p.title), taken)
            taken.add(key)
        keyed.append((key, p))
    keyed.sort(key=lambda kp: kp[0].lower())
    n = len(keyed)
    with path.open("w", encoding="utf-8") as fh:
        fh.write(
            f"% {project.name}: {n} {'paper' if n == 1 else 'papers'}, exported from Cairn\n\n"
        )
        for key, p in keyed:
            fh.write(bibtex_entry(p, key))
            fh.write("\n")
    return n


# --------------------------------------------------------------------------- README


def _n(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def readme_text(
    plan: ExportPlan, has_bundle: bool, notes: dict[str, str], counts: dict[str, int]
) -> str:
    s, t, g = plan.slug, plan.tables_dir, plan.git_dir
    day = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"# {plan.name}: export with history",
        "",
        f"Exported from Cairn on {day} by {plan.by}.",
        "",
        "## What is in this .zip",
        "",
        f"- `{s}/`: the project folder: every item as a Markdown file (open it in Obsidian or any "
        "editor). Links between items are written so Obsidian can open them.",
    ]
    if has_bundle:
        lines.append(
            f"- `{s}.bundle`: the full git history of the project folder (every version of "
            "every file, who changed it and when)."
        )
    else:
        lines.append(f"- No git history: {notes.get('bundle', 'not available.')}")
    lines += [
        f"- `{t}/runs.csv`: {_n(counts.get('runs', 0), 'run')}, one per row, with their "
        "settings (`config.*`) and numbers (`metric.*`).",
        f"- `{t}/results.csv`: {_n(counts.get('results', 0), 'result')}, with status, outcome, "
        "the trust chip and their evidence.",
        f"- `papers.bib`: {_n(counts.get('papers', 0), 'paper')} of the library as BibTeX.",
        "",
        "## Restore",
        "",
    ]
    if has_bundle:
        lines += [
            "1. Get the folder with its history back from the bundle (in the folder where you "
            "unzipped this .zip):",
            "",
            "   ```sh",
            f"   git clone {s}.bundle {g}",
            f"   git -C {g} log --oneline | head",
            "   ```",
            "",
            f"   `{g}/` has the same files and the same history as the project folder had. "
            f"(The copy in `{s}/` of this .zip has the same files, with Obsidian-style links "
            "and without the history.)",
            "",
        ]
    else:
        lines += [f"1. Use the folder `{s}/` of this .zip.", ""]
    lines += [
        "2. To use it in a Cairn server again (as a server admin, on the server):",
        "",
        "   ```sh",
        f"   cairn vault import ./{g if has_bundle else s}        # copies the folder"
        + (" with its git history" if has_bundle else ""),
        "   ```",
        "",
        "   Cairn reads the files and makes its database again (the slug must be free; "
        "`--slug` picks another one). An admin can also use Import folder in the web app.",
        "",
        "3. Without Cairn, the folder is plain Markdown in git: read it in any editor, and the "
        "tables in any spreadsheet or with pandas.",
        "",
        "People's accounts, tokens and notifications are not in the files; they stay on the "
        "server.",
        "",
    ]
    return "\n".join(lines)
