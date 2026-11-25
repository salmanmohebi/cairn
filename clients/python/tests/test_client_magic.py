"""The %%cairn_run cell magic in a real IPython shell, against a real Cairn server."""

from __future__ import annotations

import pytest

pytest.importorskip("IPython")

from IPython.core.interactiveshell import InteractiveShell

from cairn_client.magic import metrics_from_text


@pytest.fixture
def shell():
    sh = InteractiveShell.instance()
    sh.run_line_magic("load_ext", "cairn_client")
    yield sh
    sh.user_ns.pop("cairn_run", None)


def _runs(person, slug):
    items = person.get(f"/api/projects/{slug}/runs")["items"]
    return [person.get(f"/api/projects/{slug}/runs/{x['id']}") for x in items]


def test_cell_is_a_run_with_printed_metrics(logged_in, person, shell, capsys):
    slug = logged_in["project"]
    cell = (
        "%%cairn_run --group nb --config lr=0.1 --config model=unet --seed 2 --log-printed\n"
        "# Train the baseline\n"
        "print('starting')\n"
        "print('rmse=0.12')\n"
        "print('epoch=3 loss=0.41, acc: 0.9')\n"
        "cairn_run.log(extra=1)\n"
    )
    res = shell.run_cell(cell)
    assert res.success
    out = capsys.readouterr().out
    assert "rmse=0.12" in out  # the cell's output still shows
    (run,) = _runs(person, slug)
    assert run["name"] == "Train the baseline"
    assert run["status"] == "done" and run["group"] == "nb"
    assert run["config"] == {"lr": 0.1, "model": "unet"} and run["seed"] == 2
    assert run["metrics"] == {"rmse": 0.12, "epoch": 3, "loss": 0.41, "acc": 0.9, "extra": 1}
    assert "starting" in run["output_tail"]


def test_failing_cell_is_a_failed_run(logged_in, person, shell):
    slug = logged_in["project"]
    shell.run_cell("%%cairn_run --name crash --no-output\nprint('x')\n1/0\n")
    (run,) = _runs(person, slug)
    assert run["status"] == "failed"
    assert run["end_reason"].startswith("ZeroDivisionError")
    assert run["output_tail"] == ""
    assert run["steps"][0]["status"] == "failed"


def test_offline_cell(logged_in, person, shell):
    slug = logged_in["project"]
    shell.run_cell("%%cairn_run --name off --offline\nx = 1\n")
    assert _runs(person, slug) == []
    assert shell.user_ns["cairn_run"].offline


def test_bad_option_shows_usage(logged_in, shell, capsys):
    res = shell.run_cell("%%cairn_run --nope\nx = 1\n")
    assert not res.success
    assert "usage" in (capsys.readouterr().err + str(res.error_in_exec)).lower()


@pytest.mark.parametrize(
    "text, want",
    [
        ("rmse=0.12", {"rmse": 0.12}),
        ("epoch=3 loss=0.41", {"epoch": 3, "loss": 0.41}),
        ("val/rmse: 1e-3, acc=0.9", {"val/rmse": 0.001, "acc": 0.9}),
        ("loss=nan", {"loss": "nan"}),
        ("Epoch 3 done, loss=0.4", {}),  # other words: not a metrics line
        ("time: 12:30", {}),
        ("rmse=0.2\r rmse=0.1\n", {"rmse": 0.1}),
    ],
)
def test_metrics_from_text(text, want):
    assert metrics_from_text(text) == want
