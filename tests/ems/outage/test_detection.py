"""Tests for the tri-state outage detection sources."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.outage.detection import (
    SourceReading as R,
)
from custom_components.alpha_ems_manager.ems.outage.detection import (
    SourceState as S,
)
from custom_components.alpha_ems_manager.ems.outage.detection import (
    evaluate_phase_voltages,
    evaluate_work_mode,
)


def test_all_phases_good():
    v = evaluate_phase_voltages({"l1": R(230, 5), "l2": R(231, 5)}, 150, 60)
    assert v.state is S.GOOD and v.bad_phases == ()


def test_one_phase_low_is_bad_and_listed():
    v = evaluate_phase_voltages(
        {"l1": R(230, 5), "l2": R(40, 5), "l3": R(230, 5)}, 150, 60
    )
    assert v.state is S.BAD and v.bad_phases == ("l2",)


def test_one_zero_phase_among_good_ones_is_unknown_not_bad():
    v = evaluate_phase_voltages(
        {"l1": R(230, 5), "l2": R(0, 5), "l3": R(230, 5)}, 150, 60
    )
    assert v.state is S.UNKNOWN and v.bad_phases == ()


def test_zero_phase_with_an_unknown_phase_is_unknown():
    v = evaluate_phase_voltages({"l1": R(0, 5), "l2": R(None, 5)}, 150, 60)
    assert v.state is S.UNKNOWN


def test_all_phases_zero_is_bad():
    v = evaluate_phase_voltages({"l1": R(0, 5), "l2": R(0, 5)}, 150, 60)
    assert v.state is S.BAD and v.bad_phases == ("l1", "l2")


@pytest.mark.parametrize(
    "reading",
    [
        R(0, 5, available=False),
        R(0, 999),
        R(0, None),
        R(None, 5),
        R("unavailable", 5),
        R(float("nan"), 5),
    ],
)
def test_unavailable_or_stale_is_unknown_never_bad(reading):
    assert evaluate_phase_voltages({"l1": reading}, 150, 60).state is S.UNKNOWN
    assert evaluate_phase_voltages({}, 150, 60).state is S.UNKNOWN


def test_good_plus_unknown_phase_is_unknown():
    v = evaluate_phase_voltages({"l1": R(230, 5), "l2": R(230, 999)}, 150, 60)
    assert v.state is S.UNKNOWN


def test_unknown_phase_vetoes_a_bad_phase():
    v = evaluate_phase_voltages({"l1": R(10, 5), "l2": R(None, 5)}, 150, 60)
    assert v.state is S.UNKNOWN and v.bad_phases == ()


def test_threshold_and_age_are_parameters():
    r = {"l1": R(200, 30)}
    assert evaluate_phase_voltages(r, 150, 60).state is S.GOOD
    assert evaluate_phase_voltages(r, 210, 60).state is S.BAD
    assert evaluate_phase_voltages(r, 210, 10).state is S.UNKNOWN


def test_work_mode():
    assert evaluate_work_mode(R("Backup", 1), ["backup"]) is S.BAD
    assert evaluate_work_mode(R("normal", 1), ["backup"]) is S.GOOD
    assert evaluate_work_mode(R("backup", 1, available=False), ["backup"]) is S.UNKNOWN
    assert evaluate_work_mode(R("backup", 1000), ["backup"], 60) is S.UNKNOWN
    assert evaluate_work_mode(R("unavailable", 1), ["backup"]) is S.UNKNOWN
    assert evaluate_work_mode(None) is S.UNKNOWN
    assert evaluate_work_mode(R(None, 1)) is S.UNKNOWN


@pytest.mark.parametrize("value", [2, 2.0, "2", "2.0", " 2 "])
def test_numeric_and_text_codes_match_a_configured_list(value):
    assert evaluate_work_mode(R(value, 1), ["backup", 2]) is S.BAD
    assert evaluate_work_mode(R(value, 1), ["backup", "2.0"]) is S.BAD
    assert evaluate_work_mode(R(value, 1), ["backup"]) is S.GOOD


def test_numeric_ups_code_is_not_bad_by_default():
    assert evaluate_work_mode(R(2, 1)) is S.GOOD
    assert evaluate_work_mode(R("2", 1)) is S.GOOD
    assert evaluate_work_mode(R("Backup", 1)) is S.BAD


def test_numeric_ups_code_is_bad_only_when_enabled():
    for value in (2, 2.0, "2"):
        assert evaluate_work_mode(R(value, 1), numeric_ups_code_enabled=True) is S.BAD
    assert evaluate_work_mode(R(3, 1), numeric_ups_code_enabled=True) is S.GOOD


@pytest.mark.parametrize(
    "reading",
    [
        R(True, 1),
        R([2], 1),
        R(float("nan"), 1),
        R("inf", 1),
        R(2, 1, available=False),
        R(2, 1000),
        R(2, None),
        R(None, 1),
    ],
)
def test_unusable_work_mode_is_unknown_even_when_enabled(reading):
    assert evaluate_work_mode(reading, ["2"], 60, True) is S.UNKNOWN


def test_ups_work_mode_is_bad_with_the_default_list():
    assert evaluate_work_mode(R("ups", 1)) is S.BAD
    assert evaluate_work_mode(R("UPS Mode", 1)) is S.BAD
    assert evaluate_work_mode(R("ups", 1), ["backup"]) is S.GOOD
