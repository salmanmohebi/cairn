#!/usr/bin/env python3
"""Cairn pointer checker. Runs on the machine that can see the data; never uploads data.

This is ONE file that needs only the Python standard library (3.6+). Copy it to a cluster and run
it there. It checks that each pointer still exists and records size, modification time and light
metadata (zarr variables, shapes, dtypes and units; parquet schema when pyarrow is installed;
netCDF/GeoTIFF headers when netCDF4/rasterio are installed). It never reads data arrays.

Online mode (the machine can reach the Cairn server):

    python checker.py --server https://cairn.example.org --project my-project [--location NAME]
    (the token is read from $CAIRN_TOKEN, or give --token)

Offline mode (no network on the data machine):

    cairn pointers export -o pointers.json            # on your laptop
    python checker.py --pointers pointers.json --report report.json   # on the cluster
    cairn check apply-report report.json              # back on your laptop

How paths are found: a pointer path is relative to its location root. The root comes from the
location's environment variable (e.g. $DEMO_DATA_ROOT) when it is set here, else from the stored
root, or from --root NAME=PATH. "${VAR}" parts of paths are filled from the environment.

Safety: checks stay inside the location root ("..", absolute paths and symlinks that leave the
root are refused, unless you pass --allow-absolute / --follow-symlinks). Only metadata files
(.zmetadata, zarr.json, .zarray, .zattrs, file footers) are read.
"""

# ruff: noqa: UP006, UP007, UP035, UP045
# Keep this file runnable on old cluster Pythons (3.6+, e.g. the default python3 on many HPC
# systems): no `from __future__ import annotations`, no `X | Y` or `dict[...]` in annotations
# (use typing.Dict/Optional), no walrus, and no stdlib functions newer than 3.6.
# tests/test_checker.py guards this.

import argparse
import glob
import json
import os
import re
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

UTC = timezone.utc  # noqa: UP017
CHECKER_VERSION = "1"
REPORT_FORMAT = "cairn-check-report"
POINTERS_FORMAT = "cairn-pointers"
MAX_JSON_BYTES = 50 * 1024 * 1024
MAX_VARIABLES = 500
MAX_ATTRS = 50
MAX_GLOB_MATCHES = 10000
MAX_DIR_ENTRIES = 100000
POST_CHUNK = 1000
VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")
STATUSES = ("ok", "missing", "changed", "no_access")


class CheckerError(Exception):
    """A problem that stops the whole run (bad file, server error)."""


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- paths


def expand_vars(text: str, env: Dict[str, str]) -> Tuple[Optional[str], Optional[str]]:
    """Fill ${VAR} / $VAR from env. Returns (text, None) or (None, name of the missing var)."""
    missing: List[str] = []

    def sub(m: Any) -> str:  # re.Match
        name = m.group(1) or m.group(2)
        if name not in env:
            missing.append(name)
            return ""
        return env[name]

    out = VAR_RE.sub(sub, text)
    if missing:
        return None, missing[0]
    return out, None


def resolve_root(
    location: Optional[Dict[str, Any]], env: Dict[str, str], roots: Dict[str, str]
) -> Tuple[Optional[str], str]:
    """The folder a location points to on this machine. Returns (root or None, how it was found)."""
    if not location:
        return None, "no location"
    name = str(location.get("name") or "")
    if name and name in roots:
        return roots[name], "--root"
    var = str(location.get("env_var") or "").strip().lstrip("$").strip("{}")
    if var and env.get(var):
        return env[var], "$" + var
    root = str(location.get("root") or "")
    if root:
        expanded, missing = expand_vars(root, env)
        if expanded is None:
            return None, f"variable ${missing} is not set"
        return expanded, "stored root"
    if var:
        return None, f"variable ${var} is not set"
    return None, "the location has no root"


def _inside(root: str, target: str) -> bool:
    root = os.path.normpath(root)
    target = os.path.normpath(target)
    try:
        return os.path.commonpath([root, target]) == root
    except ValueError:
        return False


def safe_target(
    root: Optional[str],
    path: str,
    allow_absolute: bool = False,
    follow_symlinks: bool = False,
) -> Tuple[Optional[str], str]:
    """Join root and path safely. Returns (absolute path, "") or (None, reason it is refused)."""
    if os.path.isabs(path):
        if root and _inside(root, path):
            target = os.path.normpath(path)
        elif allow_absolute:
            return os.path.normpath(path), ""
        elif root:
            return None, "the path is outside the location root"
        else:
            return None, "absolute path without a location (use --allow-absolute)"
    else:
        if not root:
            return None, "no location root for a relative path"
        target = os.path.normpath(os.path.join(root, path))
        if not _inside(root, target):
            return None, "the path leaves the location root"
    if not follow_symlinks and root and os.path.lexists(target):
        real_root = os.path.realpath(root)
        if not _inside(real_root, os.path.realpath(target)):
            return None, "a symlink leads outside the location root (use --follow-symlinks)"
    return target, ""


# --------------------------------------------------------------------------- metadata readers


def _read_json(path: str) -> Optional[Any]:
    try:
        if os.path.getsize(path) > MAX_JSON_BYTES:
            return None
        with open(path, "rb") as fh:
            return json.loads(fh.read().decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _small_attrs(attrs: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    if not isinstance(attrs, dict):
        return out
    for k, v in attrs.items():
        if len(out) >= MAX_ATTRS:
            break
        if isinstance(v, str):
            out[str(k)] = v[:500]
        elif isinstance(v, (int, float, bool)) or v is None:
            out[str(k)] = v
        elif (
            isinstance(v, list)
            and len(v) <= 20
            and all(isinstance(x, (int, float, str)) for x in v)
        ):
            out[str(k)] = [x[:100] if isinstance(x, str) else x for x in v]
    return out


def _var_info(array_meta: Dict[str, Any], attrs: Dict[str, Any], v3: bool) -> Dict[str, Any]:
    info: Dict[str, Any] = {"shape": array_meta.get("shape")}
    if v3:
        info["dtype"] = str(array_meta.get("data_type", ""))
        grid = array_meta.get("chunk_grid") or {}
        conf = grid.get("configuration") if isinstance(grid, dict) else None
        if isinstance(conf, dict) and conf.get("chunk_shape"):
            info["chunks"] = conf["chunk_shape"]
        dims = array_meta.get("dimension_names")
    else:
        info["dtype"] = str(array_meta.get("dtype", ""))
        if array_meta.get("chunks"):
            info["chunks"] = array_meta["chunks"]
        dims = attrs.get("_ARRAY_DIMENSIONS")
    if isinstance(dims, list):
        info["dims"] = [str(d) for d in dims]
    for key in ("units", "long_name", "standard_name"):
        if isinstance(attrs.get(key), str):
            info[key] = attrs[key][:200]
    return info


def zarr_meta(path: str) -> Optional[Dict[str, Any]]:
    """Variables, shapes, dtypes and units of a zarr store (v2 or v3). Reads metadata only."""
    variables: Dict[str, Any] = {}
    out: Dict[str, Any] = {"format": "zarr"}
    zmeta = os.path.join(path, ".zmetadata")
    zjson = os.path.join(path, "zarr.json")
    if os.path.isfile(zjson):
        root = _read_json(zjson)
        if not isinstance(root, dict):
            return None
        out["zarr_format"] = 3
        out["attrs"] = _small_attrs(root.get("attributes"))
        if root.get("node_type") == "array":
            variables[""] = _var_info(root, root.get("attributes") or {}, True)
        else:
            cons = root.get("consolidated_metadata")
            items = cons.get("metadata") if isinstance(cons, dict) else None
            if isinstance(items, dict):
                out["consolidated"] = True
                for name, meta in items.items():
                    if isinstance(meta, dict) and meta.get("node_type") == "array":
                        variables[name] = _var_info(meta, meta.get("attributes") or {}, True)
                    if len(variables) >= MAX_VARIABLES:
                        break
            else:
                for name in _subdirs(path):
                    meta = _read_json(os.path.join(path, name, "zarr.json"))
                    if isinstance(meta, dict) and meta.get("node_type") == "array":
                        variables[name] = _var_info(meta, meta.get("attributes") or {}, True)
    elif os.path.isfile(zmeta):
        cons = _read_json(zmeta)
        items = cons.get("metadata") if isinstance(cons, dict) else None
        if not isinstance(items, dict):
            return None
        out["zarr_format"] = 2
        out["consolidated"] = True
        out["attrs"] = _small_attrs(items.get(".zattrs"))
        for key, meta in items.items():
            if key.endswith("/.zarray") and isinstance(meta, dict):
                name = key[: -len("/.zarray")]
                attrs = items.get(name + "/.zattrs") or {}
                variables[name] = _var_info(meta, attrs if isinstance(attrs, dict) else {}, False)
            if len(variables) >= MAX_VARIABLES:
                break
    elif os.path.isfile(os.path.join(path, ".zarray")):
        meta = _read_json(os.path.join(path, ".zarray")) or {}
        attrs = _read_json(os.path.join(path, ".zattrs")) or {}
        out["zarr_format"] = 2
        variables[""] = _var_info(meta, attrs if isinstance(attrs, dict) else {}, False)
    elif os.path.isfile(os.path.join(path, ".zgroup")):
        out["zarr_format"] = 2
        out["consolidated"] = False
        out["attrs"] = _small_attrs(_read_json(os.path.join(path, ".zattrs")))
        for name in _subdirs(path):
            meta = _read_json(os.path.join(path, name, ".zarray"))
            if isinstance(meta, dict):
                attrs = _read_json(os.path.join(path, name, ".zattrs")) or {}
                variables[name] = _var_info(meta, attrs if isinstance(attrs, dict) else {}, False)
    else:
        return None
    out["variables"] = variables
    return out


def _subdirs(path: str) -> List[str]:
    names: List[str] = []
    try:
        with os.scandir(path) as it:
            for entry in it:
                if entry.is_dir(follow_symlinks=False) and not entry.name.startswith("."):
                    names.append(entry.name)
                if len(names) >= MAX_VARIABLES:
                    break
    except OSError:
        pass
    return sorted(names)


def parquet_meta(path: str) -> Optional[Dict[str, Any]]:
    """Parquet schema and row count (footer only). Needs pyarrow; None when not installed."""
    try:
        import pyarrow.parquet as pq  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001
        return None
    target = path
    files = 0
    if os.path.isdir(path):
        found = sorted(glob.glob(os.path.join(path, "*.parquet"))) or sorted(
            glob.glob(os.path.join(path, "*", "*.parquet"))
        )
        if not found:
            return {"format": "parquet", "files": 0}
        target, files = found[0], len(found)
    try:
        pf = pq.ParquetFile(target)
        schema = pf.schema_arrow
        out: Dict[str, Any] = {
            "format": "parquet",
            "columns": [
                {"name": f.name, "type": str(f.type)} for f in list(schema)[:MAX_VARIABLES]
            ],
            "num_rows": pf.metadata.num_rows,
        }
    except Exception as e:  # noqa: BLE001
        return {"format": "parquet", "error": str(e)[:200]}
    if files:
        out["files"] = files
        out["num_rows_first_file"] = out.pop("num_rows")
    return out


def netcdf_meta(path: str) -> Optional[Dict[str, Any]]:
    """netCDF header (variables, dims, units). Needs netCDF4; None when not installed."""
    try:
        import netCDF4  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001
        return None
    try:
        with netCDF4.Dataset(path, "r") as ds:
            variables = {}
            for name, var in list(ds.variables.items())[:MAX_VARIABLES]:
                info: Dict[str, Any] = {
                    "shape": list(var.shape),
                    "dtype": str(var.dtype),
                    "dims": list(var.dimensions),
                }
                units = getattr(var, "units", None)
                if isinstance(units, str):
                    info["units"] = units[:200]
                variables[name] = info
            attrs = {k: ds.getncattr(k) for k in ds.ncattrs()}
        return {"format": "netcdf", "variables": variables, "attrs": _small_attrs(attrs)}
    except Exception as e:  # noqa: BLE001
        return {"format": "netcdf", "error": str(e)[:200]}


def geotiff_meta(path: str) -> Optional[Dict[str, Any]]:
    """GeoTIFF header (size, bands, dtype, crs, bounds). Needs rasterio; None when not installed."""
    try:
        import rasterio  # type: ignore[import-not-found]
    except Exception:  # noqa: BLE001
        return None
    try:
        with rasterio.open(path) as src:
            return {
                "format": "geotiff",
                "width": src.width,
                "height": src.height,
                "bands": src.count,
                "dtype": str(src.dtypes[0]) if src.dtypes else "",
                "crs": str(src.crs) if src.crs else "",
                "bounds": list(src.bounds),
            }
    except Exception as e:  # noqa: BLE001
        return {"format": "geotiff", "error": str(e)[:200]}


def light_meta(target: str, kind: str, is_dir: bool) -> Optional[Dict[str, Any]]:
    lower = target.lower().rstrip("/")
    if is_dir:
        if (
            kind == "zarr"
            or lower.endswith(".zarr")
            or any(
                os.path.isfile(os.path.join(target, n))
                for n in (".zmetadata", "zarr.json", ".zgroup", ".zarray")
            )
        ):
            return zarr_meta(target)
        if kind == "parquet" or lower.endswith(".parquet"):
            return parquet_meta(target)
        return None
    if kind == "parquet" or lower.endswith(".parquet"):
        return parquet_meta(target)
    if kind == "netcdf" or lower.endswith((".nc", ".nc4", ".netcdf")):
        return netcdf_meta(target)
    if kind == "geotiff" or lower.endswith((".tif", ".tiff")):
        return geotiff_meta(target)
    return None


# --------------------------------------------------------------------------- checking


def _count_entries(path: str) -> int:
    n = 0
    with os.scandir(path) as it:
        for _ in it:
            n += 1
            if n >= MAX_DIR_ENTRIES:
                break
    return n


def _has_glob(path: str) -> bool:
    return any(c in path for c in "*?[")


def check_pointer(
    p: Dict[str, Any],
    env: Optional[Dict[str, str]] = None,
    roots: Optional[Dict[str, str]] = None,
    allow_absolute: bool = False,
    follow_symlinks: bool = False,
    host: str = "",
) -> Tuple[Optional[Dict[str, Any]], str]:
    """Check one pointer. Returns (result, "") or (None, reason it was skipped)."""
    env = dict(os.environ) if env is None else env
    raw_path = str(p.get("path") or "")
    kind = str(p.get("kind") or "file")
    if not raw_path:
        return None, "no path"
    if kind == "url" or "://" in raw_path:
        return None, "URL pointers are not checked"
    path, missing = expand_vars(raw_path, env)
    if path is None:
        return None, f"variable ${missing} is not set"
    root, how = resolve_root(p.get("location"), env, roots or {})
    if p.get("location") and root is None and not os.path.isabs(path):
        return None, how
    if root is not None and not os.path.isdir(root):
        # wrong machine or not mounted: do not mark everything as missing
        return None, f"the location root {root} is not on this machine ({how})"
    checked_at = now_iso()
    result: Dict[str, Any] = {"id": p.get("id"), "checked_at": checked_at}
    meta: Dict[str, Any] = {"checked_on": host} if host else {}

    if _has_glob(path):
        pattern, reason = safe_target(root, path, allow_absolute, True)
        if pattern is None:
            return None, reason
        matches: List[str] = []
        for m in glob.iglob(pattern):
            if root and not _inside(root, m) and not allow_absolute:
                continue
            matches.append(m)
            if len(matches) >= MAX_GLOB_MATCHES:
                break
        if not matches:
            result.update(status="missing", note="No files match the pattern")
            result["meta"] = meta
            return result, ""
        total = 0
        newest = 0.0
        for m in matches:
            try:
                st = os.stat(m)
            except OSError:
                continue
            if os.path.isfile(m):
                total += st.st_size
            newest = max(newest, st.st_mtime)
        meta.update(matches=len(matches), mtime=_iso(newest) if newest else None)
        result.update(status="ok", size_bytes=total, meta=meta, note="")
        return _compare(p, result), ""

    target, reason = safe_target(root, path, allow_absolute, follow_symlinks)
    if target is None:
        return None, reason
    try:
        st = os.stat(target)
    except FileNotFoundError:
        result.update(status="missing", note="Not found", meta=meta)
        return result, ""
    except NotADirectoryError:
        result.update(status="missing", note="Not found", meta=meta)
        return result, ""
    except PermissionError:
        result.update(status="no_access", note="No permission to see this path", meta=meta)
        return result, ""
    except OSError as e:
        result.update(status="no_access", note=f"Cannot read: {e.strerror}", meta=meta)
        return result, ""
    is_dir = os.path.isdir(target)
    if not os.access(target, os.R_OK | (os.X_OK if is_dir else 0)):
        result.update(status="no_access", note="No permission to read this path", meta=meta)
        return result, ""
    meta["mtime"] = _iso(st.st_mtime)
    if is_dir:
        try:
            meta["entries"] = _count_entries(target)
        except OSError:
            pass
    else:
        result["size_bytes"] = st.st_size
    extra = light_meta(target, kind, is_dir)
    if extra:
        meta.update(extra)
    result.update(status="ok", meta=meta, note="")
    return _compare(p, result), ""


def _compare(p: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
    """ok -> changed when size or mtime differ from the pointer list it was given.

    Offline, that list may be an old pointers.json. The server compares again with the values
    it stored when the report is applied (cairn.api.data._status_against_stored), so this is
    only a first guess for the report and the printed summary."""
    old_size = p.get("size_bytes")
    new_size = result.get("size_bytes")
    old_meta = p.get("meta") if isinstance(p.get("meta"), dict) else {}
    old_mtime = old_meta.get("mtime")
    new_mtime = result.get("meta", {}).get("mtime")
    notes = []
    if old_size is not None and new_size is not None and int(old_size) != int(new_size):
        notes.append(f"size was {old_size}, now {new_size}")
    if old_mtime and new_mtime and old_mtime != new_mtime:
        notes.append(f"modified {new_mtime} (was {old_mtime})")
    if notes:
        result["status"] = "changed"
        result["note"] = "; ".join(notes)
    return result


def check_all(
    pointers: Iterable[Dict[str, Any]],
    location: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    roots: Optional[Dict[str, str]] = None,
    allow_absolute: bool = False,
    follow_symlinks: bool = False,
    progress: Optional[Callable[[Dict[str, Any], Optional[Dict[str, Any]], str], None]] = None,
) -> Dict[str, Any]:
    """Check many pointers. Returns the report (format cairn-check-report)."""
    host = socket.gethostname().split(".")[0]
    results: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    for p in pointers:
        loc = p.get("location") or {}
        if location and loc.get("name") != location:
            continue
        try:
            res, reason = check_pointer(p, env, roots, allow_absolute, follow_symlinks, host)
        except Exception as e:  # noqa: BLE001  (one odd file must not stop the run)
            res, reason = None, f"checker error: {e}"
        if res is None:
            skipped.append({"id": p.get("id"), "path": p.get("path"), "reason": reason})
        else:
            results.append(res)
        if progress is not None:
            progress(p, res, reason)
    counts: Dict[str, int] = {s: 0 for s in STATUSES}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    counts["skipped"] = len(skipped)
    return {
        "format": REPORT_FORMAT,
        "version": 1,
        "checker": CHECKER_VERSION,
        "checked_at": now_iso(),
        "host": host,
        "location": location,
        "counts": counts,
        "results": results,
        "skipped": skipped,
    }


# --------------------------------------------------------------------------- files


def load_pointers(path: str) -> List[Dict[str, Any]]:
    """Read pointers.json (from `cairn pointers export`, or a plain list of pointers)."""
    data = _read_json(path)
    if data is None:
        raise CheckerError(f"Cannot read {path} as JSON")
    if isinstance(data, dict):
        if data.get("format") not in (None, POINTERS_FORMAT):
            raise CheckerError(f"{path} is not a pointers export")
        data = data.get("pointers")
    if not isinstance(data, list):
        raise CheckerError(f"{path} has no list of pointers")
    return [p for p in data if isinstance(p, dict) and p.get("id")]


def load_report(path: str) -> Dict[str, Any]:
    data = _read_json(path)
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise CheckerError(f"{path} is not a check report")
    return data


def post_results_payload(report: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Split a report into request bodies for POST /pointers/check."""
    keys = ("id", "status", "size_bytes", "checksum", "meta", "checked_at", "note")
    rows = [
        {k: r[k] for k in keys if k in r and r[k] is not None}
        for r in report.get("results", [])
        if isinstance(r, dict) and r.get("id") and r.get("status") in STATUSES
    ]
    return [{"results": rows[i : i + POST_CHUNK]} for i in range(0, len(rows), POST_CHUNK)]


# --------------------------------------------------------------------------- server (online)


def http_json(method: str, url: str, token: str, body: Any = None) -> Any:
    """One JSON request to the Cairn server. Tests replace this function."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", "cairn-checker/" + CHECKER_VERSION)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310  (http/https only)
            raw = resp.read()
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = json.loads(e.read().decode("utf-8")).get("detail", "")
        except Exception:  # noqa: BLE001
            pass
        raise CheckerError(f"Server answered {e.code}: {detail or e.reason}") from None
    except urllib.error.URLError as e:
        raise CheckerError(f"Cannot reach the server: {e.reason}") from None
    return json.loads(raw.decode("utf-8")) if raw else None


def _api(server: str, project: str, tail: str) -> str:
    parts = urllib.parse.urlsplit(server)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise CheckerError("--server must be an http(s) URL")
    slug = urllib.parse.quote(project, safe="")
    return server.rstrip("/") + "/api/projects/" + slug + tail


def fetch_pointers(
    server: str, token: str, project: str, location: Optional[str] = None
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    offset = 0
    while True:
        q = {"limit": "500", "offset": str(offset)}
        if location:
            q["location_id"] = location
        page = http_json(
            "GET", _api(server, project, "/pointers?" + urllib.parse.urlencode(q)), token
        )
        items = page.get("items", []) if isinstance(page, dict) else []
        out.extend(items)
        offset += len(items)
        if not items or offset >= int(page.get("total", 0)):
            return out


def post_report(server: str, token: str, project: str, report: Dict[str, Any]) -> Dict[str, int]:
    totals = {"updated": 0, "changed": 0, "unknown": 0, "stale": 0}
    for body in post_results_payload(report):
        res = http_json("POST", _api(server, project, "/pointers/check"), token, body) or {}
        totals["updated"] += int(res.get("updated", 0))
        totals["changed"] += int(res.get("changed", 0))
        totals["unknown"] += len(res.get("unknown_ids", []) or [])
        totals["stale"] += len(res.get("stale_ids", []) or [])
    return totals


# --------------------------------------------------------------------------- command line


def _print_line(p: Dict[str, Any], res: Optional[Dict[str, Any]], reason: str) -> None:
    path = str(p.get("path"))
    if res is None:
        print(f"  skip       {path}  ({reason})")
    else:
        note = (" ({})".format(res["note"])) if res.get("note") else ""
        print("  {:<10} {}{}".format(res["status"], path, note))


def summary_line(report: Dict[str, Any]) -> str:
    c = report.get("counts", {})
    return (
        f"Checked {len(report.get('results', []))} pointers: {c.get('ok', 0)} ok, "
        f"{c.get('changed', 0)} changed, {c.get('missing', 0)} missing, "
        f"{c.get('no_access', 0)} no access, {c.get('skipped', 0)} skipped."
    )


def _roots(values: List[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for v in values or []:
        name, sep, path = v.partition("=")
        if not sep or not name or not path:
            raise CheckerError(f"--root takes NAME=PATH, got {v!r}")
        out[name] = path
    return out


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="checker.py",
        description="Check Cairn data pointers on this machine (metadata only, no data upload).",
    )
    ap.add_argument("--server", help="Cairn server URL (online mode)")
    ap.add_argument("--token", help="API token (default: $CAIRN_TOKEN)")
    ap.add_argument("--project", help="project slug (online mode)")
    ap.add_argument("--pointers", help="pointers.json from `cairn pointers export` (offline)")
    ap.add_argument("--report", help="write the report to this JSON file")
    ap.add_argument("--location", help="only check pointers of this location (name)")
    ap.add_argument(
        "--root", action="append", default=[], metavar="NAME=PATH", help="local root of a location"
    )
    ap.add_argument("--allow-absolute", action="store_true", help="check absolute paths too")
    ap.add_argument(
        "--follow-symlinks", action="store_true", help="allow symlinks that leave the root"
    )
    ap.add_argument("--dry-run", action="store_true", help="online: do not send results")
    ap.add_argument("--quiet", "-q", action="store_true", help="print only the summary")
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        roots = _roots(args.root)
        token = args.token or os.environ.get("CAIRN_TOKEN", "")
        online = bool(args.server)
        if online:
            if not args.project or not token:
                raise CheckerError("Online mode needs --project and a token ($CAIRN_TOKEN)")
            pointers = fetch_pointers(args.server, token, args.project, args.location)
        elif args.pointers:
            pointers = load_pointers(args.pointers)
        else:
            raise CheckerError("Give --server URL --project SLUG, or --pointers pointers.json")
        progress = None if args.quiet else _print_line
        report = check_all(
            pointers,
            location=args.location,
            roots=roots,
            allow_absolute=args.allow_absolute,
            follow_symlinks=args.follow_symlinks,
            progress=progress,
        )
        report["project"] = args.project
        if args.report:
            with open(args.report, "w", encoding="utf-8") as fh:
                json.dump(report, fh, indent=2)
        print(summary_line(report))
        if online and not args.dry_run:
            totals = post_report(args.server, token, args.project, report)
            print(
                f"Sent to Cairn: {totals['updated']} updated, {totals['changed']} changed status."
            )
            if totals["stale"]:
                print(
                    f"Skipped {totals['stale']} results: Cairn already has a newer check for them."
                )
        elif args.report:
            print(f"Report written to {args.report}")
            if not online:
                print(f"Send it with: cairn check apply-report {args.report}")
    except CheckerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
