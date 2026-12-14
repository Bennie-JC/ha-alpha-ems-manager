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
