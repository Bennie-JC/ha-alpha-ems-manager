"""The accumulator knows when a first day is in progress (synthetic data)."""

from custom_components.alpha_ems_manager.net_return import NetReturnAccumulator


def test_fresh_accumulator_has_no_started_day():
    assert NetReturnAccumulator().first_day_in_progress is False


def test_started_day_without_a_sealed_day_is_in_progress():
    acc = NetReturnAccumulator()
    acc._day = "2030-01-10"
    assert acc.first_day_in_progress is True
    acc._sealed_days = [object()]
    assert acc.first_day_in_progress is False


# --- reason choice once learned history exists (#2151) ---------------------

from datetime import date  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from custom_components.alpha_ems_manager import sensor_provider  # noqa: E402
from custom_components.alpha_ems_manager.coordinator import (  # noqa: E402
    AlphaEmsCoordinator,
)
from custom_components.alpha_ems_manager.data_provider.reasons import (  # noqa: E402
    REASON_FIRST_DAY_IN_PROGRESS,
    REASON_NO_DAY_DATA,
)
from tests.test_storage_reader import _coord_for, _record  # noqa: E402

NO_HISTORY = "no_finalised_days"
FINAL = {"at": "2027-01-02T00:00:00+00:00", "bv": "b1", "v": 0.5}


def _fake(records, *, started=True):
    base = _coord_for(records)
    acc = NetReturnAccumulator()
    if started:
        acc._day = "2030-01-10"
    base.ems_shadow = SimpleNamespace(net_return=acc)
    base.insight = SimpleNamespace(net_today=None)
    base.entry = SimpleNamespace(options={})
    return base


def _with_final():
    record = _record(date(2030, 1, 9))
    record.final_benefit = dict(FINAL)
    return record


def _lp_reason(coord):
    return AlphaEmsCoordinator._lp_empty_reason(coord, False)


def test_fresh_install_still_reports_first_day_everywhere():
    coord = _fake([_record(date(2030, 1, 9))])  # record without a final benefit
    coord.ems_shadow.net_return.snapshot_fields = lambda: {"net_today": object()}
    assert not sensor_provider.learned_history_exists(coord)
    assert _lp_reason(coord) == REASON_FIRST_DAY_IN_PROGRESS
    assert sensor_provider._no_sealed_day_reason(coord) == (
        REASON_FIRST_DAY_IN_PROGRESS
    )
    for key in sensor_provider.NET_RETURN_KEYS:
        assert sensor_provider._ledger_reason(coord, key) == (
            REASON_FIRST_DAY_IN_PROGRESS
        )


def test_learned_history_replaces_first_day_on_the_lp_path():
    coord = _fake([_with_final()])
    assert sensor_provider.learned_history_exists(coord)
    assert _lp_reason(coord) == NO_HISTORY


def test_learned_history_replaces_first_day_on_the_measured_path():
    coord = _fake([_with_final()])
    coord.ems_shadow.net_return.snapshot_fields = lambda: {"net_today": object()}
    assert sensor_provider._no_sealed_day_reason(coord) == REASON_NO_DAY_DATA
    for key in sensor_provider.NET_RETURN_KEYS:
        assert sensor_provider._ledger_reason(coord, key) == REASON_NO_DAY_DATA


def test_learned_history_exists_is_false_when_the_store_read_raises():
    assert sensor_provider.learned_history_exists(SimpleNamespace()) is False
