"""Write-budget options stay OFF by default; an absent key equals ``false`` (#5628).

Covers ``financial_raise_min_benefit_floor`` and
``release_last_slot_without_night_charge``. Synthetic night rows only. The night
comparison (battery rows, reserve writes) is the regression proof that the
default configuration leaves the executed plan unchanged.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import coordinator as mod
from custom_components.alpha_ems_manager.const import (
    DEFAULT_FINANCIAL_RAISE_MIN_BENEFIT_FLOOR,
    DEFAULT_RELEASE_LAST_SLOT_WITHOUT_NIGHT_CHARGE,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from custom_components.alpha_ems_manager.ems.execution.write_feasibility import (
    AssessConfig,
    PlannedHold,
    assess,
    holds_from_rows,
)
from custom_components.alpha_ems_manager.ems.planner.write_budget import (
    infeasible_steps,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_backup_reserve_startup_path import setup  # noqa: F401
from .test_financial_reserve_replay import (
    _levels,
    _scenario_31_12,
    _wrap_options,
)

FLOOR = "financial_raise_min_benefit_floor"
RELEASE = "release_last_slot_without_night_charge"
START = datetime(2026, 12, 19, 22, 0, tzinfo=UTC)
Q = 900.0
USED = 1  # writes used today: the night then reaches the last slot
T0 = START.timestamp()

# option key -> (DEFAULT constant name read by the builder, SourceConfig field)
_OPTIONS = {
    FLOOR: "DEFAULT_FINANCIAL_RAISE_MIN_BENEFIT_FLOOR",
    RELEASE: "DEFAULT_RELEASE_LAST_SLOT_WITHOUT_NIGHT_CHARGE",
}


def _entry(**options):
    return SimpleNamespace(options=dict(options), data={})


def _night_rows(grid_fed: bool = False):
    """Hand-made night: hold x3, a charge, hold x3, a discharge (a reserve raise).

    The charge is PV-fed by default, so the release option (ON) would change the
    verdict; ``grid_fed=True`` gives the grid-fed night.
    """

    def row(i, action, kw, **extra):
        return {
            "start": (START + timedelta(minutes=15 * i)).isoformat(),
            "action": action,
            "battery_kw": kw,
            **extra,
        }

    return (
        [row(i, "hold", 0.0) for i in range(3)]
        + [
            row(
                3,
                "charge",
                5.0,
                import_kw=6.0 if grid_fed else 0.0,
                house_load_kw=1.0,
                pv_kw=0.0 if grid_fed else 6.0,
            )
        ]
        + [row(i, "hold", 0.0) for i in range(4, 7)]
        + [row(7, "discharge", -3.0)]
    )


def _night_results(release: bool, grid_fed: bool = False):
    """``assess`` and ``infeasible_steps`` of the night under one option value."""
    rows = _night_rows(grid_fed)
    day_end = START + timedelta(hours=24)
    cfg = AssessConfig(now_ts=T0, release_last_slot_without_night_charge=release)
    holds, charges = holds_from_rows(
        rows, START, day_end, 0.5, None, grid_fed_only=release
    )
    return (
        assess(holds, charges, USED, cfg),
        infeasible_steps(rows, START, day_end, 0.5, None, USED, cfg),
    )


def _release_differs_on_night() -> bool:
    """The fixture must be sensitive: ON gives another answer than OFF."""
    return _night_results(True) != _night_results(False)


def _assert_off_behaviour(absent: SourceConfig, explicit_false: SourceConfig) -> None:
    """Shared assertion: both options are False and behave like explicit false."""
    for field in (FLOOR, RELEASE):
        assert getattr(absent, field) is False
        assert getattr(absent, field) == getattr(explicit_false, field)
    from_absent = _night_results(absent.release_last_slot_without_night_charge)
    from_false = _night_results(explicit_false.release_last_slot_without_night_charge)
    assert from_absent == from_false
    assert from_absent == _night_results(False)


def test_defaults_are_false_and_absent_keys_read_false() -> None:
    assert DEFAULT_RELEASE_LAST_SLOT_WITHOUT_NIGHT_CHARGE is False
    assert DEFAULT_FINANCIAL_RAISE_MIN_BENEFIT_FLOOR is False
    cfg = SourceConfig.from_entry(_entry())
    assert cfg.financial_raise_min_benefit_floor is False
    assert cfg.release_last_slot_without_night_charge is False


def test_absent_equals_explicit_false_for_assess_and_infeasible_steps() -> None:
    assert _release_differs_on_night()  # the fixture is not vacuous
    absent = SourceConfig.from_entry(_entry())
    explicit = SourceConfig.from_entry(_entry(**{FLOOR: False, RELEASE: False}))
    _assert_off_behaviour(absent, explicit)
    # AssessConfig: the default equals an explicit False.
    assert AssessConfig() == AssessConfig(release_last_slot_without_night_charge=False)
    hold = PlannedHold(T0, 4 * Q, 0.5, None)
    assert assess([hold], [], 2, AssessConfig(now_ts=T0)) == assess(
        [hold],
        [],
        2,
        AssessConfig(now_ts=T0, release_last_slot_without_night_charge=False),
    )


@pytest.mark.parametrize("grid_fed", [False, True])
def test_default_assess_config_equals_explicit_false_on_the_night(grid_fed) -> None:
    """``AssessConfig()`` and an explicit False agree on both night variants."""
    rows = _night_rows(grid_fed)
    day_end = START + timedelta(hours=24)
    results = []
    for cfg in (
        AssessConfig(now_ts=T0),
        AssessConfig(now_ts=T0, release_last_slot_without_night_charge=False),
    ):
        holds, charges = holds_from_rows(rows, START, day_end, 0.5, None)
        results.append(
            (
                assess(holds, charges, USED, cfg),
                infeasible_steps(rows, START, day_end, 0.5, None, USED, cfg),
            )
        )
    assert results[0] == results[1]


@pytest.mark.parametrize("option", list(_OPTIONS))
def test_flipped_default_is_caught_by_the_assertion_helper(option, monkeypatch) -> None:
    explicit = SourceConfig.from_entry(_entry(**{FLOOR: False, RELEASE: False}))
    monkeypatch.setattr(mod, _OPTIONS[option], True)
    patched = SourceConfig.from_entry(_entry())
    assert getattr(patched, option) is True  # the builder reads the patched name
    with pytest.raises(AssertionError):
        _assert_off_behaviour(patched, explicit)


@pytest.mark.parametrize("floor", [None, False])
async def test_floor_absent_or_false_same_hold_gate_result_for_a_004_raise(
    setup,  # noqa: F811
    monkeypatch,
    floor,
) -> None:
    """A raise worth EUR 0.04 is written (no skip reason), absent and false alike."""
    from .test_financial_reserve_replay import _floor_round

    writer = await _floor_round(
        setup, monkeypatch, floor=floor, benefit=0.04, charge_quarters=()
    )
    assert _levels(setup) == [60]
    assert dict(writer._real.hold_skips_today) == {}


async def _night_run(s, monkeypatch, flags):
    _wrap_options(s, **flags)
    facts = await _scenario_31_12(s, monkeypatch, None)
    slim = {
        q: (f["raised"], f["available"], f["financial_today"], f["skips"])
        for q, f in facts.items()
    }
    return slim, _levels(s)


@pytest.mark.parametrize("which", ["absent", "false"])
async def test_night_scenario_reserve_writes_unchanged_with_both_options_off(
    setup,  # noqa: F811
    monkeypatch,
    which,
) -> None:
    """Reserve writes and counters equal the old run; absent equals false."""
    flags = {} if which == "absent" else {FLOOR: False, RELEASE: False}
    slim, levels = await _night_run(setup, monkeypatch, flags)
    assert levels == [50, 80]
    assert [slim[q][2] for q in (1, 7, 9, 12)] == [1, 1, 2, 2]


@pytest.fixture(autouse=True)
def _small_budget(monkeypatch, request) -> None:
    """Scenarios here spend the pre-D-0607 budget (4 financial, 6 raise)."""
    from tests.legacy_write_budget import pin_legacy_budget

    pin_legacy_budget(monkeypatch, request.module.__name__)
