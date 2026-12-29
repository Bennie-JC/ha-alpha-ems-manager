"""Tests for the pure weekly ledger aggregator."""

from __future__ import annotations

import ast
import dataclasses
import random
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.insight import accounting, aggregate
from custom_components.alpha_ems_manager.ems.insight.ledger import (
    LedgerSample,
    WeekTotals,
    add_totals,
    aggregate_weeks,
    week_key,
)

INSIGHT_DIR = (
    Path(__file__).resolve().parents[3]
    / "custom_components"
    / "alpha_ems_manager"
    / "ems"
    / "insight"
)


def utc(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)


def sample(source="dp", ts=None, net=1.0, imp=2.0, exp=3.0, ch=4.0, dis=5.0):
    return LedgerSample(source, ts or utc(2025, 3, 3, 12), net, imp, exp, ch, dis)


@pytest.mark.parametrize(
    ("ts", "expected"),
    [
        (utc(2024, 12, 29), (2024, 52)),
        (utc(2024, 12, 30), (2025, 1)),
        (utc(2025, 1, 3), (2025, 1)),
        (utc(2026, 12, 31), (2026, 53)),
        (utc(2027, 1, 1), (2026, 53)),
    ],
)
def test_week_key_iso_boundaries(ts, expected):
    assert week_key(ts) == expected


def test_week_key_converts_to_utc_first():
    plus2 = timezone(timedelta(hours=2))
    minus2 = timezone(timedelta(hours=-2))
    assert week_key(datetime(2024, 12, 30, 0, 30, tzinfo=plus2)) == (2024, 52)
    assert week_key(datetime(2025, 1, 5, 23, 30, tzinfo=minus2)) == (2025, 2)
    instant = utc(2025, 1, 6, 1, 30)
    assert week_key(instant) == week_key(instant.astimezone(minus2))


def test_naive_raises():
    naive = datetime(2025, 1, 1)
    with pytest.raises(ValueError, match="aware"):
        week_key(naive)
    with pytest.raises(ValueError, match="aware"):
        aggregate_weeks([sample(ts=naive)])


def test_three_sources_are_independent():
    samples = [
        sample("dp", net=1.5, imp=1.0),
        sample("dp", utc(2025, 3, 4), net=0.5, imp=2.0),
        sample("lp", net=2.0),
        sample("baseline", net=-1.0),
    ]
    out = aggregate_weeks(samples)
    assert set(out) == {"dp", "lp", "baseline"}
    wk = (2025, 10)
    assert out["dp"][wk].net_eur == pytest.approx(2.0)
    assert out["dp"][wk].import_kwh == pytest.approx(3.0)
    assert out["dp"][wk].steps == 2
    assert out["lp"][wk] == WeekTotals(2.0, 2.0, 3.0, 4.0, 5.0, 1)
    assert out["baseline"][wk].net_eur == pytest.approx(-1.0)


def test_add_totals_matches_aggregate_and_is_pure():
    s1 = [sample(net=0.1), sample(net=0.2, ts=utc(2025, 3, 4))]
    s2 = [sample(net=0.3, ts=utc(2025, 3, 5))]
    a = aggregate_weeks(s1)["dp"][(2025, 10)]
    b = aggregate_weeks(s2)["dp"][(2025, 10)]
    a_before, b_before = replace(a), replace(b)
    merged = add_totals(a, b)
    assert a == a_before and b == b_before
    assert merged is not a and merged is not b
    assert merged.steps == 3
    assert merged == aggregate_weeks(s1 + s2)["dp"][(2025, 10)]


def test_retention():
    start = utc(2025, 1, 6, 12)
    samples = [sample(ts=start + timedelta(weeks=i)) for i in range(40)]
    weeks = aggregate_weeks(samples, keep_weeks=30)["dp"]
    assert len(weeks) == 30
    expected = sorted(week_key(s.slot_start) for s in samples)[-30:]
    assert sorted(weeks) == expected
    assert len(aggregate_weeks(samples)["dp"]) >= 26
    with pytest.raises(ValueError, match="at least"):
        aggregate_weeks(samples, keep_weeks=25)


def test_shuffled_input_gives_identical_result():
    rng = random.Random(7)
    samples = [
        sample(
            rng.choice(["dp", "lp", "baseline"]),
            utc(2025, 1, 1) + timedelta(minutes=15 * i),
            net=rng.random() * 1e3,
            imp=rng.random(),
            exp=rng.random(),
            ch=rng.random(),
            dis=rng.random(),
        )
        for i in range(2000)
    ]
    ref = aggregate_weeks(samples)
    for seed in range(5):
        shuffled = samples[:]
        random.Random(seed).shuffle(shuffled)
        assert aggregate_weeks(shuffled) == ref


_MEASURED = (
    "measured_import_kwh",
    "measured_export_kwh",
    "measured_charge_kwh",
    "measured_discharge_kwh",
    "measured_pv_kwh",
)


def test_ledger_sample_measured_default_none():
    s = sample()
    assert all(getattr(s, n) is None for n in _MEASURED)


def test_ledger_sample_measured_values_kept():
    s = replace(sample(), **{n: float(i) for i, n in enumerate(_MEASURED, 1)})
    assert [getattr(s, n) for n in _MEASURED] == [1.0, 2.0, 3.0, 4.0, 5.0]
    with pytest.raises(dataclasses.FrozenInstanceError):
        s.measured_pv_kwh = 9.0


def test_aggregate_ignores_measured_fields():
    plain = [sample(ts=utc(2025, 3, 3, 12 + i)) for i in range(4)]
    mixed = [
        replace(plain[0], measured_import_kwh=1.5, measured_pv_kwh=0.5),
        plain[1],
        replace(plain[2], **dict.fromkeys(_MEASURED, 7.0)),
        plain[3],
    ]
    assert aggregate_weeks(mixed) == aggregate_weeks(plain)


def test_order_ignores_measured_fields():
    ts = utc(2025, 3, 3, 12)
    a = replace(sample(ts=ts), measured_import_kwh=1.0)
    b = sample(ts=ts)
    c = replace(sample(ts=ts), measured_import_kwh=9.0, measured_pv_kwh=2.0)
    ref = aggregate_weeks([a, b, c])
    for order in ([c, b, a], [b, a, c], [b, c, a]):
        assert aggregate_weeks(order) == ref


def test_init_still_exports_accounting_aggregate():
    assert aggregate is accounting.aggregate


# Pure modules above the ems package that insight may import (no Home Assistant).
_PURE_PARENT_MODULES = {
    "data_provider.types",
    "data_provider.reasons",
    "option_provenance",
    "quarter",
    "shadow_value",
}


def _violations(root: Path) -> list[str]:
    found = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [("." * node.level) + (node.module or "")]
                if node.level and not node.module:
                    names += [("." * node.level) + a.name for a in node.names]
            else:
                continue
            for n in names:
                bare = n.lstrip(".")
                top = bare.split(".")[0]
                if (
                    top == "homeassistant"
                    or bare.startswith("custom_components")
                    or (n.startswith("..") and top in {"coordinator", "const"})
                    or (n.startswith("...") and bare not in _PURE_PARENT_MODULES)
                ):
                    found.append(f"{path.name}: {n}")
    return found


def test_insight_is_pure(tmp_path):
    assert _violations(INSIGHT_DIR) == []
    bad = tmp_path / "bad.py"
    bad.write_text("from homeassistant.core import HomeAssistant\n")
    assert _violations(tmp_path) == ["bad.py: homeassistant.core"]


def test_week_key_is_the_same_across_the_local_year_boundary():
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Europe/Amsterdam")
    before = datetime(2026, 12, 31, 23, 45, tzinfo=tz)
    after = datetime(2027, 1, 1, 0, 15, tzinfo=tz)
    assert week_key(before) == week_key(after) == (2026, 53)
