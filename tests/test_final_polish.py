"""Final round polish: wrapped text on slides and status lines, signed metrics, group tables,
dataset coverage strings and rebuttal labels."""

from __future__ import annotations

from types import SimpleNamespace

from cairn.presentations import join_wrapped, signed_metric
from cairn.status import dataset_parts, lead_text, metric_rows


def test_lead_text_joins_wrapped_lines() -> None:
    body = (
        "**Grid skill against bilinear ERA5** on the grid,\nsouth, test period 2015-2020.\n\nMore."
    )
    assert lead_text(body, 300) == (
        "**Grid skill against bilinear ERA5** on the grid, south, test period 2015-2020."
    )
    assert lead_text("# Only a heading") == "Only a heading"
    assert lead_text(None) == ""


def test_join_wrapped_keeps_lists_and_tables() -> None:
    text = "We downscale ERA5\nto 1 km over the Alps.\n\n- one\n- two\n\n| a | b |\n|---|---|"
    out = join_wrapped(text)
    assert out.startswith("We downscale ERA5 to 1 km over the Alps.\n\n- one\n- two\n")
    assert "| a | b |\n|---|---|" in out


def test_signed_metrics_use_a_difference() -> None:
    assert signed_metric("tas/bias", 0.02, 0.04)
    assert signed_metric("val/score", -0.1, 0.3)
    assert not signed_metric("tas/rmse", 0.5, 0.7)


def test_group_table_rows_prefer_the_same_variable() -> None:
    m = {
        "hurs/bias": 1,
        "ps/rmse_baseline": 2,
        "ps/skill": 3,
        "tas/bias": 4,
        "tas/rmse": 5,
        "tas/skill": 6,
    }
    rows = metric_rows(m, "tas/skill")
    assert rows[:3] == ["tas/skill", "tas/bias", "tas/rmse"]
    assert "ps/rmse_baseline" not in rows


def test_dataset_coverage_from_an_iso_interval() -> None:
    d = SimpleNamespace(
        card={"temporal_coverage": "1941-01-01/1978-12-31", "spatial_coverage": "Europe"},
        description="Old stations",
    )
    parts = dataset_parts(d)  # type: ignore[arg-type]
    assert parts["coverage"] == "1941-01-01 to 1978-12-31"
    assert parts["where"] == "Europe"


def test_duplicate_keys_are_refused_with_lines() -> None:
    import pytest

    from cairn.vault.fmt import VaultParseError, parse_file

    with pytest.raises(VaultParseError) as e:
        parse_file("---\ntitle: a\nrelated:\n  - x\nrelated: [y]\n---\nbody\n")
    assert "related appears twice (lines 3 and 5)" in e.value.message
    with pytest.raises(VaultParseError) as e:
        parse_file("---\ntitle: Hand idea: use snow\n---\n")
    assert "needs quotes" in e.value.message and e.value.line == 2


def test_minutes_title_and_date_from_the_first_line() -> None:
    from cairn.api.meetings import parse_minutes

    p = parse_minutes("Friday sync 2026-11-20\nAttendees: Omar, Lena\n")
    assert p.title == "Friday sync" and str(p.date) == "2026-11-20"
    p = parse_minutes("We talked about the loss.\nAttendees: Omar\n")
    assert p.title == "" and "We talked about the loss." in p.notes
