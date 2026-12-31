"""Flex-route shadow-versus-actual recorder and restart round trip (#3999)."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.ems_runtime import learned as learned_mod
from custom_components.alpha_ems_manager.ems_runtime_store import EmsRuntimeStore
from tests.ems.integration.conftest import requires_solver
from tests.test_bias_evidence_flex import _all_regret, _flex_coord, _run_days
from tests.test_ems_load_alignment import DAY, _close, _prepared, _refresh, _teach_day


def test_recorder_stores_real_alignment_rows_once() -> None:
    coord = _flex_coord(_all_regret(3))
    _run_days(coord, 3)
    rows = learned_mod.flex_shadow_days(coord)
    align = {r["day"]: r for r in learned_mod.load_alignment_rows(coord)}
    assert rows and {r["day"] for r in rows} <= set(align)
    for r in rows:
        a = align[r["day"]]
        assert r["lp_kwh"] == a["lp_load_kwh"]
        assert r["target_kwh"] == round(a["actual_base_kwh"] + a["addback_kwh"], 4)
    assert coord.runtime_store.sections["flex_bias_shadow"] == {"v": 1, "days": rows}
    before = [dict(r) for r in rows]
    learned_mod._record_shadow_rows(coord)
    learned_mod._record_shadow_rows(coord)
    assert learned_mod.flex_shadow_days(coord) == before


def test_recorder_skips_malformed_rows_and_never_raises(monkeypatch) -> None:
    coord = SimpleNamespace(runtime_store=None)
    bad = [
        {
            "day": "2027-01-01",
            "lp_load_kwh": None,
            "addback_kwh": 1,
            "actual_base_kwh": 1,
        },
        "junk",
        {
            "day": "2027-01-02",
            "lp_load_kwh": 5.0,
            "addback_kwh": 1.0,
            "actual_base_kwh": 3.0,
        },
    ]
    monkeypatch.setattr(learned_mod, "load_alignment_rows", lambda c: bad)
    learned_mod._record_shadow_rows(coord)
    assert [r["day"] for r in learned_mod.flex_shadow_days(coord)] == ["2027-01-02"]
    monkeypatch.setattr(learned_mod, "load_alignment_rows", lambda c: 1 / 0)
    learned_mod._record_shadow_rows(coord)  # must not raise


def test_recorder_keeps_at_most_thirty_rows(monkeypatch) -> None:
    coord = SimpleNamespace(runtime_store=None)
    rows = [
        {
            "day": (DAY + timedelta(days=i)).isoformat(),
            "lp_load_kwh": 10.0,
            "addback_kwh": 1.0,
            "actual_base_kwh": 9.0,
        }
        for i in range(40)
    ]
    monkeypatch.setattr(learned_mod, "load_alignment_rows", lambda c: rows)
    learned_mod._record_shadow_rows(coord)
    stored = learned_mod.flex_shadow_days(coord)
    assert len(stored) == 30
    assert stored[-1]["day"] == rows[-1]["day"]


def test_standard_route_stores_nothing() -> None:
    coord = _prepared(False)
    coord.runtime_store = SimpleNamespace(
        get=lambda k: None,
        set_section=lambda k, v: (_ for _ in ()).throw(AssertionError),
    )
    coord.evidence_store = SimpleNamespace(get_day=lambda d: None)
    coord.ems_store = SimpleNamespace(async_save=lambda state: None)
    _refresh(coord)
    _teach_day(coord, DAY)
    _close(coord, DAY)
    assert getattr(coord, "flex_bias_shadow_rows", []) == []
    assert learned_mod.flex_shadow_block(coord, flex=False)["days"] == []
    assert learned_mod.flex_shadow_block(coord, flex=False)["applied"] is False


async def test_restart_round_trip(hass) -> None:
    rows = [
        {
            "day": "2027-01-05",
            "factor": 0.95,
            "lp_kwh": 20.0,
            "shadow_kwh": 19.0,
            "target_kwh": 18.0,
            "improvement_kwh": 1.0,
        }
    ]
    store = EmsRuntimeStore(hass, "entry1")
    await store.async_load()
    store.set_section("flex_bias_shadow", {"v": 1, "days": rows})
    await store.async_flush()
    reloaded = EmsRuntimeStore(hass, "entry1")
    await reloaded.async_load()
    assert reloaded.get("flex_bias_shadow") == {"v": 1, "days": rows}
    assert learned_mod.flex_shadow_days(SimpleNamespace(runtime_store=reloaded)) == rows


def test_block_carries_read_only_gate() -> None:
    coord = _flex_coord(_all_regret(3))
    _run_days(coord, 3)
    block = learned_mod.flex_shadow_block(coord, flex=True)
    assert block["applied"] is False
    assert block["gate"]["status"] in {"collecting", "passed", "blocked"}
    assert block["gate"]["required_days"] == 7
    assert learned_mod.flex_shadow_block(coord, flex=False)["gate"]["streak_days"] == 0


def test_recorder_stores_ratio_fields_once_per_day(monkeypatch) -> None:
    coord = SimpleNamespace(runtime_store=None)
    rows = [
        {
            "day": (DAY + timedelta(days=i)).isoformat(),
            "lp_load_kwh": 16.0,
            "addback_kwh": 2.0,
            "actual_base_kwh": 10.0,
        }
        for i in range(3)
    ]
    monkeypatch.setattr(learned_mod, "load_alignment_rows", lambda c: rows)
    learned_mod._record_shadow_rows(coord)
    learned_mod._record_shadow_rows(coord)
    stored = learned_mod.flex_shadow_days(coord)
    assert [r["day"] for r in stored] == [r["day"] for r in rows]
    assert stored[0]["ratio_factor"] == 1.0
    assert stored[1]["ratio_factor"] == round(10 / 14, 4)
    assert stored[1]["lp_base_kwh"] == 14.0
    assert all(r["factor"] == 1.0 for r in stored)


def test_old_rows_without_ratio_fields_load_and_are_skipped(monkeypatch) -> None:
    old = {
        "day": (DAY - timedelta(days=1)).isoformat(),
        "factor": 1.0,
        "lp_kwh": 20.0,
        "shadow_kwh": 20.0,
        "target_kwh": 18.0,
        "improvement_kwh": 0.0,
    }
    store = SimpleNamespace(get=lambda k: {"v": 1, "days": [old]})
    coord = SimpleNamespace(runtime_store=store)
    assert learned_mod.flex_shadow_days(coord) == [old]
    monkeypatch.setattr(
        learned_mod,
        "load_alignment_rows",
        lambda c: [
            {
                "day": DAY.isoformat(),
                "lp_load_kwh": 16.0,
                "addback_kwh": 2.0,
                "actual_base_kwh": 10.0,
            }
        ],
    )
    learned_mod._record_shadow_rows(coord)
    assert learned_mod.flex_shadow_days(coord)[-1]["ratio_factor"] == 1.0


def test_closed_flex_day_stores_base_quarters_and_metrics() -> None:
    coord = _flex_coord(_all_regret(3))
    _run_days(coord, 3)
    align = {r["day"]: r for r in learned_mod.load_alignment_rows(coord)}
    rows = learned_mod.flex_shadow_days(coord)
    assert rows
    for r in rows:
        pairs = align[r["day"]]["base_quarters"]
        assert pairs and all(len(p) == 2 for p in pairs)
        assert round(sum(p[1] for p in pairs), 1) == pytest.approx(
            align[r["day"]]["actual_base_kwh"], abs=0.5
        )
        for key in (
            "bias_raw_pct",
            "bias_corrected_pct",
            "wape_raw_pct",
            "wape_corrected_pct",
            "under_corrected_pct",
        ):
            assert key in r


def test_legacy_accumulator_closes_without_base_quarters() -> None:
    from datetime import UTC, datetime

    coord = _flex_coord(_all_regret(1))
    tz = UTC
    day = DAY
    state = learned_mod._alignment_for_basis(coord, "native")
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    for i in range(96):
        key = (start + timedelta(minutes=15 * i)).isoformat()
        state["buffer"][key] = [0.2, 0.05]
    acc = {"day": day.isoformat(), "n": 96, "actual_kwh": 9.6, "last": None}
    row = learned_mod._alignment_row(coord, state, acc, tz)
    assert row is not None and "base_quarters" not in row
    assert row["n_quarters"] == 96


def test_block_carries_read_only_promotion_on_both_routes() -> None:
    coord = _flex_coord(_all_regret(3))
    _run_days(coord, 3)
    for flex in (True, False):
        promo = learned_mod.flex_shadow_block(coord, flex=flex)["promotion"]
        assert promo["criterion_met"] is False
        assert promo["reason"] == "collecting_days"
        assert promo["thresholds"]["min_days"] == 7
    for flex in (True, False):
        block = learned_mod.flex_shadow_block(coord, flex=flex)
        for key in ("promotion_fast", "promotion_intraday"):
            assert block[key]["reason"] == "collecting_days"
            assert block[key]["criterion_met"] is False
            assert "indicative_eur" not in block[key]
        assert block["flagged_days"] == {"count": 0, "fast_better": 0, "days": []}
        assert block["applied"] is False
    standard = learned_mod.flex_shadow_block(coord, flex=False)["promotion"]
    assert standard["days"] == 0
    assert "promotion" not in learned_mod.flex_shadow_block(coord, flex=True).get(
        "bias_correction", {}
    )


def test_block_promotion_indicative_eur_aligned_with_window() -> None:
    coord = SimpleNamespace(runtime_store=None)
    days = [f"2027-01-{d:02d}" for d in range(1, 8)]
    coord.flex_bias_shadow_rows = [
        {
            "day": d,
            "day_type": "weekend" if i >= 5 else "workday",
            "actual_base_kwh": 10.0,
            "bias_raw_pct": 40.0,
            "bias_corrected_pct": 2.0,
            "wape_raw_pct": 45.0,
            "wape_corrected_pct": 20.0,
            "under_corrected_pct": 1.0,
            "lp_base_kwh": 20.0,
            "ratio_shadow_kwh": 14.0,
            "addback_kwh": 0.0,
        }
        for i, d in enumerate(days)
    ]
    eur = {days[-1]: 0.4, days[-2]: 0.4}
    block = learned_mod.flex_shadow_block(coord, flex=True, forecast_load_eur=eur)
    promo = block["promotion"]
    ind = promo["indicative_eur"]
    assert ind["label"] == "indicative, apportioned"
    assert [d["day"] for d in ind["days"]] == promo["window_days"] == days
    assert ind["days"][-1]["saving_eur"] == pytest.approx(0.24)
    assert ind["days"][0]["saving_eur"] is None
    assert ind["total_saving_eur"] == pytest.approx(0.48)
    bare = learned_mod.flex_shadow_block(coord, flex=True)
    assert bare["promotion"]["indicative_eur"]["total_saving_eur"] is None
    empty = learned_mod.flex_shadow_block(coord, flex=False)
    assert empty["promotion"]["indicative_eur"]["days"] == []


def test_recorder_stores_ratio2_fields_and_leaves_old_row_untouched(
    monkeypatch,
) -> None:
    old = {
        "day": (DAY - timedelta(days=1)).isoformat(),
        "factor": 1.0,
        "lp_kwh": 20.0,
        "shadow_kwh": 20.0,
        "target_kwh": 18.0,
        "improvement_kwh": 0.0,
    }
    snapshot = dict(old)
    store = SimpleNamespace(get=lambda k: {"v": 1, "days": [old]})
    coord = SimpleNamespace(runtime_store=store)
    monkeypatch.setattr(
        learned_mod,
        "load_alignment_rows",
        lambda c: [
            {
                "day": DAY.isoformat(),
                "lp_load_kwh": 16.0,
                "addback_kwh": 2.0,
                "actual_base_kwh": 10.0,
                "base_quarters": [[7.0, 5.0], [7.0, 5.0]],
            }
        ],
    )
    learned_mod._record_shadow_rows(coord)
    stored = learned_mod.flex_shadow_days(coord)
    assert stored[0] == snapshot
    assert "ratio2_factor" not in stored[0]
    assert stored[-1]["ratio2_factor"] == 1.0
    assert stored[-1]["ratio2_shadow_kwh"] == 16.0
    assert "ratio2_bias_corrected_pct" in stored[-1]
    assert not any(k.startswith("ratio2_") and "raw" in k for k in stored[-1])


def test_recorder_row_has_absence_fields_and_old_rows_load(monkeypatch) -> None:
    old = {"day": (DAY - timedelta(days=1)).isoformat(), "factor": 1.0}
    store = SimpleNamespace(get=lambda k: {"v": 1, "days": [old]})
    coord = SimpleNamespace(runtime_store=store)
    monkeypatch.setattr(
        learned_mod,
        "load_alignment_rows",
        lambda c: [
            {
                "day": DAY.isoformat(),
                "lp_load_kwh": 16.0,
                "addback_kwh": 2.0,
                "actual_base_kwh": 10.0,
            }
        ],
    )
    learned_mod._record_shadow_rows(coord)
    stored = learned_mod.flex_shadow_days(coord)
    assert "absence_flag" not in stored[0]
    assert stored[-1]["absence_flag"] is False
    assert stored[-1]["absence_days"] == 0
    assert stored[-1]["absence_ratio"] is None


def test_recorder_stores_intraday_fields_and_old_rows_load(monkeypatch) -> None:
    old = {"day": (DAY - timedelta(days=1)).isoformat(), "factor": 1.0}
    store = SimpleNamespace(get=lambda k: {"v": 1, "days": [old]})
    coord = SimpleNamespace(runtime_store=store)
    monkeypatch.setattr(
        learned_mod,
        "load_alignment_rows",
        lambda c: [
            {
                "day": DAY.isoformat(),
                "lp_load_kwh": 96.0,
                "addback_kwh": 0.0,
                "actual_base_kwh": 96.0,
                "base_quarters": [[1.0, 1.0]] * 96,
            },
            {
                "day": (DAY + timedelta(days=1)).isoformat(),
                "lp_load_kwh": 16.0,
                "addback_kwh": 2.0,
                "actual_base_kwh": 10.0,
                "base_quarters": [[7.0, 5.0], [7.0, 5.0]],
            },
        ],
    )
    learned_mod._record_shadow_rows(coord)
    stored = learned_mod.flex_shadow_days(coord)
    assert "intraday_wape_corrected_pct" not in stored[0]
    by_day = {r["day"]: r for r in stored}
    assert "intraday_wape_corrected_pct" in by_day[DAY.isoformat()]
    short = by_day[(DAY + timedelta(days=1)).isoformat()]
    assert not any(k.startswith("intraday_") for k in short)


# --- Upgrade round trip: pre-change document, record, save, restore (#4344) ---


def _old_row(day: str, i: int = 0) -> dict:
    return {
        "day": day,
        "factor": 0.95,
        "lp_kwh": 20.0 + i,
        "shadow_kwh": 19.0,
        "target_kwh": 18.0,
        "improvement_kwh": 1.0,
    }


def _old_sections(rows: list[dict]) -> dict:
    """A document in the layout before the ratio2, absence and intraday fields."""
    return {
        "flex_bias_shadow": {"v": 1, "days": rows},
        "bias_correction": {
            "v": 1,
            "load": {
                "factor": 0.97,
                "last_day": "2026-12-01",
                "evidence_days": 4,
                "evidence_day": "2026-12-01",
                "direction": 1,
                "pending_direction": 0,
                "pending_days": 0,
            },
        },
        "bias_evidence": {
            "v": 1,
            "days": [{"day": "2026-12-01", "eligible": True, "bias_pct": 3.5}],
        },
        "load_alignment": {"v": 1, "days": [{"day": "2026-12-01", "lp_load_kwh": 9.0}]},
        "forecast_error_trend": {
            "v": 1,
            "active": {},
            "data": {"load": {"champion": {"days": {"2026-12-01": [1.0, 2.0]}}}},
        },
    }


_UNTOUCHED = (
    "bias_correction",
    "bias_evidence",
    "load_alignment",
    "forecast_error_trend",
)


async def _restore_store(hass, sections: dict | None = None) -> EmsRuntimeStore:
    store = EmsRuntimeStore(hass, "entry4344")
    await store.async_load()
    for key, value in (sections or {}).items():
        store.set_section(key, value)
    await store.async_flush()
    reloaded = EmsRuntimeStore(hass, "entry4344")
    await reloaded.async_load()
    return reloaded


def _alignment(monkeypatch, days: list[str]) -> None:
    monkeypatch.setattr(
        learned_mod,
        "load_alignment_rows",
        lambda c: [
            {
                "day": d,
                "lp_load_kwh": 96.0,
                "addback_kwh": 0.0,
                "actual_base_kwh": 96.0,
                "base_quarters": [[1.0, 1.0]] * 96,
            }
            for d in days
        ],
    )


async def test_pre_change_document_survives_record_save_restore(
    hass, monkeypatch
) -> None:
    old_rows = [_old_row(f"2026-12-0{d}", d) for d in range(1, 4)]
    sections = _old_sections(old_rows)
    store = await _restore_store(hass, sections)
    # AC-1: every old row restores equal to the input.
    coord = SimpleNamespace(runtime_store=store)
    assert learned_mod.flex_shadow_days(coord) == old_rows
    # AC-2: record one new closed day, save, restore again.
    _alignment(monkeypatch, [DAY.isoformat()])
    learned_mod._record_shadow_rows(coord)
    await store.async_flush()
    again = EmsRuntimeStore(hass, "entry4344")
    await again.async_load()
    stored = learned_mod.flex_shadow_days(SimpleNamespace(runtime_store=again))
    assert stored[:3] == old_rows
    new = stored[-1]
    assert new["day"] == DAY.isoformat()
    assert {"ratio2_factor", "ratio2_shadow_kwh", "ratio2_bias_corrected_pct"} <= set(
        new
    )
    assert {"ratio2_wape_corrected_pct", "ratio2_under_corrected_pct"} <= set(new)
    assert {"absence_flag", "absence_days", "absence_ratio"} <= set(new)
    assert {
        "intraday_bias_corrected_pct",
        "intraday_wape_corrected_pct",
        "intraday_under_corrected_pct",
    } <= set(new)
    # AC-3: the other learning sections are equal before and after.
    for key in _UNTOUCHED:
        assert again.get(key) == sections[key], key
    # AC-4: section versions are not bumped.
    for key in ("flex_bias_shadow", "bias_correction", "bias_evidence"):
        assert again.get(key)["v"] == 1, key
    assert learned_mod.FLEX_SHADOW_RETENTION == 30


async def test_thirty_stored_rows_drop_only_the_oldest(hass, monkeypatch) -> None:
    start = DAY - timedelta(days=40)
    old_rows = [_old_row((start + timedelta(days=i)).isoformat(), i) for i in range(30)]
    store = await _restore_store(hass, _old_sections(old_rows))
    coord = SimpleNamespace(runtime_store=store)
    _alignment(monkeypatch, [DAY.isoformat()])
    learned_mod._record_shadow_rows(coord)
    stored = learned_mod.flex_shadow_days(coord)
    assert len(stored) == 30
    assert stored[:-1] == old_rows[1:]
    assert stored[-1]["day"] == DAY.isoformat()
    assert store.get("flex_bias_shadow")["days"] == stored


async def test_corrupt_stored_rows_are_skipped_without_losing_others(hass) -> None:
    good = [_old_row("2026-12-01"), _old_row("2026-12-03", 2)]
    mixed = [good[0], "junk", 7, None, {"factor": 1.0}, {"day": 5}, good[1]]
    store = await _restore_store(hass, _old_sections(mixed))
    coord = SimpleNamespace(runtime_store=store)
    assert learned_mod.flex_shadow_days(coord) == good


def _priced_coord(prices: dict, rows: list[dict]) -> SimpleNamespace:
    def prices_for_day(day, count):
        return prices[day.isoformat()](count)

    return SimpleNamespace(
        runtime_store=None, flex_bias_shadow_rows=rows, _prices_for_day=prices_for_day
    )


def test_mean_import_price_helper_none_for_missing_and_never_raises() -> None:
    nan = float("nan")
    coord = _priced_coord(
        {
            "2027-01-01": lambda n: ([0.2, 0.4, None, nan], [0.0] * 4, "issued"),
            "2027-01-02": lambda n: None,
            "2027-01-03": lambda n: ([None] * 4, [None] * 4, "issued"),
            "2027-01-04": lambda n: (_ for _ in ()).throw(RuntimeError("boom")),
        },
        [],
    )
    out = learned_mod.mean_import_price_by_day(
        coord, [f"2027-01-0{d}" for d in range(1, 5)] + ["bad-day"]
    )
    assert out == {"2027-01-01": pytest.approx(0.3)}
    assert learned_mod.mean_import_price_by_day(SimpleNamespace(), ["2027-01-01"]) == {}


def test_block_price_based_euro_without_regret_split() -> None:
    days = [f"2027-01-{d:02d}" for d in range(1, 8)]
    rows = [
        {
            "day": d,
            "day_type": "weekend" if i >= 5 else "workday",
            "actual_base_kwh": 10.0,
            "bias_raw_pct": 40.0,
            "bias_corrected_pct": 2.0,
            "wape_raw_pct": 45.0,
            "wape_corrected_pct": 20.0,
            "under_corrected_pct": 1.0,
            "lp_base_kwh": 20.0,
            "ratio_shadow_kwh": 14.0,
            "addback_kwh": 0.0,
        }
        for i, d in enumerate(days)
    ]
    prices = {d: (lambda n: ([0.25] * n, [0.0] * n, "issued")) for d in days[:-1]}
    prices[days[-1]] = lambda n: None
    block = learned_mod.flex_shadow_block(_priced_coord(prices, rows), flex=True)
    ind = block["promotion"]["indicative_eur"]
    assert block["applied"] is False
    assert ind["label"] == "indicative, apportioned"
    assert ind["price_based_label"] == "indicative, price-weighted"
    assert ind["total_saving_eur"] is None  # no regret split at all
    # raw error 10 kWh, corrected 4 kWh, 6 kWh * 0.25 EUR/kWh per priced day
    assert [d["saving_eur_price_based"] for d in ind["days"]] == [
        pytest.approx(1.5)
    ] * 6 + [None]
    assert ind["days"][0]["mean_price_eur_per_kwh"] == pytest.approx(0.25)
    assert ind["days"][-1]["mean_price_eur_per_kwh"] is None
    assert ind["total_saving_eur_price_based"] == pytest.approx(9.0)
    promo = block["promotion"]
    assert promo["price_based_saving_eur"] == pytest.approx(9.0)
    assert promo["days_without_regret"] == 6


def test_block_key_set_is_pinned() -> None:
    block = learned_mod.flex_shadow_block(
        SimpleNamespace(runtime_store=None), flex=True
    )
    assert set(block) == {
        "route",
        "days",
        "applied",
        "gate",
        "promotion",
        "promotion_fast",
        "promotion_intraday",
        "promotion_robust",
        "flagged_days",
        "live_vs_shadow",
        "attribution",
        "sign_convention",
        # The shadow outlier rule summary (c921d8b8), record only.
        "outlier_rule",
    }
    assert set(block["promotion"]["indicative_eur"]) == {
        "label",
        "days",
        "total_saving_eur",
        "price_based_label",
        "total_saving_eur_price_based",
        "per_quarter_label",
        "total_saving_eur_per_quarter",
        "annualised_eur_per_quarter",
    }


@requires_solver
def test_flex_shadow_keeps_load_series_and_battery_plan(monkeypatch) -> None:
    """The shadow rows and the price helper never reach the load series or the LP."""
    from datetime import UTC, date, datetime

    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
        BiasCorrectionState,
    )
    from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
    from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
    from tests.ems.optimizer.test_natural_hold import INV, _battery

    t0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
    base = ForecastSeries(t0, t0, 15, (2.0,), (2.0,), (2.0,))
    monkeypatch.setattr(
        ems_runner,
        "_load_series_unscaled",
        lambda *a: (base, ems_runner.LOAD_SOURCE_LEARNED),
    )
    view = SimpleNamespace(today=date(2027, 1, 5))
    rows = [
        {
            "day": f"2027-01-0{d}",
            "actual_base_kwh": 10.0,
            "lp_base_kwh": 20.0,
            "ratio_shadow_kwh": 14.0,
            "addback_kwh": 0.0,
        }
        for d in range(1, 5)
    ]
    prices = {r["day"]: (lambda n: ([0.3] * n, [0.0] * n, "issued")) for r in rows}

    def night() -> Problem:
        n = 32  # 8 h night, cheap first half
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

    def snapshot(shadow_rows):
        coord = _priced_coord(prices, shadow_rows)
        coord.bias_correction = BiasCorrectionState()
        learned_mod.flex_shadow_block(coord, flex=True)
        series = ems_runner._load_series(coord, t0, view, None)[0]
        plan = solve_plan(night())
        return series, plan.steps, plan.end_soc_kwh, plan.status

    assert snapshot([]) == snapshot(rows)


def _lvs_rows(n: int = 7) -> list[dict]:
    rows = []
    for i in range(n):
        sign = 1 if i % 2 == 0 else -1
        rows.append(
            {
                "day": f"2027-01-{i + 1:02d}",
                "bias_raw_pct": sign * (10.0 + i),
                "wape_raw_pct": 40.0 + i,
                "bias_corrected_pct": sign * (5.0 + i),
                "wape_corrected_pct": 30.0 + i,
                "ratio2_bias_corrected_pct": sign * (4.0 + i),
                "ratio2_wape_corrected_pct": 20.0 + i,
                "intraday_bias_corrected_pct": sign * (3.0 + i),
                "intraday_wape_corrected_pct": 10.0 + i,
            }
        )
    return rows


_LVS_FIELDS = {
    "raw": ("bias_raw_pct", "wape_raw_pct"),
    "ratio": ("bias_corrected_pct", "wape_corrected_pct"),
    "ratio2": ("ratio2_bias_corrected_pct", "ratio2_wape_corrected_pct"),
    "intraday": ("intraday_bias_corrected_pct", "intraday_wape_corrected_pct"),
}


def test_live_vs_shadow_collecting_below_seven_days() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.flex_shadow import (
        live_vs_shadow,
    )

    out = live_vs_shadow(_lvs_rows(6))
    assert out["status"] == "collecting"
    assert out["days_found"] == 6
    for name in _LVS_FIELDS:
        assert out[name] == {
            "bias_pct": None,
            "wape_pct": None,
            "mae_bias_pct": None,
            "days_used": 0,
        }
    assert live_vs_shadow(_lvs_rows(7))["raw"]["bias_pct"] is not None
    out = live_vs_shadow([])
    assert out["status"] == "collecting" and out["days_found"] == 0
    for name in _LVS_FIELDS:
        assert out[name]["bias_pct"] is None
        assert out[name]["wape_pct"] is None
        assert out[name]["mae_bias_pct"] is None
        assert out[name]["days_used"] == 0


@pytest.mark.parametrize("name", list(_LVS_FIELDS))
def test_live_vs_shadow_means_by_variant(name) -> None:
    from custom_components.alpha_ems_manager.ems.forecast.flex_shadow import (
        live_vs_shadow,
    )

    rows = _lvs_rows(7)
    bias_k, wape_k = _LVS_FIELDS[name]
    biases = [r[bias_k] for r in rows]
    out = live_vs_shadow(rows)
    assert out["status"] == "ready" and out["days_found"] == 7
    v = out[name]
    assert v["bias_pct"] == round(sum(biases) / 7, 2)
    assert v["wape_pct"] == round(sum(r[wape_k] for r in rows) / 7, 2)
    assert v["mae_bias_pct"] == round(sum(abs(b) for b in biases) / 7, 2)
    assert v["mae_bias_pct"] != v["bias_pct"]
    assert v["days_used"] == 7


def test_live_vs_shadow_missing_fields_skip_that_variant_only() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.flex_shadow import (
        live_vs_shadow,
    )

    rows = _lvs_rows(7)
    for k in _LVS_FIELDS["intraday"]:
        del rows[2][k]
    out = live_vs_shadow(rows)
    assert out["status"] == "ready"
    assert out["intraday"]["days_used"] == 6
    assert out["raw"]["days_used"] == 7
    kept = [r["intraday_bias_corrected_pct"] for r in rows if r is not rows[2]]
    assert out["intraday"]["bias_pct"] == round(sum(kept) / 6, 2)


def test_live_vs_shadow_uses_last_seven_days() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.flex_shadow import (
        live_vs_shadow,
    )

    rows = _lvs_rows(9)
    out = live_vs_shadow(rows)
    last = rows[-7:]
    assert out["raw"]["wape_pct"] == round(sum(r["wape_raw_pct"] for r in last) / 7, 2)


def test_block_carries_live_vs_shadow(monkeypatch) -> None:
    coord = SimpleNamespace(runtime_store=None)
    rows = _lvs_rows(7)
    monkeypatch.setattr(learned_mod, "flex_shadow_days", lambda c: rows)
    before = [dict(r) for r in rows]
    block = learned_mod.flex_shadow_block(coord, flex=True)
    assert block["applied"] is False
    assert block["live_vs_shadow"]["status"] == "ready"
    assert block["live_vs_shadow"]["raw"]["days_used"] == 7
    assert rows == before
    std = learned_mod.flex_shadow_block(coord, flex=False)
    assert std["applied"] is False
    assert std["live_vs_shadow"]["status"] == "collecting"
    assert std["live_vs_shadow"]["days_found"] == 0


def _att_row(day, day_type, imm, mat):
    return {
        "day": day,
        "day_type": day_type,
        "attribution": {
            "immature": dict(
                zip(("lp_base_kwh", "actual_base_kwh", "n_quarters"), imm, strict=True)
            ),
            "mature": dict(
                zip(("lp_base_kwh", "actual_base_kwh", "n_quarters"), mat, strict=True)
            ),
        },
    }


def test_attribution_summary_pooled_bias_and_shares_per_day_type() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.flex_shadow import (
        attribution_summary,
    )

    rows = [
        _att_row("2027-01-04", "workday", (15.0, 10.0, 4), (22.0, 20.0, 6)),
        _att_row("2027-01-05", "workday", (5.0, 5.0, 2), (10.0, 10.0, 8)),
        _att_row("2027-01-09", "weekend", (3.0, 2.0, 1), (9.0, 12.0, 9)),
        {"day": "2027-01-01", "day_type": "workday"},  # older row, skipped
    ]
    out = attribution_summary(rows)
    assert out["days_used"] == 3
    assert out["immature"]["bias_pct"] == round(100 * (23 - 17) / 17, 2)
    assert out["mature"]["bias_pct"] == round(100 * (41 - 42) / 42, 2)
    assert out["immature"]["n_quarters"] == 7
    assert out["immature"]["error_share_pct"] + out["mature"]["error_share_pct"] == (
        pytest.approx(100, abs=0.01)
    )
    wd = out["workday"]
    assert wd["days_used"] == 2
    assert wd["immature"]["bias_pct"] == round(100 * 5 / 15, 2)
    assert wd["mature"]["bias_pct"] == round(100 * 2 / 30, 2)
    assert wd["immature"]["error_share_pct"] == round(100 * 5 / 7, 2)
    assert out["weekend"]["days_used"] == 1
    assert out["weekend"]["mature"]["bias_pct"] == -25.0


def test_attribution_summary_null_when_nothing_to_split() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.flex_shadow import (
        attribution_summary,
    )

    out = attribution_summary([])
    assert out["days_used"] == 0
    assert out["immature"]["bias_pct"] is None
    assert out["immature"]["error_share_pct"] is None
    zero = attribution_summary(
        [_att_row("2027-01-04", "workday", (1.0, 1.0, 1), (2.0, 2.0, 1))]
    )
    assert zero["mature"]["bias_pct"] == 0.0
    assert zero["mature"]["error_share_pct"] is None
    assert zero["weekend"]["days_used"] == 0


def test_shadow_day_row_copies_attribution_and_block_exposes_it(monkeypatch) -> None:
    from custom_components.alpha_ems_manager.ems.forecast.flex_shadow import (
        shadow_day_row,
    )

    att = _att_row("x", "workday", (1.0, 1.0, 1), (2.0, 1.0, 3))["attribution"]
    alignment = {
        "day": "2027-01-04",
        "lp_load_kwh": 5.0,
        "addback_kwh": 2.0,
        "actual_base_kwh": 2.0,
        "attribution": att,
    }
    row = shadow_day_row(alignment, [])
    assert row["attribution"] == att
    assert "attribution" not in shadow_day_row({**alignment, "attribution": None}, [])
    coord = SimpleNamespace(runtime_store=None)
    rows = [row, {"day": "2027-01-03", "day_type": "workday"}]
    monkeypatch.setattr(learned_mod, "flex_shadow_days", lambda c: rows)
    block = learned_mod.flex_shadow_block(coord, flex=True)
    assert block["applied"] is False
    assert block["attribution"]["days_used"] == 1
    assert block["attribution"]["mature"]["n_quarters"] == 3


def _robust_prior(ratios: list[float], day: str = "2026-06-10") -> list[dict]:
    from datetime import date

    end = date.fromisoformat(day)
    return [
        {
            "day": (end - timedelta(days=i + 1)).isoformat(),
            "lp_base_kwh": 10.0,
            "actual_base_kwh": 10.0 * r,
        }
        for i, r in enumerate(ratios)
    ]


def test_robust_factor_leaves_out_outlier_day() -> None:
    from datetime import date

    from custom_components.alpha_ems_manager.ems.forecast.flex_shadow import (
        ratio_shadow_factor,
        robust_shadow_factor,
    )

    rows = _robust_prior([0.8] * 6 + [2.0])
    day = date(2026, 6, 10)
    factor, excluded, fallback = robust_shadow_factor(rows, day)
    assert factor == pytest.approx(0.8)
    assert excluded == ["2026-06-03"]
    assert fallback is False
    assert ratio_shadow_factor(rows, day) > factor


def test_robust_factor_equals_ratio_when_all_inside_band() -> None:
    from datetime import date

    from custom_components.alpha_ems_manager.ems.forecast.flex_shadow import (
        ratio_shadow_factor,
        robust_shadow_factor,
    )

    rows = _robust_prior([0.8, 0.85, 0.9, 0.75, 0.8, 0.82, 0.88])
    day = date(2026, 6, 10)
    factor, excluded, fallback = robust_shadow_factor(rows, day)
    assert factor == ratio_shadow_factor(rows, day)
    assert excluded == [] and fallback is False


def test_robust_factor_falls_back_with_too_few_days_left() -> None:
    from datetime import date

    from custom_components.alpha_ems_manager.ems.forecast.flex_shadow import (
        ratio_shadow_factor,
        robust_shadow_factor,
    )

    day = date(2026, 6, 10)
    # 4 days: median 0.9 -> band 0.603..1.35, two days outside -> 2 left.
    rows = _robust_prior([0.9, 0.9, 2.0, 0.3])
    factor, excluded, fallback = robust_shadow_factor(rows, day)
    assert len(excluded) == 2 and fallback is True
    assert factor == ratio_shadow_factor(rows, day)
    # Boundary: exactly 3 days left is not a fallback.
    _, _, fb3 = robust_shadow_factor(_robust_prior([0.9, 0.9, 0.9, 2.0]), day)
    assert fb3 is False
    # No rows at all.
    assert robust_shadow_factor([], day) == (1.0, [], True)


def test_robust_factor_clamped_to_floor_and_cap() -> None:
    from datetime import date

    from custom_components.alpha_ems_manager.ems.forecast.flex_shadow import (
        SHADOW_RATIO_MIN_FACTOR,
        robust_shadow_factor,
    )

    day = date(2026, 6, 10)
    assert robust_shadow_factor(_robust_prior([0.2] * 5), day)[0] == (
        SHADOW_RATIO_MIN_FACTOR
    )
    assert robust_shadow_factor(_robust_prior([1.4] * 5), day)[0] == 1.0


def test_shadow_day_row_robust_fields_and_block_key() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.flex_shadow import (
        shadow_day_row,
    )

    prior = [
        {**r, "day": r["day"]} for r in _robust_prior([0.8] * 6 + [2.0], "2026-06-10")
    ]
    alignment = {
        "day": "2026-06-10",
        "lp_load_kwh": 12.0,
        "addback_kwh": 2.0,
        "actual_base_kwh": 8.0,
        "base_quarters": [[5.0, 4.0], [5.0, 4.0]],
    }
    row = shadow_day_row(alignment, [], prior)
    assert row is not None
    assert row["robust_factor"] == pytest.approx(0.8)
    assert row["robust_factor"] != row["ratio_factor"]
    assert row["robust_shadow_kwh"] == pytest.approx(
        row["robust_factor"] * row["lp_base_kwh"] + row["addback_kwh"], abs=1e-3
    )
    assert row["robust_excluded_days"] == ["2026-06-03"]
    assert row["robust_fallback"] is False
    for key in (
        "robust_bias_corrected_pct",
        "robust_wape_corrected_pct",
        "robust_under_corrected_pct",
    ):
        assert row[key] is not None
    assert "robust_bias_corrected_pct" not in (
        shadow_day_row(
            {k: v for k, v in alignment.items() if k != "base_quarters"}, [], prior
        )
    )


def test_flex_shadow_block_has_promotion_robust() -> None:
    coord = _flex_coord(_all_regret(3))
    _run_days(coord, 3)
    for flex in (True, False):
        block = learned_mod.flex_shadow_block(coord, flex=flex)
        assert block["promotion_robust"]["reason"] == "collecting_days"
        assert block["applied"] is False


def _q_row(n: int = 96, factor: float = 0.5, idx=None, n_expected: int = 96) -> dict:
    pairs = [[1.0 + 0.01 * i, 0.5] for i in range(n)]
    return {
        "day": "2026-06-01",
        "ratio_factor": factor,
        "n_expected": n_expected,
        "base_quarters": pairs,
        "base_quarter_idx": list(range(n)) if idx is None else idx,
    }


def _hand_sum(row: dict, prices: list) -> float:
    total = 0.0
    for (lp, act), i in zip(row["base_quarters"], row["base_quarter_idx"], strict=True):
        total += (abs(lp - act) - abs(row["ratio_factor"] * lp - act)) * prices[i]
    return round(total, 4)


def test_per_quarter_saving_matches_hand_computation() -> None:
    from custom_components.alpha_ems_manager.ems.forecast import flex_shadow as fs

    row = _q_row()
    prices = [0.1 + 0.002 * i for i in range(96)]
    assert fs.indicative_eur_per_quarter(row, prices) == _hand_sum(row, prices)


def test_per_quarter_saving_gap_uses_index_not_position() -> None:
    from custom_components.alpha_ems_manager.ems.forecast import flex_shadow as fs

    idx = [i for i in range(96) if i not in (0, 1, 2, 3, 4)]
    row = _q_row(n=91, idx=idx)
    prices = [0.1 + 0.002 * i for i in range(96)]
    assert fs.indicative_eur_per_quarter(row, prices) == _hand_sum(row, prices)


@pytest.mark.parametrize("n", [92, 100])
def test_per_quarter_saving_none_on_dst_day(n: int) -> None:
    from custom_components.alpha_ems_manager.ems.forecast import flex_shadow as fs

    assert fs.indicative_eur_per_quarter(_q_row(n=n, n_expected=n), [0.2] * 96) is None


def test_per_quarter_saving_skips_unpriced_and_requires_90_percent() -> None:
    from custom_components.alpha_ems_manager.ems.forecast import flex_shadow as fs

    row = _q_row()
    prices = [0.2] * 96
    for i in range(9):  # 87 priced of 96 = 90.6 %
        prices[i] = None
    expected = _hand_sum(
        {
            **row,
            "base_quarters": row["base_quarters"][9:],
            "base_quarter_idx": list(range(9, 96)),
        },
        prices,
    )
    assert fs.indicative_eur_per_quarter(row, prices) == expected
    prices[9] = float("nan")  # 86 priced = 89.6 %
    assert fs.indicative_eur_per_quarter(row, prices) is None
    assert (
        fs.indicative_eur_per_quarter({**row, "base_quarter_idx": None}, [0.2] * 96)
        is None
    )


def test_block_per_quarter_totals_annualised_and_existing_fields_kept() -> None:
    from custom_components.alpha_ems_manager.ems.forecast import flex_shadow as fs

    def shadow(day: str) -> dict:
        return {
            "day": day,
            "lp_base_kwh": 100.0,
            "ratio_shadow_kwh": 80.0,
            "addback_kwh": 0.0,
            "actual_base_kwh": 70.0,
            "ratio_factor": 0.5,
        }

    rows = [shadow("2026-06-01"), shadow("2026-06-02"), shadow("2026-03-29")]
    days = ["2026-06-01", "2026-06-02", "2026-03-29"]
    align = {
        "2026-06-01": _q_row(),
        "2026-03-29": _q_row(n=92, n_expected=92),
    }
    prices = {"2026-06-01": [0.2] * 96, "2026-03-29": [0.2] * 96}
    base = fs.indicative_eur_block(rows, days, None, dict.fromkeys(days, 0.25))
    out = fs.indicative_eur_block(
        rows, days, None, dict.fromkeys(days, 0.25), prices, align
    )
    by = {d["day"]: d for d in out["days"]}
    one = fs.indicative_eur_per_quarter(align["2026-06-01"], prices["2026-06-01"])
    assert by["2026-06-01"]["saving_eur_per_quarter"] == one
    assert by["2026-06-01"]["quarters_priced"] == 96
    assert by["2026-06-02"]["saving_eur_per_quarter"] is None
    assert by["2026-03-29"]["saving_eur_per_quarter"] is None
    assert out["per_quarter_label"] == "indicative"
    assert out["total_saving_eur_per_quarter"] == one
    assert out["annualised_eur_per_quarter"] == round(one * 365, 2)
    assert out["total_saving_eur_price_based"] == base["total_saving_eur_price_based"]
    for a, b in zip(base["days"], out["days"], strict=True):
        for k in ("saving_eur", "saving_eur_price_based"):
            assert a[k] == b[k]
    none = fs.indicative_eur_block(rows, days, None, {}, {}, {})
    assert none["total_saving_eur_per_quarter"] is None
    assert none["annualised_eur_per_quarter"] is None


def test_flex_shadow_block_reports_per_quarter_and_stays_unapplied() -> None:
    coord = _flex_coord(_all_regret(3))
    _run_days(coord, 3)
    block = learned_mod.flex_shadow_block(coord, flex=True)
    ind = block["promotion"]["indicative_eur"]
    assert block["applied"] is False
    assert ind["per_quarter_label"] == "indicative"
    assert "total_saving_eur_per_quarter" in ind
    assert "annualised_eur_per_quarter" in ind
