"""Regression and interplay replay 26-28 Dec for ``execution_single_authority`` (#4821).

D-0513 conditions 3 and 4: the candidate (single authority ON together with
``deadman_review_after_stop_guard`` and ``serialize_control_writes``, all set
explicitly) is compared with the beta.113 equivalent (all three OFF) on one
synthetic scenario per day. Every option is set explicitly, so the result does
not depend on any code default.

Data note (no household data is committed): the 28-12 diagnostics snapshot holds
per-quarter history only from 27-12 19:45Z, and per-day aggregates (planned and
executed charge) for 26-12 and 27-12 but no plan sequences or plan revisions for
26-12 or 27-12. A replay of the real plan switching of those days is therefore
"not testable: data missing"; the scenarios below are synthetic and generic.
Only the day-label, the grid limit of 14 kW (issue #4821 AC-4) and the
publication shapes of the 18:30 case (admitted_plan rows ``not_executable:
lp_other_intent``) come from the issue text.
"""

# ruff: noqa: C408, F811

from __future__ import annotations

import itertools
from dataclasses import replace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_device import DISPATCH_POWER
from custom_components.alpha_ems_manager.discharge_cutoff_read import (
    read_discharge_cutoff_percent,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import live_surface  # noqa: F401
from .test_execution_single_plan_authority import pub, refresh, setup, t, tick
from .test_single_plan_authority_wiring import _a, _b, _c

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

GRID_LIMIT_KW = 14.0  # issue #4821 AC-4: configured grid limit of the fixture
NIGHT_CHARGE_TOLERANCE_KWH = 0.1  # issue #4821 AC-1

BASELINE = dict(
    execution_single_authority=False,
    deadman_review_after_stop_guard=False,
    serialize_control_writes=False,
)
CANDIDATE = dict(
    execution_single_authority=True,
    deadman_review_after_stop_guard=True,
    serialize_control_writes=True,
)


def _charge(start_h, start_m, rows, pid):
    return pub(t(start_h, start_m), t(20, 0), rows, "grid_charge", pid)


def _scenario_26():
    """Night charge: a re-issued charge plan of the same intent, other id."""
    first = _charge(18, 0, {t(18, 0): 2.0, t(18, 15): 2.0, t(18, 30): 2.0}, "A")
    second = _charge(18, 15, {t(18, 30): 2.0, t(18, 45): 1.5}, "B")
    return first, second, None


def _scenario_27():
    """Sale: a newer export plan of the same intent extends the run."""
    first = pub(t(18, 0), t(20, 0), {t(18, 0): 2.0, t(18, 15): 2.0}, "net_export", "A")
    second = pub(
        t(18, 15),
        t(20, 0),
        {t(18, 30): 1.5, t(18, 45): 1.5},
        "net_export",
        "B",
    )
    return first, second, None


def _scenario_28():
    """The 28-12 sequence of three publications; the rows executed stay equal."""
    return _a(), _b(), _c()


def _scenario_28_18_30():
    """The 18:30 case: carried rows not executable, the newer LP exports."""
    return _a(), _b(), None


SCENARIOS = {
    "26-12": _scenario_26,
    "27-12": _scenario_27,
    "28-12": _scenario_28,
    "28-12-18:30": _scenario_28_18_30,
}


async def _run(hass, config_data, frank, surface, scenario, options):
    c, box = await setup(hass, config_data, frank, surface, None)
    c.config = replace(c.config, **options)
    first, second, third = scenario()
    reserve = _reserve_kwh(c)
    for pub_ in (first, second, third):
        if pub_ is not None:
            pub_["reserve_floor_kwh"] = reserve
    steps = [
        (first, "refresh", t(17, 45, 5)),
        (first, "refresh", t(18, 0, 5)),
        (first, "tick", t(18, 1, 10)),
        (second, "refresh", t(18, 7, 5)),
        (second, "refresh", t(18, 15, 5)),
        (second, "tick", t(18, 16, 10)),
        (third or second, "refresh", t(18, 22, 5)),
        (third or second, "refresh", t(18, 30, 5)),
        (third or second, "tick", t(18, 31, 10)),
        (third or second, "refresh", t(18, 45, 5)),
        (third or second, "tick", t(18, 46, 10)),
        (third or second, "refresh", t(19, 0, 5)),
        (third or second, "tick", t(19, 1, 10)),
    ]
    quarters: dict = {}
    plan_by_step: list[float] = []
    powers: list[float] = []
    reserve_floors: list[float] = []
    for target, kind, moment in steps:
        box["targets"] = (target,)
        await (refresh if kind == "refresh" else tick)(hass, c, surface, moment)
        if c._quarter is not None:
            q = c._quarter
            export = q.grid_export_target_kwh or 0.0
            # signed battery energy: export/discharge negative, charge positive
            quarters[q.quarter_start] = -export if export else q.battery_target_kwh
        if c._plan is not None:
            reserve_floors.append(c._plan.reserve_floor_kwh)
            # executable battery energy the admitted plan holds after this step
            plan_by_step.append(
                round(
                    sum(
                        max(r.battery_kwh, 0.0)
                        for r in c._plan.rows
                        if not r.not_executable
                    ),
                    3,
                )
            )
        state = hass.states.get(DISPATCH_POWER)
        if state is not None and state.state not in ("unknown", "unavailable"):
            powers.append(float(state.state))
    writes = [(call.service, dict(call.data)) for call in surface.calls]
    cutoff_writes = [
        float(d["value"])
        for _s, d in writes
        if "cutoff" in str(d.get("entity_id", "")) and "value" in d
    ]
    return dict(
        charge=sum(v for v in quarters.values() if v > 0),
        discharge=-sum(v for v in quarters.values() if v < 0),
        quarters=quarters,
        plan_by_step=plan_by_step,
        powers=powers,
        reserve_floors=reserve_floors,
        write_count=len(writes),
        cutoff_writes=cutoff_writes,
        cutoff=read_discharge_cutoff_percent(hass),
        reserve_kwh=_reserve_kwh(c),
        grid_kw=[abs(v) * 4 for v in quarters.values()],  # kWh per quarter -> kW
    )


def _reserve_kwh(c) -> float:
    cfg = c.config
    return cfg.battery_capacity_kwh * cfg.battery_min_soc_percent / 100.0


def _sign_flips(values: list[float]) -> int:
    signs = [1 if v > 0 else -1 for v in values if abs(v) > 1e-9]
    return sum(1 for a, b in itertools.pairwise(signs) if a != b)


# The beta.113 baseline (all three options explicitly OFF) per scenario, pinned
# from the synthetic scenarios above. ``test_baseline_is_the_pinned_beta113_run``
# keeps these literals honest; the candidate is compared against them (a second
# coordinator cannot share the hass instance of the first).
BASELINE_PINNED = {
    "26-12": dict(
        charge=5.5,
        discharge=0,
        writes=37,
        plan_by_step=[6.0] * 4 + [3.5] * 9,
    ),
    "27-12": dict(
        charge=0,
        discharge=5.0,
        writes=37,
        plan_by_step=[4.0] * 4 + [3.0] * 9,
    ),
    "28-12": dict(
        charge=0,
        discharge=2.9,
        writes=33,
        plan_by_step=[4.0] * 7 + [2.0] * 6,
    ),
    "28-12-18:30": dict(
        charge=0,
        discharge=5.27,
        writes=40,
        plan_by_step=[4.0] * 7 + [3.27] * 6,
    ),
}


@pytest.mark.parametrize("day", list(SCENARIOS))
async def test_baseline_is_the_pinned_beta113_run(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface, day
):
    """The OFF run (options explicit) equals the pinned beta.113 figures."""
    run = await _run(hass, config_data, frank, live_surface, SCENARIOS[day], BASELINE)
    pinned = BASELINE_PINNED[day]
    assert run["charge"] == pytest.approx(pinned["charge"])
    assert run["discharge"] == pytest.approx(pinned["discharge"])
    assert run["write_count"] == pinned["writes"]
    assert run["plan_by_step"] == pinned["plan_by_step"]


@pytest.mark.parametrize("day", list(SCENARIOS))
async def test_candidate_vs_beta113_baseline(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface, day
):
    """AC-1..AC-5: every condition holds per day for the candidate."""
    base = BASELINE_PINNED[day]
    cand = await _run(hass, config_data, frank, live_surface, SCENARIOS[day], CANDIDATE)

    # AC-1 / AC-5: night charge (and the executed discharge) not lower
    assert cand["charge"] >= base["charge"] - NIGHT_CHARGE_TOLERANCE_KWH
    assert cand["discharge"] >= base["discharge"] - NIGHT_CHARGE_TOLERANCE_KWH
    # AC-2: floor never below the EMS reserve of the fixture config
    assert cand["reserve_floors"]
    assert min(cand["reserve_floors"]) >= cand["reserve_kwh"] - 1e-9
    # AC-2: no write below the inverter cutoff read from the fixture
    assert cand["cutoff"] is not None and cand["cutoff_writes"]
    assert all(v >= cand["cutoff"] for v in cand["cutoff_writes"])
    # AC-3: not more writes, no sign flip between consecutive plan switches
    assert cand["write_count"] <= base["writes"]
    assert _sign_flips(cand["powers"]) == 0
    # AC-4: grid target within the configured grid limit in every quarter
    assert cand["grid_kw"] and all(kw <= GRID_LIMIT_KW for kw in cand["grid_kw"])


def test_sign_flip_detector_fires_on_a_flip_and_ignores_rests() -> None:
    """Counter-proof of the AC-3 helper: a charge-to-export flip is counted."""
    assert _sign_flips([0.0, -4.7, -4.7, 0.0, 5.0]) == 1
    assert _sign_flips([0.0, 5.0, 0.0, 0.0, 3.6]) == 0


@pytest.mark.parametrize("day", list(SCENARIOS))
async def test_candidate_is_not_vacuous_the_admitted_plan_differs(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface, day
):
    """Counter-proof: the single-authority splice really changes the admitted plan.

    The executed quarters and writes stay equal to beta.113 in these scenarios
    (asserted above); what changes is the executable energy of the admitted plan
    after the newer publication, so the comparison is not equal by construction.
    """
    cand = await _run(hass, config_data, frank, live_surface, SCENARIOS[day], CANDIDATE)
    assert cand["plan_by_step"] != BASELINE_PINNED[day]["plan_by_step"]
