"""Passive bias-evidence collector for the flex route (#3659, synthetic values)."""

from __future__ import annotations

import inspect
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager.ems.forecast import error_trend
from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
    BIAS_EVIDENCE_RETENTION,
    BIAS_MAX_DEVIATION,
    BIAS_MAX_STEP,
    BIAS_MIN_EVIDENCE_DAYS,
    BiasCorrectionState,
    collect_flex_evidence,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems_runner import _bias_scaled
from custom_components.alpha_ems_manager.ems_runtime import learned as learned_mod
from tests.test_ems_load_alignment import (
    DAY,
    _close,
    _prepared,
    _refresh,
    _teach_day,
)


def _regret(execution=0.1, forecast=1.0, model=0.1, split="computed"):
    return {
        "split": split,
        "components": {
            "execution": {"value": execution},
            "forecast": {"value": forecast},
            "model_threshold": {"value": model},
        },
    }


class _Store:
    def __init__(self) -> None:
        self.sections: dict = {}

    def get(self, key):
        return self.sections.get(key)

    def set_section(self, key, value) -> bool:
        self.sections[key] = value
        return True


class _Evidence:
    def __init__(self, by_day: dict) -> None:
        self.by_day = by_day

    def get_day(self, day):
        rec = self.by_day.get(day)
        return None if rec is None else {"regret": rec}


def _flex_coord(regret_by_day: dict):
    coord = _prepared(True)
    coord.runtime_store = _Store()
    coord.evidence_store = _Evidence(regret_by_day)
    coord.ems_store = SimpleNamespace(async_save=lambda state: None)
    _refresh(coord)
    return coord


def _run_days(coord, n):
    for i in range(n):
        _teach_day(coord, DAY + timedelta(days=i))
    _close(coord, DAY + timedelta(days=n - 1))


def _all_regret(n, **kw):
    return {(DAY + timedelta(days=i)).isoformat(): _regret(**kw) for i in range(n)}


def _lp_series(coord):
    start = datetime(2027, 2, 1, tzinfo=UTC)
    series = ForecastSeries(start, start, 15, (1.0,), (2.0,), (3.0,))
    return _bias_scaled(
        coord, "load", (series, "learned"), "learned", SimpleNamespace(today=DAY)
    )


# --- pure helper -----------------------------------------------------------


def test_collect_eligible_day_has_share_and_bias():
    row = collect_flex_evidence(_regret(), 4.0)
    assert row["eligible"] is True
    assert row["bias_pct"] == 4.0
    assert row["forecast_share"] == pytest.approx(1.0 / 1.2, abs=1e-4)
    assert "reason" not in row


def test_collect_tie_is_not_eligible():
    row = collect_flex_evidence(_regret(execution=1.0, forecast=1.0), 4.0)
    assert row["eligible"] is False
    assert row["reason"] == "forecast_not_dominant"


def test_collect_missing_record_is_not_eligible():
    row = collect_flex_evidence(None, 4.0)
    assert (row["eligible"], row["reason"]) == (False, "no_regret_record")
    assert row["forecast_share"] is None


def test_collect_unavailable_split_has_its_own_reason():
    row = collect_flex_evidence(_regret(split="unavailable"), 4.0)
    assert (row["eligible"], row["reason"]) == (False, "regret_unavailable")


def test_collect_other_bad_split_is_not_eligible():
    row = collect_flex_evidence(_regret(split="weird"), 4.0)
    assert (row["eligible"], row["reason"]) == (False, "split_not_computed")


def test_eligibility_gate_and_thresholds_are_pinned():
    # The live gate is out of scope: constants and the dominance rule stay put,
    # and an unavailable split is never eligible there either.
    assert error_trend.BIAS_MIN_FORECAST_SHARE == 0.4
    assert BIAS_MIN_EVIDENCE_DAYS == 5
    assert error_trend.forecast_day_eligible(_regret()) is True
    assert error_trend.forecast_day_eligible(_regret(split="unavailable")) is False
    # share 0.4 exactly is eligible, just below is not
    assert error_trend.forecast_day_eligible(_regret(0.3, 0.4, 0.3)) is True
    assert error_trend.forecast_day_eligible(_regret(0.31, 0.38, 0.31)) is False


def test_collect_without_bias_figure_is_not_eligible():
    row = collect_flex_evidence(_regret(), None)
    assert (row["eligible"], row["reason"]) == (False, "no_bias_figure")


# --- runner path -----------------------------------------------------------


def test_eligible_days_raise_evidence_days_toward_required():
    coord = _flex_coord(_all_regret(8))
    before = _lp_series(coord)
    _run_days(coord, 4)
    block = learned_mod.bias_evidence_block(coord, flex=True)
    assert block["route"] == "flex"
    assert block["required_days"] is None
    assert block["status"] == "not_applied_by_design"
    assert block["route_note"] == "not applied by design (flex route)"
    assert block["applied"] is False
    assert block["evidence_days"] == 3
    # Closing day N reads day N-1 (its regret is written after N closes), so the
    # first row is the day before the first taught day (no record, no trend).
    assert [r["day"] for r in block["days"]][1:3] == [
        DAY.isoformat(),
        (DAY + timedelta(days=1)).isoformat(),
    ]
    assert block["days"][0]["eligible"] is False
    assert all(r["eligible"] and r["bias_pct"] is not None for r in block["days"][1:])
    assert block["applied"] is False
    assert coord.runtime_store.sections["bias_evidence"]["days"] == block["days"]
    assert _lp_series(coord) == before


def test_correction_and_lp_series_stay_untouched():
    coord = _flex_coord(_all_regret(10))
    before = _lp_series(coord)
    _run_days(coord, 8)
    block = learned_mod.bias_evidence_block(coord, flex=True)
    assert block["evidence_days"] >= BIAS_MIN_EVIDENCE_DAYS
    assert block["applied"] is False
    state = getattr(coord, "bias_correction", None) or BiasCorrectionState()
    assert state.diagnostics(DAY, flex_load=True)["load"]["applied_factor"] == 1.0
    assert _lp_series(coord) == before
    assert _lp_series(coord)[0].p50 == (2.0,)


def test_missing_record_and_bad_split_do_not_count():
    regret = {
        DAY.isoformat(): _regret(split="unavailable"),
        (DAY + timedelta(days=2)).isoformat(): _regret(),
    }  # day 1 has no record at all
    coord = _flex_coord(regret)
    _run_days(coord, 4)
    block = learned_mod.bias_evidence_block(coord, flex=True)
    by_day = {r["day"]: r for r in block["days"]}
    assert by_day[DAY.isoformat()]["reason"] == "regret_unavailable"
    assert by_day[(DAY + timedelta(days=1)).isoformat()]["reason"] == (
        "no_regret_record"
    )
    assert by_day[(DAY + timedelta(days=2)).isoformat()]["eligible"] is True
    assert block["evidence_days"] == 1


def test_flex_route_never_calls_update_bias_correction():
    coord = _flex_coord(_all_regret(4))
    with (
        patch.object(learned_mod, "update_bias_correction") as update,
        patch.object(learned_mod, "_advance_bias") as advance,
    ):
        _run_days(coord, 4)
    update.assert_not_called()
    advance.assert_not_called()
    assert learned_mod.bias_evidence_block(coord, flex=True)["evidence_days"] == 3


def test_regret_written_after_the_day_closes_still_counts():
    """The regret split of day N arrives after N closed (async day close)."""
    coord = _flex_coord({})
    for i in range(5):
        day = DAY + timedelta(days=i)
        _teach_day(coord, day)
        # Day i-1 closed on the first quarter of day i; its regret lands now.
        coord.evidence_store.by_day[(day - timedelta(days=1)).isoformat()] = _regret()
    _close(coord, DAY + timedelta(days=4))
    block = learned_mod.bias_evidence_block(coord, flex=True)
    by_day = {r["day"]: r for r in block["days"]}
    for i in range(4):
        assert by_day[(DAY + timedelta(days=i)).isoformat()]["eligible"] is True
    assert block["evidence_days"] == 4


def test_collector_is_wired_in_the_flex_branch():
    src = inspect.getsource(learned_mod.teach_load)
    assert "_collect_flex_evidence" in src
    assert "update_bias_correction" not in src
    assert "_advance_bias" not in src.split("if flex:")[1].split("return")[0]


def test_non_flex_route_collects_nothing():
    coord = _prepared(False)
    coord.runtime_store = _Store()
    coord.evidence_store = _Evidence(_all_regret(4))
    coord.ems_store = SimpleNamespace(async_save=lambda state: None)
    _refresh(coord)
    _run_days(coord, 3)
    block = learned_mod.bias_evidence_block(coord, flex=False)
    assert block["route"] == "standard"
    assert block["days"] == []
    assert "bias_evidence" not in coord.runtime_store.sections


def test_rows_are_bounded_idempotent_and_restored():
    coord = SimpleNamespace(
        runtime_store=_Store(),
        evidence_store=_Evidence({}),
        forecast_error_trend=error_trend.ErrorTrend(),
    )
    start = date(2027, 1, 1)
    for i in range(BIAS_EVIDENCE_RETENTION + 5):
        learned_mod._collect_flex_evidence(coord, start + timedelta(days=i))
    learned_mod._collect_flex_evidence(coord, start + timedelta(days=34))  # again
    rows = coord.bias_evidence_rows
    assert len(rows) == BIAS_EVIDENCE_RETENTION
    assert rows[0]["day"] == (start + timedelta(days=5)).isoformat()
    restored = SimpleNamespace(runtime_store=coord.runtime_store)
    assert learned_mod.bias_evidence_days(restored) == rows
    junk = SimpleNamespace(runtime_store=SimpleNamespace(get=lambda k: {"days": 5}))
    assert learned_mod.bias_evidence_days(junk) == []


def test_standard_route_constants_are_pinned():
    assert BIAS_MIN_EVIDENCE_DAYS == 5
    assert BIAS_MAX_STEP == 0.01
    assert BIAS_MAX_DEVIATION == 0.15


async def test_section_round_trips_through_the_real_runtime_store(
    hass, hass_storage
) -> None:
    from custom_components.alpha_ems_manager.ems_runtime_store import (
        EmsRuntimeStore,
    )

    rows = [
        {
            "day": "2027-01-05",
            "eligible": True,
            "forecast_share": 0.8333,
            "bias_pct": 3.2,
        },
        {"day": "2027-01-06", "eligible": False, "reason": "no_regret_record"},
    ]
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()
    coord = SimpleNamespace(
        runtime_store=store,
        evidence_store=_Evidence({}),
        forecast_error_trend=error_trend.ErrorTrend(),
    )
    store.set_section("bias_evidence", {"v": 1, "days": rows})
    await store.async_flush()
    reloaded = EmsRuntimeStore(hass, "entry1")
    await reloaded.async_load()
    assert reloaded.get("bias_evidence") == {"v": 1, "days": rows}
    restored = SimpleNamespace(runtime_store=reloaded)
    assert learned_mod.bias_evidence_days(restored) == rows
    assert coord.runtime_store is store


def test_standard_route_block_keeps_required_days_and_has_no_status():
    block = learned_mod.bias_evidence_block(_flex_coord(_all_regret(2)), flex=False)
    assert block["required_days"] == BIAS_MIN_EVIDENCE_DAYS
    assert "status" not in block and "route_note" not in block


def test_night_plan_identical_with_and_without_flex_diagnostics():
    """Night fixture: battery rows, end SoC and reserve ignore the diagnostics text."""
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        BiasCorrectionState,
    )
    from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
    from tests.ems.optimizer.test_natural_hold import INV, _battery

    def night() -> Problem:
        n = 32
        return Problem(
            steps=n,
            step_h=0.25,
            import_price=[0.10] * 16 + [0.40] * 16,
            export_price=[0.0] * n,
            load_kwh=[0.3] * n,
            pv_kwh=[0.0] * n,
            battery=_battery(),
            inverter=INV,
            soc0_kwh=2.0,
        )

    before = solve_plan(night())
    coord = _flex_coord(_all_regret(8))
    _run_days(coord, 4)
    learned_mod.bias_evidence_block(coord, flex=True)
    diag = BiasCorrectionState().diagnostics(date(2027, 1, 5), flex_load=True)
    after = solve_plan(night())
    assert diag["load"]["applied_factor"] == 1.0
    assert (after.steps, after.end_soc_kwh, after.status) == (
        before.steps,
        before.end_soc_kwh,
        before.status,
    )
