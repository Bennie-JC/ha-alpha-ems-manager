"""The additive destination sensor (shadow joint result), its gate and its doc."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager import sensor as s
from custom_components.alpha_ems_manager.data_provider.reasons import REASON_CODES
from custom_components.alpha_ems_manager.ems.insight import shadow_joint as sj
from custom_components.alpha_ems_manager.sensor_provider import UNAVAILABLE_REASONS

DOC = Path(s.__file__).parents[2] / "docs/ems-ng/DESTINATION_EXPLANATION_FIELDS.md"
TRANSLATIONS = Path(s.__file__).parent / "translations"
NEW_CODES = (
    "recognition_not_ok",
    "no_ev_spec",
    "shadow_joint_failed",
    "shadow_joint_pending",
    "destination_explanation_missing",
)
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
    assert s._destination_available(broken) is True
    state, attrs = _attrs(broken)
    assert state is None
    assert attrs["unavailable_reason"] == "no_ev_spec"


@pytest.mark.parametrize(
    ("result", "code"),
    [
        (sj.skipped(sj.REASON_RECOGNITION_NOT_OK), "recognition_not_ok"),
        (sj.skipped(sj.REASON_NO_EV_SPEC), "no_ev_spec"),
        (sj.failed(RuntimeError("x")), "shadow_joint_failed"),
        (None, "shadow_joint_pending"),
    ],
)
def test_available_unknown_with_reason_without_an_ok_result(result, code):
    coord = _coord(result)
    assert s._destination_available(coord) is True
    state, attrs = _attrs(coord)
    assert state is None
    assert attrs["unavailable_reason"] == code
    assert attrs["unavailable_reason"] in UNAVAILABLE_REASONS
    assert attrs["unavailable_reason_text"] == UNAVAILABLE_REASONS[code]
    assert attrs["unavailable_reason_text"]
    assert set(attrs) == {"unavailable_reason", "unavailable_reason_text"}


def test_ok_without_explanation_is_unknown_with_its_own_reason():
    coord = _coord(OK)
    a, b, c, d = _patched()
    with a, b, c, d, patch.object(s, "explain_destination", return_value=None):
        state = s._destination_value(coord)
        attrs = s._destination_attributes(coord)
    assert s._destination_available(coord) is True
    assert state is None
    assert attrs["unavailable_reason"] == "destination_explanation_missing"
    assert attrs["unavailable_reason_text"]


def test_ok_with_explanation_carries_no_reason_attribute():
    _, attrs = _attrs(_coord(OK))
    assert "unavailable_reason" not in attrs
    assert "unavailable_reason_text" not in attrs


def test_new_reason_codes_are_in_the_catalogues():
    texts = [
        json.loads(TRANSLATIONS.joinpath(f"{lang}.json").read_text())
        for lang in ("en", "nl")
    ]
    for code in NEW_CODES:
        for text in texts:
            assert text["selector"]["unavailable_reason"]["options"][code]
        assert code in REASON_CODES
        assert code in UNAVAILABLE_REASONS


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


# --- AC-2: the existing decision sensors are pinned with non-default values ---

from custom_components.alpha_ems_manager.const import (  # noqa: E402
    SENSOR_NEXT_PLANNED_ACTION,
    SENSOR_NG_DECISION_EXPLANATION,
    SENSOR_NG_DECISION_REASON,
)
from custom_components.alpha_ems_manager.ems.insight.decision_text import (  # noqa: E402
    DecisionExplanation,
)

_DECISION = DecisionExplanation(
    action="discharge",
    text_en="Discharging now saves 0.42 EUR.",
    text_nl="Nu ontladen bespaart 0,42 EUR.",
    benefit_eur=0.42,
    alternative="hold",
    tariffs_confirmed=True,
    reasons=("discharge_high_price", "soc_ok"),
    chosen_cost_eur=-0.42,
    alternative_cost_eur=0.0,
    recovery_mode="normal",
    reserve_level="medium",
    level_source="auto",
    held_at_reserve=False,
)


def _decision_coord(shadow_joint=None, option=False):
    coord = _coord(shadow_joint, option=option)
    coord.hass = SimpleNamespace(config=SimpleNamespace(language="nl"), data={})
    coord.decision_explanation = _DECISION
    coord.ems_live = SimpleNamespace(
        blocked_reason="hold_value_above_price",
        blocked_missing=["price_feed"],
        own_mode_active=False,
    )
    coord.display_plan_view = lambda: None
    coord.lp_plan_view = lambda: None
    return coord


def _decision_snapshot(coord):
    by_key = {d.key: d for d in s.SENSORS}
    out = {}
    for key in (
        SENSOR_NG_DECISION_EXPLANATION,
        SENSOR_NG_DECISION_REASON,
        SENSOR_NEXT_PLANNED_ACTION,
    ):
        d = by_key[key]
        out[key] = (d.value_fn(coord), d.attributes_fn(coord))
    return out


def test_existing_decision_sensors_are_pinned_and_independent_of_the_shadow():
    off = _decision_snapshot(_decision_coord())
    on = _decision_snapshot(_decision_coord(OK, option=True))
    assert on == off
    value, attrs = off[SENSOR_NG_DECISION_EXPLANATION]
    assert value == "Nu ontladen bespaart 0,42 EUR."
    assert attrs["action"] == "discharge"
    assert attrs["benefit_eur"] == 0.42
    assert attrs["alternative"] == "hold"
    assert attrs["reasons"] == ["discharge_high_price", "soc_ok"]
    assert attrs["text_en"] == "Discharging now saves 0.42 EUR."
    assert attrs["reserve_level"] == "medium"
    assert attrs["level_source"] == "auto"
    assert attrs["held_at_reserve"] is False
    assert off[SENSOR_NG_DECISION_REASON][0] == "hold_value_above_price"
    assert off[SENSOR_NG_DECISION_REASON][1]["missing"] == ["price_feed"]
    assert off[SENSOR_NEXT_PLANNED_ACTION][0] is None
    assert off[SENSOR_NEXT_PLANNED_ACTION][1]["plan_source"] is None


# --- the real setup call site ---


def _setup_keys(option):
    import asyncio

    coord = _decision_coord(OK, option=option)
    coord.entry.entry_id = "e1"
    coord.entry.title = "t"
    coord.hass = SimpleNamespace(data={})
    coord.last_update_success = True
    added: list = []

    async def _no_texts(_hass) -> None:
        return None

    async def run():
        with (
            patch.object(s, "async_load_steering_texts", _no_texts),
            patch.object(s, "remove_sensor_registry_entries", lambda *a: None),
        ):
            await s.async_setup_entry(
                None, SimpleNamespace(runtime_data=coord), added.extend
            )

    asyncio.run(run())
    return added


def test_setup_creates_the_sensor_only_with_the_option():
    key = s.SENSOR_NG_DESTINATION_EXPLANATION
    on = [e for e in _setup_keys(True) if e.entity_description.key == key]
    off = [e for e in _setup_keys(False) if e.entity_description.key == key]
    assert len(on) == 1
    assert off == []
    assert on[0].available is True


def _boiler_coord(rows, plan=True, store=True):
    coord = _coord(OK)
    coord.config = SimpleNamespace(has_boiler_plan=plan)
    if store:
        coord.finance_day_store = SimpleNamespace(rows=lambda: list(rows))
    return coord


def _row(kwh, cost):
    return {"boiler_kwh": kwh, "boiler_flat_cost_eur": cost, "boiler_cost_eur": 99.0}


def test_boiler_value_is_flat_cost_per_kwh_of_the_newest_qualifying_row():
    rows = [_row(2.0, 0.2), _row(4.0, 1.2), _row(None, 1.0), _row(3.0, None)]
    _, attrs = _attrs(_boiler_coord(rows))
    assert attrs["boiler_eur_per_kwh"] == pytest.approx(0.30)
    assert attrs["ev_eur_per_kwh"] == pytest.approx(0.30)
    assert attrs["export_eur_per_kwh"] == pytest.approx(0.10)
    assert attrs["battery_eur_per_kwh"] == pytest.approx(0.22)


def test_boiler_can_win_the_ranking():
    state, attrs = _attrs(_boiler_coord([_row(2.0, 1.0)]))
    assert attrs["boiler_eur_per_kwh"] == pytest.approx(0.5)
    assert state == "boiler"
    assert attrs["runner_up"] == "ev"


@pytest.mark.parametrize(
    "rows",
    [[], [_row(0, 1.0)], [_row(None, 1.0)], [_row(2.0, None)], [_row(2.0, 0.0)]],
)
def test_boiler_value_is_none_not_zero_without_a_qualifying_row(rows):
    _, attrs = _attrs(_boiler_coord(rows))
    assert attrs["boiler_eur_per_kwh"] is None


def test_boiler_value_is_none_with_planning_off_or_no_store():
    rows = [_row(2.0, 1.0)]
    assert _attrs(_boiler_coord(rows, plan=False))[1]["boiler_eur_per_kwh"] is None
    assert _attrs(_boiler_coord(rows, store=False))[1]["boiler_eur_per_kwh"] is None
