"""Module H: the standalone pointer checker (paths, metadata, statuses, online/offline modes)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from sqlalchemy import select

from cairn import checker
from cairn.models.data import Dataset, Location, Pointer


def _loc(root: str, name: str = "store", env_var: str = "") -> dict:
    return {"name": name, "root": root, "env_var": env_var}


def test_safe_target_stays_inside_root(tmp_path: Path):
    root = tmp_path / "root"
    (root / "a").mkdir(parents=True)
    outside = tmp_path / "secret.txt"
    outside.write_text("x")
    assert checker.safe_target(str(root), "a")[0] == str(root / "a")
    assert checker.safe_target(str(root), "../secret.txt")[0] is None
    assert checker.safe_target(str(root), "a/../../secret.txt")[0] is None
    assert checker.safe_target(str(root), str(outside))[0] is None
    assert checker.safe_target(None, str(outside))[0] is None
    assert checker.safe_target(None, str(outside), allow_absolute=True)[0] == str(outside)
    assert checker.safe_target(None, "rel/path")[0] is None
    # a symlink that leaves the root is refused unless allowed
    (root / "link").symlink_to(outside)
    target, reason = checker.safe_target(str(root), "link")
    assert target is None and "symlink" in reason
    assert checker.safe_target(str(root), "link", follow_symlinks=True)[0] == str(root / "link")


def test_resolve_root_and_vars(tmp_path: Path):
    env = {"DEMO_ROOT": str(tmp_path), "SUB": "x"}
    assert checker.resolve_root(_loc("/stored", env_var="DEMO_ROOT"), env, {})[0] == str(tmp_path)
    assert checker.resolve_root(_loc("/stored", env_var="NOT_SET"), env, {})[0] == "/stored"
    assert checker.resolve_root(_loc("", env_var="NOT_SET"), env, {}) == (
        None,
        "variable $NOT_SET is not set",
    )
    assert checker.resolve_root(_loc("${DEMO_ROOT}/sub"), env, {})[0] == f"{tmp_path}/sub"
    assert checker.resolve_root(_loc("/stored"), env, {"store": "/local"})[0] == "/local"
    assert checker.expand_vars("a/${SUB}/$SUB", env) == ("a/x/x", None)
    assert checker.expand_vars("a/${NOPE}", env) == (None, "NOPE")


def test_check_file_statuses(tmp_path: Path):
    f = tmp_path / "data.csv"
    f.write_text("a,b\n1,2\n")
    loc = _loc(str(tmp_path))
    res, _ = checker.check_pointer({"id": "p1", "path": "data.csv", "location": loc}, env={})
    assert res["status"] == "ok" and res["size_bytes"] == 8 and res["meta"]["mtime"]
    # a different recorded size -> changed
    res, _ = checker.check_pointer(
        {"id": "p1", "path": "data.csv", "location": loc, "size_bytes": 3}, env={}
    )
    assert res["status"] == "changed" and "size was 3" in res["note"]
    # a different recorded mtime -> changed
    res, _ = checker.check_pointer(
        {
            "id": "p1",
            "path": "data.csv",
            "location": loc,
            "meta": {"mtime": "2000-01-01T00:00:00Z"},
        },
        env={},
    )
    assert res["status"] == "changed"
    res, _ = checker.check_pointer({"id": "p2", "path": "nope.csv", "location": loc}, env={})
    assert res["status"] == "missing"
    res, why = checker.check_pointer({"id": "p3", "path": "../x", "location": loc}, env={})
    assert res is None and "leaves" in why
    res, why = checker.check_pointer({"id": "p4", "path": "https://x.org/a", "kind": "url"})
    assert res is None and "URL" in why
    res, why = checker.check_pointer({"id": "p5", "path": "${NOPE}/a", "location": loc}, env={})
    assert res is None and "NOPE" in why
    gone = _loc(str(tmp_path / "not-mounted"))
    res, why = checker.check_pointer({"id": "p6", "path": "data.csv", "location": gone}, env={})
    assert res is None and "not on this machine" in why


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
def test_no_access(tmp_path: Path):
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "f").write_text("x")
    locked.chmod(0)
    try:
        res, _ = checker.check_pointer(
            {"id": "p", "path": "locked/f", "location": _loc(str(tmp_path))}, env={}
        )
        assert res["status"] == "no_access"
    finally:
        locked.chmod(0o755)


def test_glob_pointer(tmp_path: Path):
    for y in (2019, 2020):
        (tmp_path / f"snow_{y}.nc").write_text("x" * 10)
    loc = _loc(str(tmp_path))
    res, _ = checker.check_pointer({"id": "g", "path": "snow_*.nc", "location": loc}, env={})
    assert res["status"] == "ok" and res["meta"]["matches"] == 2 and res["size_bytes"] == 20
    res, _ = checker.check_pointer({"id": "g", "path": "rain_*.nc", "location": loc}, env={})
    assert res["status"] == "missing"


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def test_zarr_v2_consolidated(tmp_path: Path):
    store = tmp_path / "snow.zarr"
    _write(
        store / ".zmetadata",
        {
            "zarr_consolidated_format": 1,
            "metadata": {
                ".zgroup": {"zarr_format": 2},
                ".zattrs": {"title": "Demo snow", "history": ["a", "b"]},
                "snow/.zarray": {
                    "shape": [365, 100, 120],
                    "dtype": "<f4",
                    "chunks": [30, 100, 120],
                },
                "snow/.zattrs": {"units": "%", "_ARRAY_DIMENSIONS": ["time", "y", "x"]},
                "time/.zarray": {"shape": [365], "dtype": "<i8", "chunks": [365]},
            },
        },
    )
    (store / "snow" / "0.0.0").parent.mkdir(parents=True)
    (store / "snow" / "0.0.0").write_bytes(b"\x00" * 64)  # a chunk: must never be read
    res, _ = checker.check_pointer(
        {"id": "z", "path": "snow.zarr", "kind": "zarr", "location": _loc(str(tmp_path))}, env={}
    )
    meta = res["meta"]
    assert res["status"] == "ok" and meta["format"] == "zarr" and meta["zarr_format"] == 2
    assert meta["attrs"] == {"title": "Demo snow", "history": ["a", "b"]}
    assert meta["variables"]["snow"] == {
        "shape": [365, 100, 120],
        "dtype": "<f4",
        "chunks": [30, 100, 120],
        "dims": ["time", "y", "x"],
        "units": "%",
    }
    assert "size_bytes" not in res  # folders: no size walk


def test_zarr_v2_plain_group_and_v3(tmp_path: Path):
    g = tmp_path / "g.zarr"
    _write(g / ".zgroup", {"zarr_format": 2})
    _write(g / "t2m" / ".zarray", {"shape": [10], "dtype": "<f8", "chunks": [10]})
    _write(g / "t2m" / ".zattrs", {"units": "K"})
    meta = checker.zarr_meta(str(g))
    assert meta["consolidated"] is False and meta["variables"]["t2m"]["units"] == "K"

    v3 = tmp_path / "v3.zarr"
    _write(
        v3 / "zarr.json",
        {
            "zarr_format": 3,
            "node_type": "group",
            "attributes": {"source": "demo"},
            "consolidated_metadata": {
                "kind": "inline",
                "metadata": {
                    "pr": {
                        "node_type": "array",
                        "shape": [5, 4],
                        "data_type": "float32",
                        "chunk_grid": {"name": "regular", "configuration": {"chunk_shape": [5, 4]}},
                        "dimension_names": ["time", "x"],
                        "attributes": {"units": "mm"},
                    }
                },
            },
        },
    )
    meta = checker.zarr_meta(str(v3))
    assert meta["zarr_format"] == 3 and meta["attrs"] == {"source": "demo"}
    assert meta["variables"]["pr"] == {
        "shape": [5, 4],
        "dtype": "float32",
        "chunks": [5, 4],
        "dims": ["time", "x"],
        "units": "mm",
    }
    v3b = tmp_path / "v3b.zarr"
    _write(v3b / "zarr.json", {"zarr_format": 3, "node_type": "group", "attributes": {}})
    _write(v3b / "tas" / "zarr.json", {"node_type": "array", "shape": [2], "data_type": "int16"})
    assert checker.zarr_meta(str(v3b))["variables"]["tas"]["dtype"] == "int16"
    assert checker.zarr_meta(str(tmp_path)) is None


def test_parquet_meta_optional(tmp_path: Path):
    f = tmp_path / "t.parquet"
    f.write_bytes(b"PAR1....PAR1")
    meta = checker.parquet_meta(str(f))
    try:
        import pyarrow  # noqa: F401
    except ImportError:
        assert meta is None  # no pyarrow: skipped quietly
    else:
        assert meta["format"] == "parquet"


def test_offline_main_and_location_filter(tmp_path: Path, capsys, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "a.txt").write_text("hello")
    monkeypatch.setenv("DEMO_DATA_ROOT", str(data))
    export = {
        "format": "cairn-pointers",
        "version": 1,
        "pointers": [
            {"id": "1", "path": "a.txt", "location": _loc("/nowhere", "store", "DEMO_DATA_ROOT")},
            {"id": "2", "path": "b.txt", "location": _loc("/nowhere", "store", "DEMO_DATA_ROOT")},
            {"id": "3", "path": "c.txt", "location": _loc("/other", "other")},
        ],
    }
    pfile = tmp_path / "pointers.json"
    pfile.write_text(json.dumps(export))
    out = tmp_path / "report.json"
    code = checker.main(["--pointers", str(pfile), "--report", str(out), "--location", "store"])
    assert code == 0
    rep = json.loads(out.read_text())
    assert rep["format"] == "cairn-check-report"
    assert [(r["id"], r["status"]) for r in rep["results"]] == [("1", "ok"), ("2", "missing")]
    assert rep["counts"]["ok"] == 1 and rep["counts"]["missing"] == 1
    printed = capsys.readouterr().out
    assert "Checked 2 pointers: 1 ok" in printed and "apply-report" in printed
    assert checker.main([]) == 2  # no mode given
    assert checker.main(["--server", "ftp://x", "--project", "p", "--token", "t"]) == 2


def test_online_mode_posts_results(
    client, make_user, make_project, make_agent_token, db, tmp_path: Path, monkeypatch
):
    owner = make_user("ada@example.org")
    p = make_project(owner)
    data = tmp_path / "store"
    data.mkdir()
    (data / "snow.csv").write_text("x" * 42)
    loc = Location(project_id=p.id, name="store", kind="hpc", root=str(data), env_var="")
    ds = Dataset(project_id=p.id, name="Snow", slug="snow")
    db.add_all([loc, ds])
    db.flush()
    db.add_all(
        [
            Pointer(
                project_id=p.id,
                owner_type="dataset",
                owner_id=ds.id,
                location_id=loc.id,
                path="snow.csv",
            ),
            Pointer(
                project_id=p.id,
                owner_type="dataset",
                owner_id=ds.id,
                location_id=loc.id,
                path="gone.csv",
            ),
        ]
    )
    db.commit()
    tok = make_agent_token(owner, agent_name="checker", kind="custom")

    def fake_http(method, url, token, body=None):
        assert url.startswith("http://testserver/api/projects/")
        path = url[len("http://testserver") :]
        r = client.request(method, path, json=body, headers={"Authorization": f"Bearer {token}"})
        if r.status_code >= 400:
            raise checker.CheckerError(f"{r.status_code}: {r.text}")
        return r.json()

    monkeypatch.setattr(checker, "http_json", fake_http)
    code = checker.main(
        ["--server", "http://testserver", "--project", p.slug, "--token", tok.token, "-q"]
    )
    assert code == 0
    db.rollback()
    rows = {x.path: x for x in db.scalars(select(Pointer).where(Pointer.project_id == p.id))}
    assert rows["snow.csv"].status == "ok" and rows["snow.csv"].size_bytes == 42
    assert rows["snow.csv"].meta["mtime"] and rows["snow.csv"].last_checked_at is not None
    assert rows["gone.csv"].status == "missing"

    # second run: unchanged -> still ok; then the file grows -> changed
    assert (
        checker.main(
            ["--server", "http://testserver", "--project", p.slug, "--token", tok.token, "-q"]
        )
        == 0
    )
    (data / "snow.csv").write_text("x" * 50)
    assert (
        checker.main(
            ["--server", "http://testserver", "--project", p.slug, "--token", tok.token, "-q"]
        )
        == 0
    )
    db.rollback()  # end the old read snapshot
    assert db.get(Pointer, rows["snow.csv"].id).status == "changed"

    # a read-only token cannot post results
    ro = make_agent_token(owner, scopes=("read",), agent_name="ro", kind="custom")
    assert (
        checker.main(
            ["--server", "http://testserver", "--project", p.slug, "--token", ro.token, "-q"]
        )
        == 2
    )


def test_offline_report_from_old_pointers_export_still_finds_changes(
    client, make_user, make_project, make_user_token, db, tmp_path: Path
):
    """Regression: the offline checker compares with the (maybe old) pointers.json only. The
    server must compare with the size and change time it stored, so a change is not lost."""
    owner = make_user("ada@example.org")
    p = make_project(owner)
    data = tmp_path / "store"
    (data / "raw").mkdir(parents=True)
    (data / "raw" / "a.nc").write_bytes(b"x" * 3000)
    loc = Location(project_id=p.id, name="store", kind="local", root=str(data), env_var="")
    ds = Dataset(project_id=p.id, name="Snow", slug="snow")
    db.add_all([loc, ds])
    db.flush()
    ptr = Pointer(
        project_id=p.id,
        owner_type="dataset",
        owner_id=ds.id,
        location_id=loc.id,
        path="raw/*.nc",
        kind="netcdf",
    )
    db.add(ptr)
    db.commit()
    headers = make_user_token(owner)
    # the export is made once, before any check, and reused for every later run
    export = [{"id": ptr.id, "path": ptr.path, "kind": "netcdf", "location": _loc(str(data))}]

    def run_and_apply(pointers: list[dict]) -> dict:
        report = checker.check_all(pointers)
        totals = {"updated": 0, "changed": 0}
        for body in checker.post_results_payload(report):
            r = client.post(f"/api/projects/{p.slug}/pointers/check", json=body, headers=headers)
            assert r.status_code == 200, r.text
            totals["updated"] += r.json()["updated"]
            totals["changed"] += r.json()["changed"]
        db.rollback()
        db.expire_all()  # read what the server stored
        return totals

    assert run_and_apply(export) == {"updated": 1, "changed": 1}  # unknown -> ok
    row = db.get(Pointer, ptr.id)
    assert (row.status, row.size_bytes) == ("ok", 3000)
    first_mtime = row.meta["mtime"]

    # the file grows; the same old export is used again: the checker alone says "ok"
    with open(data / "raw" / "a.nc", "ab") as f:
        f.write(b"y" * 2000)
    later = os.stat(data / "raw" / "a.nc").st_mtime + 120
    os.utime(data / "raw" / "a.nc", (later, later))
    assert checker.check_all(export)["results"][0]["status"] == "ok"
    assert run_and_apply(export) == {"updated": 1, "changed": 1}
    row = db.get(Pointer, ptr.id)
    assert (row.status, row.size_bytes) == ("changed", 5000)
    assert "size was 3000, now 5000" in row.note and row.meta["mtime"] != first_mtime

    # an export from after the first check (size 3000) makes the checker say "changed", but
    # Cairn already knows 5000: nothing changed since the last check, so it is ok again
    newer_export = [{**export[0], "size_bytes": 3000, "meta": {"mtime": first_mtime}}]
    assert checker.check_all(newer_export)["results"][0]["status"] == "changed"
    assert run_and_apply(newer_export) == {"updated": 1, "changed": 1}
    row = db.get(Pointer, ptr.id)
    assert (row.status, row.size_bytes, row.note) == ("ok", 5000, "")
    # missing stays missing, whatever was stored
    (data / "raw" / "a.nc").unlink()
    run_and_apply(export)
    assert db.get(Pointer, ptr.id).status == "missing"


# --------------------------------------------------------------------------- old Pythons


def _checker_source() -> str:
    return Path(checker.__file__).read_text(encoding="utf-8")


def test_checker_source_runs_on_python36():
    """Regression: the standalone checker must compile and import on Python 3.6 (clariden's
    default python3). `from __future__ import annotations`, PEP 604 `X | Y` and PEP 585
    `dict[...]` annotations all fail there at compile or import time."""
    import ast

    src = _checker_source()
    tree = ast.parse(src, feature_version=(3, 6))
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            pytest.fail(
                "checker.py must not use `from __future__ import ...` (3.6 has no annotations)"
            )

    anns: list[ast.AST] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            a = node.args
            for arg in [*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg]:
                if arg is not None and arg.annotation is not None:
                    anns.append(arg.annotation)
            if node.returns is not None:
                anns.append(node.returns)
        elif isinstance(node, ast.AnnAssign):
            anns.append(node.annotation)
        assert not isinstance(node, ast.NamedExpr), "no walrus (3.8+)"
        assert not (isinstance(node, (ast.FunctionDef,)) and node.args.posonlyargs), "no `/` (3.8+)"
    for ann in anns:
        for sub in ast.walk(ann):
            assert not (isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.BitOr)), (
                f"`X | Y` annotation at line {ann.lineno} (use Optional/Union)"
            )
            if isinstance(sub, ast.Subscript) and isinstance(sub.value, ast.Name):
                assert sub.value.id not in {"dict", "list", "tuple", "set", "type"}, (
                    f"`{sub.value.id}[...]` annotation at line {ann.lineno} (use typing.Dict/List)"
                )
    for name in ("fromisoformat", "removeprefix", "removesuffix", "capture_output", "datetime.UTC"):
        assert name not in src, f"{name} is not in Python 3.6"


def test_check_script_writes_runnable_checker(tmp_path: Path):
    from typer.testing import CliRunner

    from cairn.cli import app

    out = tmp_path / "cairn_checker.py"
    res = CliRunner().invoke(app, ["check", "script", "-o", str(out)])
    assert res.exit_code == 0, res.output
    assert "Python 3.6" in res.output
    assert "from __future__ import annotations\n" not in out.read_text(encoding="utf-8")
