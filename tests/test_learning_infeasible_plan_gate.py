"""Option ``learning_skip_infeasible_plan_days`` (#5200): trace and gate.

Trace (AC-1): which stored day fields each learner entry point reads. The docs
table in ``docs/en|nl/learning-limits.md`` repeats ``TRACE``.
"""

from __future__ import annotations

import inspect
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS as OPT,
)
from custom_components.alpha_ems_manager.const import (
    DEFAULT_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS,
)
from custom_components.alpha_ems_manager.ems.forecast import (
    flex_shadow,
    load_promotion,
)
from custom_components.alpha_ems_manager.ems_runtime import learned as learned_mod
from tests.test_bias_evidence_flex import (
    DAY,
    _all_regret,
    _flex_coord,
    _regret,
    _run_days,
)
from tests.test_ems_load_alignment import _close, _prepared, _refresh, _teach_day

ROOT = Path(__file__).resolve().parents[1]

# entry point -> (day-record keys it reads, gated)
TRACE = {
    "_advance_bias": ("regret", True),
    "_collect_flex_evidence": ("regret", True),
    "flex_shadow.promotion_status": ("none", False),
    "load_promotion.promotion_status": ("none", False),
}


class _Rows:
    def __init__(self, rows: dict) -> None:
        self.rows = rows

    def get_row(self, day):
        row = self.rows.get(day)
        return None if row is None else dict(row)


def _row(flag, schema=7):
    return {"schema": schema, "planned_over_feasible": flag}


def _flagged(coord, days, flag, on, schema=7):
    coord.entry.options = {**coord.entry.options, OPT: on}
    coord.decision_day_store = _Rows(
        {(DAY + timedelta(days=i)).isoformat(): _row(flag, schema) for i in range(days)}
    )


def _eligible_days(coord):
    return [r["day"] for r in learned_mod.bias_evidence_days(coord)]


# --- AC-1: the trace ---------------------------------------------------------


def test_trace_names_the_day_record_keys_each_entry_point_reads():
    reads = {
        "_advance_bias": inspect.getsource(learned_mod._advance_bias),
        "_collect_flex_evidence": inspect.getsource(learned_mod._collect_flex_evidence),
        "flex_shadow.promotion_status": inspect.getsource(flex_shadow.promotion_status),
        "load_promotion.promotion_status": inspect.getsource(
            load_promotion.promotion_status
        ),
    }
    for name, (key, gated) in TRACE.items():
        src = reads[name]
        assert ('.get("regret")' in src or 'get("regret")' in src) == (key == "regret")
        assert "attribution" not in src
        assert ("plan_infeasible_day_skipped" in src) == gated


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_docs_table_matches_the_trace(lang):
    text = (ROOT / "docs" / lang / "learning-limits.md").read_text()
    assert OPT in text
    for name in TRACE:
        assert f"`{name}`" in text


# --- AC-2/3/4: the gate at the entry points ----------------------------------


def test_default_is_off():
    assert DEFAULT_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS is False


def _run(flag, on, schema=7, rows=True):
    coord = _flex_coord(_all_regret(8))
    if rows:
        _flagged(coord, 8, flag, on, schema)
    else:
        coord.entry.options = {**coord.entry.options, OPT: on}
    _run_days(coord, 4)
    return coord


def test_on_and_flag_true_adds_no_evidence_row():
    coord = _run(True, True)
    days = _eligible_days(coord)
    assert (DAY + timedelta(days=1)).isoformat() not in days
    assert DAY.isoformat() not in days


@pytest.mark.parametrize(
    ("flag", "schema", "rows"),
    [(False, 7, True), (None, 7, True), (True, 5, True), (True, 7, False)],
)
def test_on_but_not_flagged_is_used_as_before(flag, schema, rows):
    baseline = _run(None, False, rows=False)
    coord = _run(flag, True, schema, rows)
    assert learned_mod.bias_evidence_days(coord) == learned_mod.bias_evidence_days(
        baseline
    )
    assert len(_eligible_days(coord)) >= 3


@pytest.mark.parametrize("flag", [True, False, None])
def test_off_equals_no_flag_at_all(flag):
    baseline = _run(None, False, rows=False)
    coord = _run(flag, False)
    assert learned_mod.bias_evidence_days(coord) == learned_mod.bias_evidence_days(
        baseline
    )
    assert coord.ems_learned.load == baseline.ems_learned.load
    assert learned_mod.flex_shadow_days(coord) == learned_mod.flex_shadow_days(baseline)


def _advance_eligibility(flag, on, schema=7):
    """Real standard-route close: the eligibility ``_advance_bias`` hands on."""
    coord = _prepared(False)
    _refresh(coord)
    coord.evidence_store = SimpleNamespace(get_day=lambda day: {"regret": _regret()})
    coord.ems_store = SimpleNamespace(async_save=lambda state: None)
    # A challenger series for every quarter: the day accumulator then closes.
    coord._ems_issued_challenger = SimpleNamespace(get=lambda key: 0.3)
    coord.entry.options = {OPT: on}
    coord.decision_day_store = SimpleNamespace(get_row=lambda day: _row(flag, schema))
    seen = []
    with patch.object(
        learned_mod,
        "update_bias_correction",
        lambda c, d, eligible, q=(): seen.append(eligible),
    ):
        _teach_day(coord, DAY)
        _close(coord, DAY)
    return seen


def test_advance_bias_skips_a_flagged_day_only_with_the_option_on():
    assert _advance_eligibility(None, False) == [True]
    assert _advance_eligibility(True, False) == [True]
    assert _advance_eligibility(True, True) == [False]
    assert _advance_eligibility(False, True) == [True]
    assert _advance_eligibility(None, True) == [True]
    assert _advance_eligibility(True, True, schema=5) == [True]


def test_skipped_day_leaves_the_promotion_counters_alone():
    on = _run(True, True)
    off = _run(None, False, rows=False)
    key = "days_without_regret"
    assert (
        learned_mod.flex_shadow_block(on, flex=True)["promotion"][key]
        == learned_mod.flex_shadow_block(off, flex=True)["promotion"][key]
    )
