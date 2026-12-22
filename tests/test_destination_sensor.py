"""The additive destination sensor (shadow joint result), its gate and its doc."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager import sensor as s
from custom_components.alpha_ems_manager.ems.insight import shadow_joint as sj

DOC = Path(s.__file__).parents[2] / "docs/ems-ng/DESTINATION_EXPLANATION_FIELDS.md"
OK = sj.ShadowJointResult(
    sj.STATUS_OK,
    None,
    net_cost_eur=1.5,
    ev_kwh=2.0,
    boiler_kwh=3.0,
    battery_charge_kwh=4.0,
    battery_discharge_kwh=5.0,
    export_kwh=6.0,
)


def _coord(result, option=True, ev_plan="sentinel"):
    shadow = SimpleNamespace(shadow_joint=result, ev_plan=ev_plan)
    entry = SimpleNamespace(
        data={}, options={"ev_shadow_joint_enabled": option} if option else {}
    )
    return SimpleNamespace(entry=entry, ems_shadow=shadow)


def _patched():
    return (
        patch.object(s, "_export_price_value", return_value=0.10),
        patch.object(s, "_import_price_value", return_value=0.30),
        patch.object(s, "battery_efficiency", return_value={"applied_pct": 90.0}),
        patch.object(s, "_applied_wear_rate_now", return_value=0.05),
    )


def _attrs(coord):
    a, b, c, d = _patched()
    with a, b, c, d:
        return s._destination_value(coord), s._destination_attributes(coord)


def test_ok_result_gives_destination_reason_and_values():
    state, attrs = _attrs(_coord(OK))
    assert state == "ev"
    assert attrs["ev_eur_per_kwh"] == pytest.approx(0.30)
    assert attrs["battery_eur_per_kwh"] == pytest.approx(0.22)
    assert attrs["export_eur_per_kwh"] == pytest.approx(0.10)
    assert attrs["boiler_eur_per_kwh"] is None
    assert attrs["runner_up"] == "battery"
    assert "the EV" in attrs["reason_en"]
    assert "de EV" in attrs["reason_nl"]
    assert attrs["shadow_net_cost_eur"] == 1.5
    assert attrs["shadow_ev_kwh"] == 2.0
    assert attrs["shadow_boiler_kwh"] == 3.0
    assert attrs["shadow_battery_charge_kwh"] == 4.0
    assert attrs["shadow_battery_discharge_kwh"] == 5.0
    assert attrs["shadow_export_kwh"] == 6.0


def test_reads_only_shadow_joint_not_ev_plan():
    """No diagnostics block and no ev_plan: the result alone is enough."""
    coord = _coord(OK, ev_plan=None)
    assert not hasattr(coord.ems_shadow, "diagnostics")
    assert s._destination_available(coord) is True
    broken = _coord(sj.skipped(sj.REASON_NO_EV_SPEC), ev_plan="looks-ok")
    assert s._destination_available(broken) is False


@pytest.mark.parametrize(
    "result",
    [None, sj.skipped(sj.REASON_NO_EV_SPEC), sj.failed(RuntimeError("x"))],
)
def test_unavailable_not_zero_without_an_ok_result(result):
    coord = _coord(result)
    assert s._destination_available(coord) is False
    state, attrs = _attrs(coord)
    assert state is None
    assert attrs == {}


def test_unavailable_with_option_off():
    assert s._destination_available(_coord(OK, option=False)) is False


def test_attribute_keys_match_the_doc():
    _, attrs = _attrs(_coord(OK))
    assert set(attrs) == set(s.DESTINATION_ATTRIBUTE_KEYS)
    documented = set(re.findall(r"^\| `([a-z_]+)` \|", DOC.read_text(), re.M))
    assert documented == set(s.DESTINATION_ATTRIBUTE_KEYS)


def test_created_only_with_the_option():
    assert s.DESTINATION_SENSOR.key in s._option_gated_sensor_keys()
    assert s.DESTINATION_SENSOR not in s.SENSORS


def test_no_notification_or_repair_calls_in_new_code():
    src = Path(s.__file__).read_text()
    block = src[src.index("def _shadow_joint_ok") : src.index("def _ng_plan_horizon")]
    assert "persistent_notification" not in block
    assert "issue_registry" not in block
