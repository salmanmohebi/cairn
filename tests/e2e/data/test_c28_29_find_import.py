"""Scenarios 28 and 29 (new).

28. find_runs (MCP) / `cairn runs --where` (CLI) / the web runs box / REST `GET /runs?where=`
    return identical rows for the same query; a bad query gives one clear error everywhere.
29. Runs CSV export -> edit -> `cairn import runs` -> no doubles; a spreadsheet of 50 past runs
    imports with a dry-run preview; a second import adds nothing.
"""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from urllib.parse import quote

import pytest

from conftest import P, Person, cli, page_for

QUERY = "lr<0.01 val_rmse<0.2"


def _seed_runs(owner: Person, slug: str) -> dict[str, str]:
    """12 runs: lr x val_rmse grid, two groups, one failed; distinct names, no seeds (no folding)."""
    ids = {}
    rows = [
        ("a1", "ga", 0.001, 0.15, "done"),
        ("a2", "ga", 0.001, 0.25, "done"),
        ("a3", "ga", 0.005, 0.19, "done"),
        ("a4", "ga", 0.01, 0.10, "done"),
        ("a5", "ga", 0.1, 0.12, "done"),
        ("a6", "ga", 0.003, 0.199, "failed"),
        ("b1", "gb", 0.0001, 0.05, "done"),
        ("b2", "gb", 0.02, 0.05, "done"),
        ("b3", "gb", 0.009, 0.2, "done"),
        ("b4", "gb", 0.002, 0.11, "done"),
        ("b5", "gb", 0.004, 0.3, "done"),
        ("b6", "gb", 0.006, 0.18, "done"),
    ]
    for name, group, lr, rmse, status in rows:
        r = owner.api.post(
            P(slug, "/runs"),
            json={
                "name": f"run {name}",
                "group": group,
                "status": status,
                "intent": "e2e query",
                "config": {"lr": lr, "layers": 2 if group == "ga" else 4, "opt": "adam"},
                "metrics": {"val_rmse": rmse, "loss": rmse * 2},
            },
        )
        assert r.status_code == 201, r.text
        ids[name] = r.json()["id"]
    return ids


def _expected(ids: dict[str, str]) -> set[str]:
    return {ids[n] for n in ("a1", "a3", "a6", "b1", "b4", "b6")}


def test_28_same_rows_everywhere(owner: Person, tmp_path: Path, home: Path, browser) -> None:
    slug = owner.project()
    ids = _seed_runs(owner, slug)
    want = _expected(ids)
    # REST
    rest = owner.api.get(P(slug, "/runs"), params={"where": QUERY, "limit": 100})
    assert rest.status_code == 200, rest.text
    rest_ids = {r["id"] for r in rest.json()["items"]}
    assert rest_ids == want, sorted(rest_ids ^ want)
    # MCP
    err, ans = owner.mcp().call("find_runs", project=slug, where=QUERY)
    assert not err, ans
    mcp_ids = {r["id"].split(":", 1)[-1] for r in ans["runs"]}
    assert mcp_ids == want, (sorted(mcp_ids ^ want), ans)
    assert ans["total"] == 6
    # CLI --json and table
    r = cli(["runs", "--where", QUERY, "--json"], owner.token, slug, tmp_path, home)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    cli_ids = {x["id"] for x in (data["items"] if isinstance(data, dict) else data)}
    assert cli_ids == want, sorted(cli_ids ^ want)
    t = cli(["runs", "--where", QUERY], owner.token, slug, tmp_path, home)
    assert t.returncode == 0, t.stderr
    for n in ("a1", "a3", "b1", "b4", "b6"):
        assert f"run {n}" in t.stdout, t.stdout
    assert "run a2" not in t.stdout and "run b5" not in t.stdout
    # web runs box
    page = page_for(browser, owner)
    page.goto(f"/p/{slug}/runs?q={quote(QUERY)}")
    page.get_by_text("run b6").first.wait_for()
    page.wait_for_timeout(800)
    hrefs = page.eval_on_selector_all(
        "main a[href*='/runs/']", "els => els.map(e => e.getAttribute('href'))"
    )
    web_ids = {h.rsplit("/", 1)[-1] for h in hrefs if re.search(r"/runs/[0-9A-Z]{20,}$", h)}
    assert web_ids == want, sorted(web_ids ^ want)
    # typing the query in the box gives the same
    page.goto(f"/p/{slug}/runs")
    page.get_by_text("run b5").first.wait_for()
    page.get_by_label("Search runs").fill(QUERY)
    page.wait_for_timeout(1500)
    hrefs = page.eval_on_selector_all(
        "main a[href*='/runs/']", "els => els.map(e => e.getAttribute('href'))"
    )
    typed = {h.rsplit("/", 1)[-1] for h in hrefs if re.search(r"/runs/[0-9A-Z]{20,}$", h)}
    assert typed == want, sorted(typed ^ want)


def test_28_more_query_forms(owner: Person) -> None:
    slug = owner.project()
    ids = _seed_runs(owner, slug)
    api = owner.api

    def q(where: str) -> set[str]:
        r = api.get(P(slug, "/runs"), params={"where": where, "limit": 100})
        assert r.status_code == 200, (where, r.text)
        return {x["id"] for x in r.json()["items"]}

    assert q("group=gb val_rmse<=0.11") == {ids["b1"], ids["b2"], ids["b4"]}
    assert q("status=failed") == {ids["a6"]}
    assert q("config.layers=4 lr>=0.009") == {ids["b2"], ids["b3"]}
    assert q("opt=adam and val_rmse>0.25") == {ids["b5"]}
    assert q("name~b") == {ids[k] for k in ids if k.startswith("b")}
    assert q("status!=done") == {ids["a6"]}
    assert len(q("since:7d")) == 12
    assert q("until:2000-01-01") == set()


@pytest.mark.parametrize("bad", ["lr<", "val_rmse<abc", "since:yesterdayish", "lr<<0.1"])
def test_28_bad_query_one_clear_error(owner: Person, tmp_path: Path, home: Path, bad: str) -> None:
    slug = owner.project()
    owner.api.post(P(slug, "/runs"), json={"name": "x", "intent": "y", "status": "done"})
    r = owner.api.get(P(slug, "/runs"), params={"where": bad})
    assert r.status_code == 400, (bad, r.status_code, r.text)
    detail = r.json()["detail"]
    assert (
        isinstance(detail, str)
        and len(detail) < 300
        and "example" in detail.lower()
        or "e.g." in detail.lower()
    ), detail
    err, ans = owner.mcp().call("find_runs", project=slug, where=bad)
    assert err, ans
    c = cli(["runs", "--where", bad], owner.token, slug, tmp_path, home)
    assert c.returncode != 0
    lines = [l for l in c.stderr.strip().splitlines() if l.strip()]
    assert len(lines) <= 2 and "Traceback" not in c.stderr, c.stderr


def test_28_bad_query_web_line(owner: Person, browser) -> None:
    slug = owner.project()
    owner.api.post(P(slug, "/runs"), json={"name": "x", "intent": "y", "status": "done"})
    page = page_for(browser, owner)
    page.goto(f"/p/{slug}/runs?q={quote('lr<')}")
    note = page.get_by_role("note")
    note.first.wait_for()
    assert "lr" in note.first.inner_text() or "example" in note.first.inner_text().lower()


def test_28_download_csv_from_web(owner: Person, browser) -> None:
    slug = owner.project()
    ids = _seed_runs(owner, slug)
    page = page_for(browser, owner)
    page.goto(f"/p/{slug}/runs?group=gb")
    page.get_by_text("run b6").first.wait_for()
    seen: list[str] = []
    page.context.on(
        "request", lambda req: seen.append(req.url) if "format=csv" in req.url else None
    )
    page.get_by_role("button", name="More actions").click()
    page.get_by_role("menuitem", name=re.compile("Download CSV")).click()
    page.wait_for_timeout(2000)
    assert seen, "Download CSV made no CSV request"
    url = seen[0]
    assert "group=gb" in url, url
    text = page.request.get(url).text()
    rows = list(csv.DictReader(io.StringIO(text)))
    assert len(rows) == 6, text
    assert {r["id"] for r in rows} == {ids[k] for k in ids if k.startswith("b")}
    assert "config.lr" in rows[0] and "metric.val_rmse" in rows[0], list(rows[0])
    try:
        import pandas as pd
    except ImportError:
        return
    df = pd.read_csv(io.StringIO(text))
    assert len(df) == 6 and df["metric.val_rmse"].dtype.kind == "f", df.dtypes


# --------------------------------------------------------------------------- 29


def test_29_export_edit_import_no_doubles(owner: Person, tmp_path: Path, home: Path) -> None:
    slug = owner.project()
    ids = _seed_runs(owner, slug)
    out = tmp_path / "runs.csv"
    r = cli(["runs", "export", "-o", str(out), "--group", "ga"], owner.token, slug, tmp_path, home)
    assert r.returncode == 0, r.stderr
    rows = list(csv.DictReader(out.open()))
    assert len(rows) == 6, rows
    # edit: fix one metric, add one new run
    for row in rows:
        if row["name"] == "run a2":
            row["metric.val_rmse"] = "0.24"
    new = dict(rows[0])
    new.update(
        {"id": "", "name": "run a7 from sheet", "metric.val_rmse": "0.33", "config.lr": "0.5"}
    )
    rows.append(new)
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    dry = cli(["import", "runs", str(out), "--dry-run"], owner.token, slug, tmp_path, home)
    assert dry.returncode == 0, dry.stdout + dry.stderr
    assert "Dry run" in dry.stdout, dry.stdout
    assert owner.api.get(P(slug, "/runs")).json()["total"] == 12
    imp = cli(["import", "runs", str(out)], owner.token, slug, tmp_path, home)
    assert imp.returncode == 0, imp.stdout + imp.stderr
    m = re.search(r"(\d+) new, (\d+) updated, (\d+) unchanged", imp.stdout)
    assert m and (int(m.group(1)), int(m.group(2))) == (1, 1), imp.stdout
    runs = owner.api.get(P(slug, "/runs"), params={"limit": 100}).json()
    assert runs["total"] == 13, [x["name"] for x in runs["items"]]
    a2 = owner.api.get(P(slug, f"/runs/{ids['a2']}")).json()
    assert a2["metrics"]["val_rmse"] == 0.24, a2["metrics"]
    assert a2["config"]["lr"] == 0.001 and a2["config"]["opt"] == "adam", a2["config"]
    # again: nothing new
    imp2 = cli(["import", "runs", str(out)], owner.token, slug, tmp_path, home)
    m = re.search(r"(\d+) new, (\d+) updated, (\d+) unchanged", imp2.stdout)
    assert m and (int(m.group(1)), int(m.group(2))) == (0, 0), imp2.stdout
    assert owner.api.get(P(slug, "/runs")).json()["total"] == 13


def _sheet(path: Path, n: int = 50, sep: str = ",", link_col: str = "wandb") -> None:
    with path.open("w", newline="") as f:
        w = csv.writer(f, delimiter=sep)
        w.writerow(
            [
                "Run",
                "Sweep",
                "Date",
                "Seed",
                "param_lr",
                "batch_size",
                "optimizer",
                "metric.val_rmse",
                "gpu_hours",
                link_col,
                "Notes",
            ]
        )
        for i in range(n):
            w.writerow(
                [
                    f"old-{i:02d}",
                    f"sweep-{i // 10}",
                    f"2025-0{1 + i % 9}-1{i % 10}",
                    i % 3,
                    [0.1, 0.01, 0.001][i % 3],
                    32,
                    "adam" if i % 2 else "sgd",
                    round(0.3 - i / 1000, 4),
                    1.5,
                    f"https://wandb.ai/team/snow/runs/r{i:03d}",
                    f"from the sheet {i}",
                ]
            )


def test_29_spreadsheet_of_50_with_dry_run(owner: Person, tmp_path: Path, home: Path) -> None:
    slug = owner.project()
    sheet = tmp_path / "past-runs.csv"
    _sheet(sheet)
    dry = cli(["import", "runs", str(sheet), "--dry-run"], owner.token, slug, tmp_path, home)
    assert dry.returncode == 0, dry.stdout + dry.stderr
    text = dry.stdout
    assert "Dry run" in text, text
    # the mapping is shown
    for col in ("param_lr", "metric.val_rmse", "optimizer", "wandb"):
        assert col in text, (col, text)
    assert "old-00" in text and "old-04" in text, text  # first 5 rows
    assert owner.api.get(P(slug, "/runs")).json()["total"] == 0
    imp = cli(["import", "runs", str(sheet)], owner.token, slug, tmp_path, home)
    assert imp.returncode == 0, imp.stdout + imp.stderr
    m = re.search(r"(\d+) new, (\d+) updated, (\d+) unchanged", imp.stdout)
    assert m and int(m.group(1)) == 50, imp.stdout
    runs = owner.api.get(P(slug, "/runs"), params={"limit": 100}).json()
    assert runs["total"] == 50
    one = next(r for r in runs["items"] if r["name"] == "old-07")
    one = owner.api.get(P(slug, f"/runs/{one['id']}")).json()
    assert one["group"] == "sweep-0" and one["seed"] == 1, (one["group"], one["seed"])
    assert one["config"].get("lr") == 0.01, one["config"]
    assert one["config"].get("batch_size") == 32, one["config"]
    assert one["config"].get("optimizer") == "adam", one["config"]
    assert one["metrics"].get("val_rmse") == 0.293 and one["metrics"].get("gpu_hours") == 1.5, one[
        "metrics"
    ]
    assert one["tracker_url"] == "https://wandb.ai/team/snow/runs/r007"
    assert one["status"] == "done" and one["source"] == "import"
    assert one["started_at"].startswith("2025-08-17"), one["started_at"]
    assert "from the sheet 7" in json.dumps(one)
    # the same file again (and as TSV under another name): no doubles
    imp2 = cli(["import", "runs", str(sheet)], owner.token, slug, tmp_path, home)
    m = re.search(r"(\d+) new, (\d+) updated", imp2.stdout)
    assert m and (int(m.group(1)), int(m.group(2))) == (0, 0), imp2.stdout
    tsv = tmp_path / "past-runs-copy.tsv"
    _sheet(tsv, sep="\t")
    imp3 = cli(["import", "runs", str(tsv)], owner.token, slug, tmp_path, home)
    assert imp3.returncode == 0, imp3.stdout + imp3.stderr
    m = re.search(r"(\d+) new, (\d+) updated", imp3.stdout)
    assert m and int(m.group(1)) == 0, imp3.stdout
    assert owner.api.get(P(slug, "/runs")).json()["total"] == 50
    # compare works on imported runs (folding by seed inside a sweep)
    err, ans = owner.mcp().call("find_runs", project=slug, where="group=sweep-0 val_rmse<0.296")
    assert not err and ans["total"] == 5, ans


def test_29_w_and_b_header_is_the_tracker_link(owner: Person, tmp_path: Path, home: Path) -> None:
    """A sheet column named "W&B" (how people write it) that holds W&B run URLs."""
    slug = owner.project()
    sheet = tmp_path / "wb.csv"
    _sheet(sheet, n=3, link_col="W&B")
    imp = cli(["import", "runs", str(sheet)], owner.token, slug, tmp_path, home)
    assert imp.returncode == 0, imp.stdout + imp.stderr
    run = owner.api.get(P(slug, "/runs")).json()["items"][0]
    run = owner.api.get(P(slug, f"/runs/{run['id']}")).json()
    assert run["tracker_url"].startswith("https://wandb.ai/"), (
        f"tracker_url={run['tracker_url']!r}, config={run['config']}; dry run said: "
        + next((l for l in imp.stdout.splitlines() if "W&B" in l), "")
    )


def test_28_runs_wait_exit_codes(owner: Person, tmp_path: Path, home: Path) -> None:
    """`cairn runs --group G --wait`: 2 on timeout, 0 when all done, 1 when one failed."""
    import threading
    import time

    slug = owner.project()
    a = owner.api.post(
        P(slug, "/runs"), json={"name": "w1", "group": "sw", "intent": "x", "status": "running"}
    ).json()
    b = owner.api.post(
        P(slug, "/runs"), json={"name": "w2", "group": "sw", "intent": "x", "status": "done"}
    ).json()
    t = cli(
        ["runs", "--group", "sw", "--wait", "--every", "1", "--timeout", "3s"],
        owner.token,
        slug,
        tmp_path,
        home,
        timeout=60,
    )
    assert t.returncode == 2, (t.returncode, t.stdout, t.stderr)

    def finish():
        time.sleep(2.5)
        owner.api.patch(P(slug, f"/runs/{a['id']}"), json={"status": "done"})

    th = threading.Thread(target=finish)
    th.start()
    t0 = time.time()
    ok = cli(
        ["runs", "--group", "sw", "--wait", "--every", "1", "--timeout", "60s"],
        owner.token,
        slug,
        tmp_path,
        home,
        timeout=90,
    )
    th.join()
    assert ok.returncode == 0 and time.time() - t0 < 30, (ok.returncode, ok.stdout, ok.stderr)
    assert "w1" in ok.stdout and "w2" in ok.stdout, ok.stdout
    owner.api.patch(P(slug, f"/runs/{b['id']}"), json={"status": "failed"})
    bad = cli(
        ["runs", "--group", "sw", "--wait", "--every", "1", "--timeout", "10s"],
        owner.token,
        slug,
        tmp_path,
        home,
        timeout=60,
    )
    assert bad.returncode == 1, (bad.returncode, bad.stdout, bad.stderr)


def test_28_web_varying_config_columns(owner: Person, browser) -> None:
    slug = owner.project()
    ids = _seed_runs(owner, slug)
    page = page_for(browser, owner)
    page.goto(f"/p/{slug}/runs?group=gb")
    page.get_by_text("run b6").first.wait_for()
    headers = [h.strip() for h in page.locator("main table th").all_inner_texts()]
    assert any(h.startswith("lr") for h in headers), headers
    assert not any(h.startswith("layers") or h.startswith("opt") for h in headers), (
        headers
    )  # same in gb
