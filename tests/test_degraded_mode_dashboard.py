"""Dashboard verify while trading is blocked by unconfirmed tariffs (#1613).

Synthetic data only. A battery-only installation with an unconfirmed supplier
gets no all-in price, so the plan is not an active LP plan. The dashboard
verify (``scripts/verify_dashboard_entities.classify``) must then report 0
``unknown`` and 0 ``unavailable`` for the scoped keys. The only exception is an
explicit allow-list of financial sensors, which must land in
``unknown_explained`` (an unknown state with a valid ``unavailable_reason``).

Each group is a strict xfail while the issue that fixes it is open. Fixing the
issue turns the xfail into an unexpected pass, so its marker has to go with it.

Coordinator fields used per group:

* PRICE: the real ``priced_quarters`` / ``market_quarters`` over a fake price
  store with market prices, supplier config unconfirmed (rig of
  ``tests/test_price_sensors.py``).
* PLAN, EXPECTATION, ALLOW_LIST: ``ems_live`` (source own, blocked reason
  unconfirmed tariffs), ``ems_shadow`` (plan view, solve status) and the real
  ``lp_plan_view`` / ``display_plan_view`` (rig of
  ``tests/test_expectation_sensors_blocked.py``).

``start_advice`` is out of scope and not asserted.
"""

from __future__ import annotations

import pytest

from scripts import verify_dashboard_entities as verify
from tests import test_expectation_sensors_blocked as blocked_rig
from tests import test_price_sensors as price_rig

PREFIX = "alpha_ems_"

PRICE = ("import_price", "export_price")
PLAN = (
    "planned_battery_power",
    "next_planned_action",
    "ng_next_action",
    "lp_plan_series",
)
EXPECTATION = (
    "expected_base_load",
    "expected_pv",
    "expected_net_import",
    "expected_net_export",
)
ALLOW_LIST = frozenset(
    {"expected_energy_cost", "ng_net_return_today", "ng_net_return_month"}
)

KEYS, _UNMAPPED = verify.dashboard_entities(verify.build_profile("full"))


@pytest.fixture(autouse=True)
def _rig(monkeypatch):
    monkeypatch.setattr(
        price_rig.sensor_module.dt_util, "utcnow", lambda: price_rig.NOW
    )
    monkeypatch.setattr(
        blocked_rig.sensor_module,
        "household_load_today",
        lambda coordinator: blocked_rig.HouseholdLoad(
            total_kwh=1.5, base_kwh=1.5, ev_kwh=0.0
        ),
    )


def _price_coordinator(monkeypatch):
    price_rig._resolver(monkeypatch, False, unconfirmed=True)
    config = price_rig.make_config()
    config.supplier_id = "acme"
    config.contract_id = "dynamic"
    return price_rig.make_coordinator(config=config)


def _plan_coordinator(scenario: str):
    view = "default" if scenario == SOLVED else None
    return blocked_rig._coordinator(view=view)


def _states(coord, keys) -> list[dict]:
    states = []
    for key in keys:
        description = blocked_rig.ALL_SENSORS[key]
        value = description.value_fn(coord)
        attrs = (
            description.attributes_fn(coord)
            if getattr(description, "attributes_fn", None)
            else {}
        )
        states.append(
            {
                "entity_id": KEYS[key],
                "state": "unknown" if value is None else str(value),
                "attributes": attrs or {},
            }
        )
    return states


def _classify(coord, group) -> dict[str, list[str]]:
    scoped = {key: KEYS[key] for key in group if key in KEYS}
    assert scoped, "none of the group keys is on the full dashboard"
    return verify.classify(scoped, _states(coord, scoped), PREFIX)


def _assert_clean(classes: dict[str, list[str]]) -> None:
    assert classes["unknown"] == []
    assert classes["unavailable"] == []
    assert classes["missing"] == []


def _xfail(issue: int, why: str):
    return pytest.mark.xfail(strict=True, reason=f"#{issue}: {why}")


SOLVED = "solved"
NO_SOLVE = "no_solve"


def test_price_group_has_no_unknown(monkeypatch):
    _assert_clean(_classify(_price_coordinator(monkeypatch), PRICE))


@pytest.mark.parametrize(
    "scenario",
    [
        pytest.param(
            SOLVED,
            marks=_xfail(1617, "next_planned_action stays unknown under the block"),
        ),
        pytest.param(
            NO_SOLVE,
            marks=_xfail(1617, "next_planned_action stays unknown under the block"),
        ),
    ],
)
def test_plan_group_has_no_unknown(scenario):
    _assert_clean(_classify(_plan_coordinator(scenario), PLAN))


@pytest.mark.parametrize(
    "scenario",
    [
        SOLVED,
        pytest.param(
            NO_SOLVE,
            marks=_xfail(1619, "expected_base_load and expected_pv depend on a plan"),
        ),
    ],
)
def test_expectation_group_has_no_unknown(scenario):
    _assert_clean(_classify(_plan_coordinator(scenario), EXPECTATION))


@pytest.mark.parametrize(
    "scenario",
    [
        pytest.param(
            SOLVED,
            marks=_xfail(1615, "expected_energy_cost has no unavailable_reason"),
        ),
        pytest.param(
            NO_SOLVE,
            marks=_xfail(1615, "expected_energy_cost has no unavailable_reason"),
        ),
    ],
)
def test_allow_listed_financial_sensors_are_explained(scenario):
    classes = _classify(_plan_coordinator(scenario), sorted(ALLOW_LIST))
    assert classes["unknown"] == []
    assert classes["unavailable"] == []
    assert set(classes["unknown_explained"]) == ALLOW_LIST & set(KEYS)
