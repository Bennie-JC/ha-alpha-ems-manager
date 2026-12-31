"""Option ``learning_skip_external`` (#5243): learners and model-error stats.

AC-1 off is byte-identical (shadow count only), AC-2 on skips tagged days,
AC-3 default off, AC-4 own EUR figure (tests/ems/insight/test_external_installation.py).
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_LEARNING_SKIP_EXTERNAL as OPT,
)
from custom_components.alpha_ems_manager.const import DEFAULT_LEARNING_SKIP_EXTERNAL
from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
    forecast_day_eligible,
)
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    EXTERNAL_INSTALLATION,
    is_external,
)
from custom_components.alpha_ems_manager.ems_runtime import learned as learned_mod
from tests.test_bias_evidence_flex import DAY, _regret
from tests.test_ems_load_alignment import _close, _prepared, _refresh, _teach_day


def _execution(n_external: int) -> dict:
    quarters = {f"q{i}": {"x": 1} for i in range(4)}
    for i in range(n_external):
        quarters[f"q{i}"][EXTERNAL_INSTALLATION] = True
    return {"quarters": quarters}


def _run(n_external, on):
    """Real standard-route close; returns (eligibility seen, coord)."""
    coord = _prepared(False)
    _refresh(coord)
    coord.evidence_store = SimpleNamespace(
        get_day=lambda day: {
            "regret": _regret(),
            "execution": _execution(n_external),
        }
    )
    coord.ems_store = SimpleNamespace(async_save=lambda state: None)
    coord._ems_issued_challenger = SimpleNamespace(get=lambda key: 0.3)
    coord.entry.options = {} if on is None else {OPT: on}
    seen = []
    with patch.object(
        learned_mod,
        "update_bias_correction",
        lambda c, d, eligible, q=(): seen.append(eligible),
    ):
        _teach_day(coord, DAY)
        _close(coord, DAY)
    return seen, coord


def _trend_days(coord):
    trend = learned_mod.error_trend(coord)
    return [
        d
        for q in ("load",)
        for f in trend._data.get(q, {})
        for d in trend._data[q][f]["days"]
    ]


def test_is_external_is_pure_and_strict():
    assert is_external({EXTERNAL_INSTALLATION: True}) is True
    for bad in (
        {},
        {EXTERNAL_INSTALLATION: 1},
        {EXTERNAL_INSTALLATION: None},
        None,
        "x",
    ):
        assert is_external(bad) is False


def test_default_is_off():
    assert DEFAULT_LEARNING_SKIP_EXTERNAL is False


def test_on_skips_tagged_day_in_learners_and_error_statistics():
    seen, coord = _run(2, True)
    assert seen == [False]
    assert _trend_days(coord) == []
    block = learned_mod.external_skip_block(coord)
    assert (block["enabled"], block["mode"]) == (True, "skipped")
    assert block["days"] >= 1
    assert block["quarters"] == 2 * block["days"]


def test_on_without_tagged_quarters_is_as_before():
    base_seen, base = _run(0, None)
    seen, coord = _run(0, True)
    assert seen == base_seen == [True]
    assert _trend_days(coord) == _trend_days(base) != []
    assert coord.ems_learned.load == base.ems_learned.load


@pytest.mark.parametrize("off", [None, False])
def test_off_is_identical_and_counts_what_would_be_skipped(off):
    base_seen, base = _run(0, None)
    seen, coord = _run(3, off)
    assert seen == base_seen == [True]
    assert _trend_days(coord) == _trend_days(base)
    assert coord.ems_learned.load == base.ems_learned.load
    block = learned_mod.external_skip_block(coord)
    assert (block["enabled"], block["mode"]) == (False, "shadow_would_skip")
    assert block["days"] >= 1
    assert block["quarters"] == 3 * block["days"]


def test_block_without_state_is_empty():
    block = learned_mod.external_skip_block(SimpleNamespace(entry=SimpleNamespace()))
    assert block["days"] == 0 and block["quarters"] == 0


def test_bias_evidence_block_carries_the_count():
    _, coord = _run(1, False)
    block = learned_mod.bias_evidence_block(coord, flex=False)
    assert block["external_quarters"]["quarters"] >= 1
    assert forecast_day_eligible(_regret())
