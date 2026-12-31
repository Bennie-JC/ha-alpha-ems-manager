"""Base-load-basis bias next to the including-flexible forecast-history bias."""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
    BASE_BASIS_TEXT,
    INCLUDING_FLEXIBLE_TEXT,
    base_basis_bias,
)

N = 4
BASE = 1.0
FIRST = date(2026, 3, 1)


def _record(day: date, airco: list[float | None] | None):
    return SimpleNamespace(day=day, role_kwh={} if airco is None else {"airco": airco})


def _scored(day: date, predicted: float, actual: float):
    return SimpleNamespace(
        target_day=day,
        scored=tuple((i, predicted, actual, False) for i in range(N)),
    )


def _series(level: float) -> list[float | None]:
    return [level] * N


def _week(levels: list[float | None]):
    """Fixed base load plus a varying airco; forecast = base + mean prior airco."""
    records, scored, prior = {}, [], []
    for offset, level in enumerate(levels):
        day = FIRST + timedelta(days=offset)
        records[day] = _record(day, None if level is None else _series(level))
        known = [x for x in prior if x is not None]
        expected = sum(known) / len(known) if known else 0.0
        scored.append(_scored(day, BASE + expected, BASE + (level or 0.0)))
        prior.append(level)
    return records, scored


def _including(scored) -> float:
    pred = sum(sum(q[1] for q in d.scored) for d in scored)
    act = sum(sum(q[2] for q in d.scored) for d in scored)
    return 100 * (pred - act) / act


def test_base_basis_stays_near_zero_while_the_existing_bias_follows_airco():
    records, scored = _week([0.1, 0.1, 0.1, 0.9, 0.9, 0.9, 0.9])
    block = base_basis_bias(scored[1:], records)
    assert block["days_used"] == 6
    assert block["days_excluded_no_role_samples"] == 0
    assert abs(block["bias_pct"]) < 1e-6
    assert abs(_including(scored[1:])) > 5


def test_days_without_role_samples_are_excluded_and_counted_not_zero():
    records, scored = _week([0.1, 0.2, None, 0.3, 0.2])
    block = base_basis_bias(scored[1:], records)
    assert block["days_excluded_no_role_samples"] == 1
    assert block["days_used"] == 3
    assert abs(block["bias_pct"]) < 1e-6


def test_a_missing_role_sample_leaves_a_day_out_instead_of_zero_filling():
    records, scored = _week([0.2, 0.2, 0.2])
    records[FIRST + timedelta(days=2)].role_kwh["airco"] = [None] * N
    block = base_basis_bias(scored[1:], records)
    assert block["days_used"] == 1
    assert block["days_excluded_no_role_samples"] == 1


def test_no_role_history_reports_no_figure():
    records, scored = _week([None, None, None])
    block = base_basis_bias(scored, records)
    assert block["bias_pct"] is None
    assert block["days_used"] == 0
    assert block["days_excluded_no_role_samples"] == 3


def test_a_role_the_baseline_already_subtracts_is_not_removed_twice():
    records, scored = _week([0.2, 0.2, 0.2])
    block = base_basis_bias(scored, records, already_subtracted=("airco",))
    assert block["days_used"] == 0


def test_inputs_are_not_mutated():
    records, scored = _week([0.1, 0.5, 0.2])
    before = {d: dict(r.role_kwh) for d, r in records.items()}
    base_basis_bias(scored, records)
    assert {d: r.role_kwh for d, r in records.items()} == before


_BAD = re.compile(
    r"(ignor\w*|no|geen)\W+(\w+\W+){0,3}(holiday|feestdag\w*)|"
    r"(holiday|feestdag\w*)\W+(\w+\W+){0,3}(ignored|not (known|typed))",
    re.IGNORECASE,
)


def _doc_section(path: str) -> str:
    text = Path(path).read_text()
    start = text.index("base_basis")
    return text[max(0, start - 1500) : start + 2500]


def test_texts_and_docs_make_no_claim_that_holidays_are_ignored():
    texts = [*BASE_BASIS_TEXT.values(), *INCLUDING_FLEXIBLE_TEXT.values()]
    texts += [_doc_section("docs/en/diagnostics.md")]
    texts += [_doc_section("docs/nl/diagnostics.md")]
    for text in texts:
        assert not _BAD.search(text), text
    assert set(BASE_BASIS_TEXT) == {"en", "nl"}
