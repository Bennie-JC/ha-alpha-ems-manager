"""Per-day load forecast alignment: LP load vs realised base load (synthetic)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.const import CONF_DEVICE_ROLES
from custom_components.alpha_ems_manager.ems_history import ALIGNMENT_BUFFER_CAP
from custom_components.alpha_ems_manager.ems_runtime import learned as learned_mod
from tests.test_ems_load_base_basis import _role_days
from tests.test_ems_load_wiring import _coord, _run, _trained_state
from tests.test_ems_shadow_runner import _view

TZ = ZoneInfo("Europe/Amsterdam")
DAY = date(2027, 1, 5)
FLEX = {CONF_DEVICE_ROLES: {"b": "boiler"}}
ROLE = {"boiler": 0.1}


def _midnight(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time(), tzinfo=TZ).astimezone(UTC)


def _prepared(flex: bool):
    coord = _coord(_trained_state())
    coord.entry = SimpleNamespace(data={}, options=FLEX if flex else {})
    if flex:
        coord.store.learned_days.return_value = _role_days(ROLE)
    coord._ems_issued_load = {}
    coord._ems_issued_champion = {}
    return coord


def _refresh(coord):
    _run(coord, _view())


def _teach_day(coord, day, quarters=96, actual=0.3, skip=()):
    start = _midnight(day)
    for i in range(quarters):
        if i in skip:
            continue
        key = start + timedelta(minutes=15 * i)
        coord._ems_issued_load[key] = 0.2
        coord._ems_issued_champion[key] = 0.25
        result = SimpleNamespace(start_utc=key, energy_kwh=actual + 0.1)
        learned_mod.teach_load(coord, result, None, False, TZ, ROLE)


def _close(coord, day):
    """The first quarter of the next day closes ``day``."""
    _teach_day(coord, day + timedelta(days=1), quarters=1)


@pytest.mark.parametrize("flex", [True, False])
def test_closed_day_gives_a_row_for_flex_and_non_flex(flex) -> None:
    coord = _prepared(flex)
    _refresh(coord)
    _teach_day(coord, DAY)
    _close(coord, DAY)
    (row,) = learned_mod.load_alignment_rows(coord)
    assert row["day"] == DAY.isoformat()
    assert row["n_quarters"] == 96
    assert row["actual_base_kwh"] == pytest.approx(96 * (0.3 if flex else 0.4))
    assert row["champion_kwh"] == pytest.approx(96 * 0.25)
    lp, addback = row["lp_load_kwh"], row["addback_kwh"]
    assert row["bias_pct"] == pytest.approx(
        100 * (lp - row["actual_base_kwh"]) / row["actual_base_kwh"], abs=0.01
    )
    assert row["lp_over_actual_plus_addback"] == pytest.approx(
        lp / (row["actual_base_kwh"] + addback), abs=1e-3
    )
    assert row["basis"] == ("base:boiler" if flex else "total")
    if flex:
        assert addback == pytest.approx(96 * 0.1)
    else:
        assert addback == 0.0


def test_actual_is_the_base_energy_without_the_role() -> None:
    coord = _prepared(True)
    _refresh(coord)
    _teach_day(coord, DAY, actual=0.5)  # total 0.6 minus the boiler 0.1
    _close(coord, DAY)
    (row,) = learned_mod.load_alignment_rows(coord)
    assert row["actual_base_kwh"] == pytest.approx(96 * 0.5)


def test_day_below_the_coverage_threshold_is_skipped_never_zero_filled() -> None:
    coord = _prepared(True)
    _refresh(coord)
    _teach_day(coord, DAY, skip=range(9))  # 87 of 96 quarters
    _close(coord, DAY)
    assert learned_mod.load_alignment_rows(coord) == []


def test_full_day_row_is_not_partial() -> None:
    coord = _prepared(False)
    _refresh(coord)
    _teach_day(coord, DAY)
    _close(coord, DAY)
    (row,) = learned_mod.load_alignment_rows(coord)
    assert (row["n_quarters"], row["n_expected"]) == (96, 96)
    assert row["coverage"] == 1.0 and row["partial"] is False


def test_restart_gap_gives_a_partial_row_over_the_same_quarters() -> None:
    store = _Store()
    coord = _prepared(False)
    coord.runtime_store = store
    _refresh(coord)
    _teach_day(coord, DAY, quarters=40)
    restarted = _prepared(False)
    restarted.runtime_store = store
    restarted._ems_issued_champion = coord._ems_issued_champion
    _teach_day(restarted, DAY, skip=range(40, 46))  # 6 quarters never observed
    _close(restarted, DAY)
    (row,) = learned_mod.load_alignment_rows(restarted)
    assert row["n_quarters"] == 90 and row["partial"] is True
    assert row["coverage"] == pytest.approx(90 / 96, abs=1e-4)
    assert row["actual_base_kwh"] == pytest.approx(90 * 0.4, abs=1e-3)


def test_one_sided_quarters_are_ignored_on_both_sides() -> None:
    coord = _prepared(False)
    start = _midnight(DAY)
    # LP lacks quarters 0-1; actual lacks quarters 2-3: 92 are shared.
    lp = SimpleNamespace(
        start=start + timedelta(minutes=30), step_minutes=15, p50=tuple([0.2] * 94)
    )
    learned_mod.record_alignment_series(coord, lp, lp, "total", TZ)
    _teach_day(coord, DAY, skip=(2, 3))
    _close(coord, DAY)
    (row,) = learned_mod.load_alignment_rows(coord)
    assert row["n_quarters"] == 92
    assert row["lp_load_kwh"] == pytest.approx(92 * 0.2, abs=1e-3)
    assert row["actual_base_kwh"] == pytest.approx(92 * 0.4, abs=1e-3)
    assert row["champion_kwh"] == pytest.approx(92 * 0.25, abs=1e-3)


def test_legacy_accumulator_without_a_quarter_map_stays_strict() -> None:
    coord = _prepared(False)
    _refresh(coord)
    _teach_day(coord, DAY, quarters=1)
    acc = coord.load_alignment["acc"]
    del acc["quarters"]  # as stored before this change
    _teach_day(coord, DAY, skip=(0,))
    assert "quarters" not in coord.load_alignment["acc"]
    _close(coord, DAY)
    (row,) = learned_mod.load_alignment_rows(coord)
    assert row["n_quarters"] == 96 and row["partial"] is False
    coord = _prepared(False)
    _refresh(coord)
    _teach_day(coord, DAY, quarters=1)
    del coord.load_alignment["acc"]["quarters"]
    _teach_day(coord, DAY, skip=(0, 5))
    _close(coord, DAY)
    assert learned_mod.load_alignment_rows(coord) == []


def test_malformed_quarter_map_resets_only_the_accumulator() -> None:
    coord = _prepared(False)
    _refresh(coord)
    _teach_day(coord, DAY, quarters=10)
    coord.load_alignment["acc"]["quarters"] = "broken"
    _teach_day(coord, DAY, skip=range(10))
    _close(coord, DAY)
    assert learned_mod.load_alignment_rows(coord) == []
    assert coord.load_alignment["basis"] == "total"


def test_missing_lp_source_skips_the_day() -> None:
    coord = _prepared(True)  # no refresh: no LP quarters were buffered
    _teach_day(coord, DAY)
    _close(coord, DAY)
    assert learned_mod.load_alignment_rows(coord) == []


def test_first_write_wins_in_the_buffer() -> None:
    coord = _prepared(True)
    _refresh(coord)
    before = {k: list(v) for k, v in coord.load_alignment["buffer"].items()}
    coord.store.learned_days.return_value = _role_days({"boiler": 0.9})
    _refresh(coord)
    assert coord.load_alignment["buffer"] == before


def test_buffer_is_capped() -> None:
    coord = _prepared(False)
    series = SimpleNamespace(
        start=_midnight(DAY), step_minutes=15, p50=tuple([0.2] * 300)
    )
    learned_mod.record_alignment_series(coord, series, series, "total", TZ)
    assert len(coord.load_alignment["buffer"]) == ALIGNMENT_BUFFER_CAP


def test_only_the_newest_seven_rows_are_kept() -> None:
    coord = _prepared(False)
    _refresh(coord)
    for n in range(9):
        day = DAY + timedelta(days=n)
        series = SimpleNamespace(
            start=_midnight(day), step_minutes=15, p50=tuple([0.2] * 96)
        )
        learned_mod.record_alignment_series(coord, series, series, "total", TZ)
        _teach_day(coord, day)
    rows = learned_mod.load_alignment_rows(coord)
    assert len(rows) == 7
    assert rows[-1]["day"] == (DAY + timedelta(days=7)).isoformat()


@pytest.mark.parametrize(
    ("day", "count"), [(date(2027, 3, 28), 92), (date(2027, 10, 31), 100)]
)
def test_dst_days_need_their_own_quarter_count(day, count) -> None:
    coord = _prepared(False)
    series = SimpleNamespace(
        start=_midnight(day), step_minutes=15, p50=tuple([0.2] * count)
    )
    learned_mod.record_alignment_series(coord, series, series, "total", TZ)
    _teach_day(coord, day, quarters=count)
    _close(coord, day)
    (row,) = learned_mod.load_alignment_rows(coord)
    assert row["n_quarters"] == count
    assert row["n_expected"] == count and row["partial"] is False
    # The threshold scales with the day length (88/96 of it, rounded up).
    need = {92: 85, 100: 92}[count]
    for n, expected in ((need - 1, False), (need, True)):
        coord = _prepared(False)
        learned_mod.record_alignment_series(coord, series, series, "total", TZ)
        _teach_day(coord, day, quarters=n)
        _close(coord, day)
        assert bool(learned_mod.load_alignment_rows(coord)) is expected


class _Store:
    def __init__(self):
        self.doc = {}

    def get(self, key):
        import copy

        return copy.deepcopy(self.doc.get(key))

    def set_section(self, key, value):
        import copy

        self.doc[key] = copy.deepcopy(value)
        return True


def test_state_survives_a_restart() -> None:
    store = _Store()
    coord = _prepared(False)
    coord.runtime_store = store
    _refresh(coord)
    _teach_day(coord, DAY, quarters=50)
    restarted = _prepared(False)
    restarted.runtime_store = store
    restarted._ems_issued_champion = coord._ems_issued_champion
    _teach_day(restarted, DAY)  # re-seen quarters are not counted twice
    _close(restarted, DAY)
    (row,) = learned_mod.load_alignment_rows(restarted)
    assert row["n_quarters"] == 96


def test_a_basis_change_clears_everything() -> None:
    coord = _prepared(False)
    _refresh(coord)
    _teach_day(coord, DAY)
    _close(coord, DAY)
    assert learned_mod.load_alignment_rows(coord)
    coord.entry = SimpleNamespace(data={}, options=FLEX)
    _teach_day(coord, DAY + timedelta(days=1), quarters=2)
    state = coord.load_alignment
    assert state["basis"] == "base:boiler"
    assert state["rows"] == [] and state["buffer"] == {}
    assert state["acc"]["n"] == 2 or state["acc"]["n"] == 1


def test_the_lp_series_is_unchanged_by_the_recording(monkeypatch) -> None:
    from custom_components.alpha_ems_manager import ems_runner

    coord = _prepared(True)
    with_record = _run(coord, _view()).load_forecast.p50
    monkeypatch.setattr(learned_mod, "record_alignment_series", lambda *a, **k: None)
    other = _prepared(True)
    assert ems_runner  # runner imports the helper lazily, so the patch applies
    assert _run(other, _view()).load_forecast.p50 == with_record


def _three_closed_days(flex: bool = True):
    from custom_components.alpha_ems_manager.ems_runner import _record_alignment

    coord = _prepared(flex)
    _refresh(coord)
    for n in range(3):
        day = DAY + timedelta(days=n)
        lp = SimpleNamespace(
            start=_midnight(day), step_minutes=15, p50=tuple([0.2] * 96)
        )
        base = SimpleNamespace(start=lp.start, step_minutes=15, p50=tuple([0.1] * 96))
        _record_alignment(coord, base, lp, frozenset({"boiler"}), TZ)
        _teach_day(coord, day)
    _close(coord, DAY + timedelta(days=2))
    return coord


def test_double_count_verdict_from_rows_the_recording_produced() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
        double_count_verdict,
    )

    coord = _three_closed_days()
    rows = learned_mod.load_alignment_rows(coord)
    assert len(rows) == 3
    ratios = sorted(r["lp_over_actual_plus_addback"] for r in rows)
    out = double_count_verdict(rows)
    assert out["days_valid"] == 3 and out["days_requested"] == 3
    assert out["ratio_median"] == pytest.approx(ratios[1], abs=1e-3)
    assert out["verdict"] in {"consistent", "suspect"}
    assert double_count_verdict(rows[:2])["verdict"] == "unknown"


def test_lp_series_unchanged_by_the_double_count_field(monkeypatch) -> None:
    from custom_components.alpha_ems_manager.ems.forecast import load_metric

    coord = _prepared(True)
    view = _view()
    plain = _run(coord, view).load_forecast.p50
    factor = getattr(coord, "applied_factor", None)
    monkeypatch.setattr(
        load_metric,
        "double_count_verdict",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not be used")),
    )
    other = _prepared(True)
    assert _run(other, _view()).load_forecast.p50 == plain
    assert getattr(other, "applied_factor", None) == factor


def test_three_partial_days_give_a_verdict() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
        double_count_verdict,
    )

    coord = _prepared(False)
    for n in range(3):
        day = DAY + timedelta(days=n)
        lp = SimpleNamespace(
            start=_midnight(day), step_minutes=15, p50=tuple([0.3] * 96)
        )
        learned_mod.record_alignment_series(coord, lp, lp, "total", TZ)
        _teach_day(coord, day, skip=range(10, 10 + 2 * n))
    _close(coord, DAY + timedelta(days=2))
    rows = learned_mod.load_alignment_rows(coord)
    assert [r["partial"] for r in rows] == [False, True, True]
    assert double_count_verdict(rows[:2])["verdict"] == "unknown"
    assert double_count_verdict(rows)["verdict"] in {"consistent", "suspect"}


# --- shadow base-native series (diagnostics only) ---------------------------


def _issue_day(coord, day, quarters=96):
    start = _midnight(day)
    issued = {start + timedelta(minutes=15 * i): 0.2 for i in range(quarters)}
    learned_mod.record_issued_champion(coord, issued, TZ)
    return issued


def test_shadow_series_is_recorded_first_write_wins_and_survives_restart() -> None:
    store = _Store()
    coord = _prepared(True)
    coord.runtime_store = store
    _refresh(coord)
    issued = _issue_day(coord, DAY)
    shadow = learned_mod.restore_load_alignment(coord)["shadow_base_native"]
    assert len(shadow) == 96
    assert all(v == pytest.approx(0.1) for v in shadow.values())  # legacy - boiler
    first = next(iter(issued))
    learned_mod.record_issued_champion(coord, {first: 9.0}, TZ)
    assert shadow[first.isoformat()] == pytest.approx(0.1)  # never overwritten
    restarted = _prepared(True)
    restarted.runtime_store = store
    kept = learned_mod.restore_load_alignment(restarted)["shadow_base_native"]
    assert kept == shadow


def test_shadow_value_is_floored_at_zero_and_skips_none() -> None:
    coord = _prepared(True)
    _refresh(coord)
    start = _midnight(DAY)
    learned_mod.record_issued_champion(
        coord, {start: 0.05, start + timedelta(minutes=15): None}, TZ
    )
    shadow = learned_mod.restore_load_alignment(coord)["shadow_base_native"]
    assert shadow == {start.isoformat(): 0.0}


def test_no_flexible_roles_records_no_shadow() -> None:
    coord = _prepared(False)
    _refresh(coord)
    _issue_day(coord, DAY)
    left = learned_mod.restore_load_alignment(coord)["shadow_base_native"]
    assert all(k >= _midnight(DAY + timedelta(days=1)).isoformat() for k in left)


def test_row_without_shadow_value_has_none_and_old_state_restores() -> None:
    store = _Store()
    coord = _prepared(True)
    coord.runtime_store = store
    _refresh(coord)
    _teach_day(coord, DAY)
    _close(coord, DAY)
    del store.doc["load_alignment"]["shadow_base_native"]  # state from before
    restarted = _prepared(True)
    restarted.runtime_store = store
    state = learned_mod.restore_load_alignment(restarted)
    assert state["shadow_base_native"] == {}
    (row,) = learned_mod.load_alignment_rows(restarted)
    assert row["shadow_base_native_kwh"] is None
    assert row["shadow_bias_pct"] is None


def test_shadow_failure_is_logged_and_the_champion_is_still_recorded(
    caplog, monkeypatch
) -> None:
    coord = _prepared(True)
    _refresh(coord)

    def boom(*_a, **_k):
        raise RuntimeError("no role mean")

    monkeypatch.setattr(learned_mod, "role_quarter_means", boom)
    start = _midnight(DAY)
    with caplog.at_level("WARNING"):
        learned_mod.record_issued_champion(coord, {start: 0.2}, TZ)
    assert "shadow base-native load not recorded" in caplog.text
    assert start in coord._ems_issued_champion


def test_shadow_recording_leaves_champion_and_plan_input_unchanged() -> None:
    with_shadow = _prepared(True)
    without = _prepared(True)
    _refresh(with_shadow)
    _refresh(without)
    start = _midnight(DAY)
    issued = {start + timedelta(minutes=15 * i): 0.2 for i in range(8)}
    learned_mod.record_issued_champion(with_shadow, issued, TZ)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(learned_mod, "_record_shadow_base_native", lambda *a, **k: None)
        learned_mod.record_issued_champion(without, issued, TZ)
    assert with_shadow._ems_issued_champion == without._ems_issued_champion
    assert with_shadow._ems_issued_load == without._ems_issued_load


def _rejections(coord) -> list[dict]:
    return learned_mod.load_alignment_rejections(coord)


def test_day_without_enough_realised_quarters_records_no_actual() -> None:
    coord = _prepared(True)
    _refresh(coord)
    _teach_day(coord, DAY, skip=range(9))
    _close(coord, DAY)
    (item,) = _rejections(coord)
    assert (item["day"], item["reason"]) == (DAY.isoformat(), "no_actual")
    assert item["quarters_overlap"] == 87
    assert learned_mod.restore_load_alignment(coord)["rejected_days"] == _rejections(
        coord
    )


def test_day_without_lp_quarters_records_no_plan() -> None:
    coord = _prepared(True)  # no refresh: nothing in the alignment buffer
    _teach_day(coord, DAY)
    _close(coord, DAY)
    (item,) = _rejections(coord)
    assert (item["day"], item["reason"]) == (DAY.isoformat(), "no_plan")
    assert item["quarters_planned"] == 0
    assert item["quarters_overlap"] == 0
    assert item["n_expected"] == 96


def _zero_actual_state(coord, skipped: bool):
    start = _midnight(DAY)
    keys = [(start + timedelta(minutes=15 * i)).isoformat() for i in range(96)]
    state = learned_mod.restore_load_alignment(coord)
    state.update(basis="total", buffer={k: [0.0, 0.0] for k in keys})
    if skipped:
        state[learned_mod.ADDBACK_SKIPPED_KEY] = {keys[0]: 0.1}
    acc = {"day": DAY.isoformat(), "actual_kwh": 0.0, "n": 96, "quarters": {}}
    acc["quarters"] = dict.fromkeys(keys, 0.0)
    return state, acc


@pytest.mark.parametrize(
    ("skipped", "reason"),
    [(True, "immature_addback"), (False, "non_positive_denominator")],
)
def test_day_with_no_positive_denominator_records_its_reason(skipped, reason) -> None:
    coord = _prepared(False)
    state, acc = _zero_actual_state(coord, skipped)
    row = learned_mod._alignment_row(coord, state, acc, TZ)
    assert row["lp_over_actual_plus_addback"] is None
    assert _rejections(coord) == [{"day": DAY.isoformat(), "reason": reason}]


def test_rejected_days_are_capped_and_old_state_restores_without_the_key() -> None:
    coord = _prepared(False)
    state = learned_mod.restore_load_alignment(coord)
    for n in range(learned_mod.ALIGNMENT_ROWS + 3):
        learned_mod._reject_day(state, DAY + timedelta(days=n), "no_plan")
    assert len(_rejections(coord)) == learned_mod.ALIGNMENT_ROWS

    store = _Store()
    store.set_section(
        learned_mod.ALIGNMENT_KEY,
        {"basis": "total", "acc": None, "buffer": {}, "rows": []},
    )
    old = _prepared(False)
    old.runtime_store = store
    assert _rejections(old) == []
    assert learned_mod.restore_load_alignment(old)["rejected_days"] == []


def test_double_count_diagnostics_are_read_only_by_diagnostics_and_metric() -> None:
    from pathlib import Path

    root = Path(learned_mod.__file__).parents[1]
    readers = {
        p.relative_to(root).as_posix()
        for p in root.rglob("*.py")
        if "provisional_verdict" in p.read_text()
        or "load_double_count_check" in p.read_text()
        or "double_count_verdict" in p.read_text()
    }
    # The two ems_runtime modules are diagnostics-only: the role back-fill
    # overlay and the tolerant shadow block feed the verdict into diagnostics.
    assert readers == {
        "diagnostics.py",
        "ems/forecast/load_metric.py",
        "ems_runtime/load_models.py",
        "ems_runtime/role_backfill_overlay.py",
    }


def _skip_quarters(coord, indices) -> None:
    start = _midnight(DAY)
    learned_mod.record_addback_skipped(
        coord,
        {
            (start + timedelta(minutes=15 * i)).astimezone(UTC).isoformat(): 0.1
            for i in indices
        },
    )


def test_attribution_splits_immature_and_mature_quarters() -> None:
    coord = _prepared(True)
    _refresh(coord)
    _skip_quarters(coord, (3, 10, 40, 70))
    _teach_day(coord, DAY)
    _close(coord, DAY)
    (row,) = learned_mod.load_alignment_rows(coord)
    att = row["attribution"]
    assert att["immature"]["n_quarters"] == 4
    assert att["mature"]["n_quarters"] == 92
    for part in att.values():
        assert part["actual_base_kwh"] == pytest.approx(part["n_quarters"] * 0.3)
    lp_base = row["lp_load_kwh"] - row["addback_kwh"]
    assert att["immature"]["lp_base_kwh"] + att["mature"]["lp_base_kwh"] == (
        pytest.approx(lp_base, abs=1e-3)
    )
    assert att["immature"]["actual_base_kwh"] + att["mature"]["actual_base_kwh"] == (
        pytest.approx(row["actual_base_kwh"], abs=1e-3)
    )
    per_quarter = lp_base / 96
    assert att["immature"]["lp_base_kwh"] == pytest.approx(4 * per_quarter, abs=1e-3)


def test_attribution_counts_only_quarters_of_the_row() -> None:
    """Skipped quarters of other days or dropped one-sided quarters do not count."""
    coord = _prepared(True)
    _refresh(coord)
    _skip_quarters(coord, (0, 2, 4, 6, 100, 150))  # 100 and 150 fall on the next day
    _teach_day(coord, DAY)
    _close(coord, DAY)
    (row,) = learned_mod.load_alignment_rows(coord)
    assert row["attribution"]["immature"]["n_quarters"] == 4
    assert row["attribution"]["mature"]["n_quarters"] == 92
    assert row["n_quarters"] == 96


def test_attribution_without_skipped_quarters_is_all_mature() -> None:
    coord = _prepared(False)
    _refresh(coord)
    _teach_day(coord, DAY)
    _close(coord, DAY)
    (row,) = learned_mod.load_alignment_rows(coord)
    assert row["attribution"]["immature"]["n_quarters"] == 0
    assert row["attribution"]["immature"]["lp_base_kwh"] == 0
    assert row["attribution"]["mature"]["n_quarters"] == 96


def _idx_row(day: date, skip: set[int] = frozenset()) -> dict:
    coord = _coord(None)
    state = learned_mod._alignment_for_basis(coord, "native")
    start = datetime.combine(day, datetime.min.time(), tzinfo=TZ).astimezone(UTC)
    full = learned_mod._full_day_quarters(day, TZ)
    quarters = {}
    for i in range(full):
        if i in skip:
            continue
        key = (start + timedelta(minutes=15 * i)).isoformat()
        state["buffer"][key] = [0.2, 0.05]
        quarters[key] = 0.1
    acc = {"day": day.isoformat(), "n": len(quarters), "quarters": quarters}
    row = learned_mod._alignment_row(coord, state, acc, TZ)
    assert row is not None
    return row


@pytest.mark.parametrize(
    ("day", "full"),
    [(date(2026, 3, 29), 92), (date(2026, 10, 25), 100), (date(2026, 6, 1), 96)],
)
def test_base_quarter_idx_is_local_day_index(day: date, full: int) -> None:
    row = _idx_row(day)
    assert row["n_expected"] == full
    assert row["base_quarter_idx"] == list(range(full))
    assert len(row["base_quarter_idx"]) == len(row["base_quarters"])


def test_base_quarter_idx_keeps_gaps() -> None:
    row = _idx_row(date(2026, 6, 1), skip={0, 10, 11})
    idx = row["base_quarter_idx"]
    assert 0 not in idx and 10 not in idx and 11 not in idx
    assert idx == [i for i in range(96) if i not in {0, 10, 11}]
    assert len(idx) == len(row["base_quarters"])


def test_champion_matches_actual_base_when_legacy_is_base_plus_role_means() -> None:
    """AC-5: legacy = base + exact boiler mean -> champion ~ actual_base."""
    coord = _prepared(True)
    _refresh(coord)
    start = _midnight(DAY)
    issued = {start + timedelta(minutes=15 * i): 0.4 for i in range(96)}  # 0.3 + 0.1
    with pytest.MonkeyPatch.context() as mp:
        # isolate the basis from the learner's bucket scaling
        mp.setattr(
            learned_mod.BiasCorrectedLoadForecaster,
            "correction_for",
            lambda self, when: 1.0,
        )
        learned_mod.record_issued_champion(coord, issued, TZ)
    for key, value in issued.items():
        coord._ems_issued_load[key] = value
        result = SimpleNamespace(start_utc=key, energy_kwh=0.4)
        learned_mod.teach_load(coord, result, None, False, TZ, ROLE)
    _close(coord, DAY)
    (row,) = learned_mod.load_alignment_rows(coord)
    assert row["actual_base_kwh"] == pytest.approx(96 * 0.3)
    assert abs(row["champion_kwh"] - row["actual_base_kwh"]) <= (
        0.02 * row["actual_base_kwh"]
    )


# --- tolerate_role_gaps lowers the alignment coverage bound -----------------


def _tolerant(coord, on: bool):
    coord.config.tolerate_role_gaps = on
    return coord


def _record(coord, day, count=96):
    series = SimpleNamespace(
        start=_midnight(day), step_minutes=15, p50=tuple([0.2] * count)
    )
    learned_mod.record_alignment_series(coord, series, series, "total", TZ)


def _gap_day(on: bool, quarters: int = 96, day: date = DAY):
    coord = _tolerant(_prepared(False), on)
    _record(coord, day)
    _teach_day(coord, day, skip=range(96 - quarters))
    _close(coord, day)
    return coord


def _reasons(coord):
    state = learned_mod.restore_load_alignment(coord)
    return [r["reason"] for r in state[learned_mod.REJECTED_DAYS_KEY]]


def test_rejected_day_records_overlap_and_threshold() -> None:
    coord = _gap_day(True, 71)
    item = learned_mod.load_alignment_rejections(coord)[-1]
    assert item["reason"] == "no_actual"
    assert item["quarters_planned"] == 96
    assert item["quarters_actual"] == 71
    assert item["quarters_overlap"] == 71
    assert item["needed"] == 72
    assert item["n_expected"] == 96


def test_restore_keeps_old_items_and_drops_junk_detail() -> None:
    store = _Store()
    store.set_section(
        learned_mod.ALIGNMENT_KEY,
        {
            "basis": "total",
            "acc": None,
            "buffer": {},
            "rows": [],
            learned_mod.REJECTED_DAYS_KEY: [
                {"day": "2027-01-01", "reason": "no_plan"},
                {
                    "day": "2027-01-02",
                    "reason": "no_actual",
                    "quarters_overlap": "71",
                    "needed": True,
                    "n_expected": 96,
                    "quarters_actual": None,
                    "other": 1,
                },
            ],
        },
    )
    coord = _prepared(True)
    coord.runtime_store = store
    old, new = learned_mod.restore_load_alignment(coord)[learned_mod.REJECTED_DAYS_KEY]
    assert old == {"day": "2027-01-01", "reason": "no_plan"}
    assert new == {
        "day": "2027-01-02",
        "reason": "no_actual",
        "n_expected": 96,
        "quarters_actual": None,
    }


def test_80_quarter_day_is_rejected_with_the_option_off() -> None:
    coord = _gap_day(False, 80)
    assert learned_mod.load_alignment_rows(coord) == []
    assert _reasons(coord) == ["no_actual"]


def test_80_quarter_day_gives_a_row_with_the_option_on() -> None:
    coord = _gap_day(True, 80)
    (row,) = learned_mod.load_alignment_rows(coord)
    assert row["n_quarters"] == 80


def test_day_below_the_tolerant_threshold_is_still_rejected() -> None:
    coord = _gap_day(True, 71)
    assert learned_mod.load_alignment_rows(coord) == []
    assert _reasons(coord) == ["no_actual"]


@pytest.mark.parametrize(
    ("day", "count"),
    [(DAY, 96), (date(2027, 3, 28), 92), (date(2027, 10, 31), 100)],
)
def test_full_and_dst_days_give_the_same_row_on_and_off(day, count) -> None:
    rows = []
    for on in (False, True):
        coord = _tolerant(_prepared(False), on)
        _record(coord, day, count)
        _teach_day(coord, day, quarters=count)
        _close(coord, day)
        rows.append(learned_mod.load_alignment_rows(coord))
    assert len(rows[0]) == 1
    assert rows[0] == rows[1]


def test_switching_the_option_on_keeps_seeded_state() -> None:
    import copy

    coord = _gap_day(False, 80)  # one rejection, no rows
    _teach_day(coord, DAY + timedelta(days=1), quarters=50)  # open accumulator
    before = copy.deepcopy(coord.ems_learned.load)
    _tolerant(coord, True)
    assert coord.ems_learned.load == before
    assert learned_mod.load_alignment_rows(coord) == []
    assert coord.ems_learned.load == before


def _three_gap_days(on: bool):
    coord = _tolerant(_prepared(False), on)
    for n in range(3):
        day = DAY + timedelta(days=n)
        _record(coord, day)
        _teach_day(coord, day, skip=range(16))  # 80 quarters
    _close(coord, DAY + timedelta(days=2))
    return coord


@pytest.mark.parametrize(("on", "valid"), [(True, 3), (False, 0)])
def test_three_80_quarter_days_reach_the_double_count_verdict(on, valid) -> None:
    from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
        double_count_verdict,
    )

    rows = learned_mod.load_alignment_rows(_three_gap_days(on))
    out = double_count_verdict(rows)
    assert out["days_valid"] == valid
    assert (out["verdict"] == "unknown") is (valid == 0)
